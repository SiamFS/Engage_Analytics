const MB = 1024 * 1024;
export const MAX_VIDEO_SIZE = 100 * MB;
export const PARTS_ABOVE_SIZE = 20 * MB;
export const VIDEO_TYPES = ['video/mp4', 'video/webm'];

const PARALLEL_PARTS = 3;
const LINKS_PER_REQUEST = 10;
const RETRY_DELAYS_MS = [1000, 2000, 4000, 8000, 16000];
const STALL_TIMEOUT_MS = 60000;

export function videoFileError(file) {
  if (!VIDEO_TYPES.includes(file.type)) return 'Please select an MP4 or WebM video.';
  if (file.size === 0) return 'This video file is empty.';
  if (file.size > MAX_VIDEO_SIZE) return 'The video is larger than 100 MB. Please compress it first.';
  return null;
}

const cancelledError = () => new Error('Upload cancelled.');

const wait = (ms, signal) =>
  new Promise((resolve, reject) => {
    const onAbort = () => {
      clearTimeout(timer);
      reject(cancelledError());
    };
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    signal.addEventListener('abort', onAbort, { once: true });
  });

const isFinal = (error) => Boolean(error.data?.restart || error.data?.missing);

async function withRetry(task, signal) {
  for (let attempt = 0; ; attempt += 1) {
    if (signal.aborted) throw cancelledError();
    try {
      return await task();
    } catch (error) {
      if (signal.aborted) throw cancelledError();
      if (isFinal(error) || attempt >= RETRY_DELAYS_MS.length) throw error;
      await wait(RETRY_DELAYS_MS[attempt], signal);
    }
  }
}

export function sendPart(url, blob, onLoaded, signal) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    let stallTimer;
    const onAbort = () => stop(cancelledError());
    const settle = (callback, value) => {
      clearTimeout(stallTimer);
      signal?.removeEventListener('abort', onAbort);
      callback(value);
    };
    const stop = (error) => {
      settle(reject, error);
      xhr.abort();
    };
    const watchForStall = () => {
      clearTimeout(stallTimer);
      stallTimer = setTimeout(() => stop(new Error('The connection stopped responding.')), STALL_TIMEOUT_MS);
    };

    xhr.open('PUT', url, true);
    xhr.upload.onprogress = (event) => {
      watchForStall();
      onLoaded(event.loaded);
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        settle(resolve);
      } else {
        settle(reject, Object.assign(new Error(`Storage refused a part (${xhr.status}).`), { status: xhr.status }));
      }
    };
    xhr.onerror = () => settle(reject, new Error('The connection was lost during the upload.'));
    signal?.addEventListener('abort', onAbort, { once: true });
    watchForStall();
    xhr.send(blob);
  });
}

function createLinkSource(api, remaining) {
  const links = new Map();
  let queue = Promise.resolve();

  return (number, renew = false) => {
    const request = queue.then(async () => {
      if (renew) links.delete(number);
      if (!links.has(number)) {
        const others = remaining().filter((n) => n !== number && !links.has(n));
        const { urls } = await api.links([number, ...others].slice(0, LINKS_PER_REQUEST));
        Object.entries(urls).forEach(([n, url]) => links.set(Number(n), url));
      }
      return links.get(number);
    });
    queue = request.catch(() => {});
    return request;
  };
}

async function sendRemaining({ file, api, state, report, signal }) {
  const { partSize, partCount, done } = state;
  const numbers = Array.from({ length: partCount }, (_, i) => i + 1);
  const remaining = () => numbers.filter((n) => !done.has(n));
  const pending = remaining();
  const getLink = createLinkSource(api, remaining);
  const loaded = new Map();
  const stop = new AbortController();
  const onAbort = () => stop.abort();
  signal?.addEventListener('abort', onAbort, { once: true });
  if (signal?.aborted) stop.abort();

  const sizeOf = (n) => Math.min(partSize, file.size - (n - 1) * partSize);
  const reportTotal = () => {
    const bytes = numbers.reduce((sum, n) => sum + (done.has(n) ? sizeOf(n) : loaded.get(n) || 0), 0);
    report((bytes / file.size) * 100);
  };

  const sendOne = async (number) => {
    const from = (number - 1) * partSize;
    const blob = file.slice(from, from + sizeOf(number));
    const onLoaded = (bytes) => {
      loaded.set(number, Math.min(bytes, blob.size));
      reportTotal();
    };
    let renewed = false;
    const attempt = async (renew) => {
      const link = await getLink(number, renew);
      if (stop.signal.aborted) throw cancelledError();
      return api.send(link, blob, onLoaded, stop.signal);
    };
    await withRetry(async () => {
      try {
        await attempt(false);
      } catch (error) {
        if (error.status !== 403 || renewed) throw error;
        renewed = true;
        await attempt(true);
      }
    }, stop.signal);
    done.add(number);
    reportTotal();
  };

  let firstError = null;
  const worker = async () => {
    while (pending.length > 0 && !stop.signal.aborted) {
      try {
        await sendOne(pending.shift());
      } catch (error) {
        firstError = firstError || error;
        stop.abort();
      }
    }
  };

  reportTotal();
  try {
    await Promise.all(Array.from({ length: PARALLEL_PARTS }, worker));
  } finally {
    signal?.removeEventListener('abort', onAbort);
  }
  if (signal?.aborted) throw cancelledError();
  if (firstError) throw firstError;
}

export async function uploadInParts({ file, api, onProgress = () => {}, signal, state = {} }) {
  const stopSignal = signal || new AbortController().signal;
  let highest = 0;
  const report = (percent) => {
    highest = Math.max(highest, percent);
    onProgress(highest);
  };

  let restarted = false;
  let resent = 0;
  for (;;) {
    try {
      if (!state.done) {
        const plan = await api.start({ size: file.size, content_type: file.type });
        Object.assign(state, { partSize: plan.part_size, partCount: plan.part_count, done: new Set() });
      }
      await sendRemaining({ file, api, state, report, signal: stopSignal });
      await withRetry(() => api.complete(), stopSignal);
      return;
    } catch (error) {
      if (error.data?.restart) delete state.done;
      if (stopSignal.aborted) throw cancelledError();
      if (error.data?.restart && !restarted) {
        restarted = true;
      } else if (error.data?.missing && resent < RETRY_DELAYS_MS.length) {
        resent += 1;
        error.data.missing.forEach((n) => state.done.delete(n));
      } else {
        throw error;
      }
    }
  }
}
