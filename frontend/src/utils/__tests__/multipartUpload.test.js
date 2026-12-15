import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { uploadInParts, sendPart, videoFileError, MAX_VIDEO_SIZE } from '../multipartUpload';

const PART = 10;
const fail = (props = {}) => Object.assign(new Error('failed'), props);
const makeFile = (size) => ({ size, type: 'video/mp4', slice: (from, to) => ({ from, to, size: to - from }) });

let sent;
let active;
let peak;
let api;

const setup = (size, overrides = {}) => {
  const file = makeFile(size);
  api = {
    start: vi.fn(async () => ({ part_size: PART, part_count: Math.ceil(size / PART) })),
    links: vi.fn(async (numbers) => ({ urls: Object.fromEntries(numbers.map((n) => [n, `link-${n}`])) })),
    complete: vi.fn(async () => ({ status: 'completed' })),
    send: vi.fn(async (url, blob, onLoaded) => {
      active += 1;
      peak = Math.max(peak, active);
      await new Promise((resolve) => setTimeout(resolve, 10));
      onLoaded(blob.size);
      sent.push([url, blob.from, blob.to]);
      active -= 1;
    }),
    ...overrides,
  };
  return file;
};

const finish = async (promise) => {
  const settled = promise.then((value) => ({ value }), (error) => ({ error }));
  await vi.runAllTimersAsync();
  const { error } = await settled;
  if (error) throw error;
};

beforeEach(() => {
  sent = [];
  active = 0;
  peak = 0;
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('uploadInParts', () => {
  it('cuts at the right bytes with a shorter last part', async () => {
    const file = setup(25);
    await finish(uploadInParts({ file, api }));
    expect(sent.sort()).toEqual([['link-1', 0, 10], ['link-2', 10, 20], ['link-3', 20, 25]]);
    expect(api.start).toHaveBeenCalledWith({ size: 25, content_type: 'video/mp4' });
    expect(api.complete).toHaveBeenCalledTimes(1);
  });

  it('never sends more than 3 parts at once', async () => {
    await finish(uploadInParts({ file: setup(100), api: api }));
    expect(sent).toHaveLength(10);
    expect(peak).toBe(3);
  });

  it('asks for links one request at a time', async () => {
    let open = 0;
    let most = 0;
    const file = setup(100, {
      links: vi.fn(async (numbers) => {
        open += 1;
        most = Math.max(most, open);
        await Promise.resolve();
        open -= 1;
        return { urls: Object.fromEntries(numbers.map((n) => [n, `link-${n}`])) };
      }),
    });
    await finish(uploadInParts({ file, api }));
    expect(most).toBe(1);
    expect(api.links).toHaveBeenCalledTimes(1);
  });

  it('retries a failed part after 1, 2, 4, 8 and 16 seconds, then gives up', async () => {
    const times = [];
    const file = setup(5, { send: vi.fn(async () => { times.push(Date.now()); throw fail(); }) });
    await expect(finish(uploadInParts({ file, api }))).rejects.toThrow('failed');
    expect(times.slice(1).map((t, i) => t - times[i])).toEqual([1000, 2000, 4000, 8000, 16000]);
    expect(api.complete).not.toHaveBeenCalled();
  });

  it('gets a new link at once when a link has expired', async () => {
    const times = [];
    const file = setup(5);
    const send = api.send;
    api.send = vi.fn(async (...args) => {
      times.push(Date.now());
      if (times.length === 1) throw fail({ status: 403 });
      return send(...args);
    });
    await finish(uploadInParts({ file, api }));
    expect(times[1]).toBe(times[0]);
    expect(api.links).toHaveBeenCalledTimes(2);
  });

  it('sends only the parts the server is missing', async () => {
    const file = setup(30);
    api.complete.mockRejectedValueOnce(fail({ status: 409, data: { missing: [2] } }));
    await finish(uploadInParts({ file, api }));
    expect(sent.map(([url]) => url)).toEqual(['link-1', 'link-2', 'link-3', 'link-2']);
  });

  it('continues the same upload on the next try', async () => {
    const file = setup(30);
    const send = api.send;
    let offline = true;
    api.send = vi.fn(async (url, ...rest) => {
      if (url === 'link-3' && offline) throw fail();
      return send(url, ...rest);
    });
    const state = {};
    await expect(finish(uploadInParts({ file, api, state }))).rejects.toThrow();
    offline = false;
    await finish(uploadInParts({ file, api, state }));
    expect(api.start).toHaveBeenCalledTimes(1);
    expect(sent.map(([url]) => url)).toEqual(['link-1', 'link-2', 'link-3']);
  });

  it('starts again once when the server has dropped the upload', async () => {
    const file = setup(20);
    api.complete.mockRejectedValueOnce(fail({ status: 409, data: { restart: true } }));
    await finish(uploadInParts({ file, api }));
    expect(api.start).toHaveBeenCalledTimes(2);
    expect(sent).toHaveLength(4);
  });

  it('repeats complete when its response was lost', async () => {
    const file = setup(20);
    api.complete.mockRejectedValueOnce(fail());
    await finish(uploadInParts({ file, api }));
    expect(api.complete).toHaveBeenCalledTimes(2);
    expect(sent).toHaveLength(2);
  });

  it('never reports progress going backwards', async () => {
    const file = setup(10);
    let tries = 0;
    api.send = vi.fn(async (url, blob, onLoaded) => {
      tries += 1;
      onLoaded(tries === 1 ? 8 : 2);
      if (tries === 1) throw fail();
      onLoaded(10);
    });
    const seen = [];
    await finish(uploadInParts({ file, api, onProgress: (p) => seen.push(p) }));
    expect(seen).toEqual([...seen].sort((a, b) => a - b));
    expect(seen.at(-1)).toBe(100);
  });

  it('stops every part when aborted', async () => {
    const controller = new AbortController();
    const signals = [];
    const file = setup(100, {
      send: vi.fn((url, blob, onLoaded, signal) => new Promise((_, reject) => {
        signals.push(signal);
        signal.addEventListener('abort', () => reject(fail()));
      })),
    });
    const promise = finish(uploadInParts({ file, api, signal: controller.signal }));
    controller.abort();
    await expect(promise).rejects.toThrow(/cancelled/i);
    expect(signals.every((s) => s.aborted)).toBe(true);
    expect(api.send.mock.calls.length).toBeLessThanOrEqual(3);
    expect(api.complete).not.toHaveBeenCalled();
  });
});

describe('sendPart', () => {
  let xhr;
  beforeEach(() => {
    vi.stubGlobal('XMLHttpRequest', class {
      constructor() {
        this.upload = {};
        this.open = vi.fn();
        this.send = vi.fn();
        this.abort = vi.fn();
        xhr = this;
      }
    });
  });

  it('reports the status so an expired link can be renewed', async () => {
    const promise = sendPart('url', {}, vi.fn());
    xhr.status = 403;
    xhr.onload();
    await expect(promise).rejects.toMatchObject({ status: 403 });
  });

  it('gives up on a connection that stops moving', async () => {
    const promise = sendPart('url', {}, vi.fn());
    const check = expect(promise).rejects.toThrow(/stopped/i);
    await vi.advanceTimersByTimeAsync(50000);
    xhr.upload.onprogress({ loaded: 1 });
    await vi.advanceTimersByTimeAsync(50000);
    expect(xhr.abort).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(11000);
    expect(xhr.abort).toHaveBeenCalled();
    await check;
  });
});

describe('videoFileError', () => {
  it.each([
    ['video/mp4', MAX_VIDEO_SIZE, null],
    ['video/webm', 1, null],
    ['video/mp4', MAX_VIDEO_SIZE + 1, /100 MB/],
    ['video/mp4', 0, /empty/],
    ['video/x-msvideo', 10, /MP4 or WebM/],
  ])('%s of %d bytes', (type, size, expected) => {
    const result = videoFileError({ type, size });
    expected ? expect(result).toMatch(expected) : expect(result).toBeNull();
  });
});
