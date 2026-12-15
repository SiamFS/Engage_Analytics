import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../ApiService', () => ({ default: {} }));

import VideoServiceDefault, * as VideoServiceModule from '../VideoService';

const VideoService = VideoServiceDefault ?? VideoServiceModule.VideoService;
let xhr;

beforeEach(() => {
  vi.stubGlobal('XMLHttpRequest', class {
    constructor() {
      this.headers = {};
      this.upload = {};
      this.open = vi.fn();
      this.send = vi.fn();
      xhr = this;
    }
    setRequestHeader(name, value) {
      this.headers[name.toLowerCase()] = value;
    }
  });
  vi.spyOn(console, 'error').mockImplementation(() => {});
  vi.spyOn(console, 'log').mockImplementation(() => {});
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const upload = (type = 'video/mp4') => VideoService.uploadFileToBlob('https://s3.test/b/k?sig', { name: 'k', type });

describe('uploadFileToBlob', () => {
  it('sends a plain PUT without Azure headers', async () => {
    const promise = upload();
    expect(xhr.open).toHaveBeenCalledWith('PUT', 'https://s3.test/b/k?sig', true);
    expect(xhr.headers).toEqual({ 'content-type': 'video/mp4' });
    xhr.status = 200;
    xhr.onload();
    await expect(promise).resolves.toBeUndefined();
  });

  it('falls back to a generic content type when the file has none', () => {
    upload('').catch(() => {});
    expect(xhr.headers['content-type']).toBe('application/octet-stream');
  });

  it('rejects when the upload is aborted', async () => {
    const promise = upload();
    xhr.onabort();
    await expect(promise).rejects.toThrow(/aborted/i);
  });

  it('rejects when the upload times out', async () => {
    const promise = upload();
    xhr.ontimeout();
    await expect(promise).rejects.toThrow(/timed out/i);
  });

  it('surfaces the storage error message', async () => {
    const promise = upload();
    xhr.status = 403;
    xhr.responseText = '<Error><Code>AccessDenied</Code><Message>Signature expired</Message></Error>';
    xhr.onload();
    await expect(promise).rejects.toThrow(/Signature expired/);
  });
});
