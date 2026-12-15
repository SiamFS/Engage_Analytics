import { AdTimeline } from './adTimeline';

export const RECORDING_BITRATE = 1000000;
const CHUNK_MS = 1000;
const STOP_TIMEOUT_MS = 3000;
const MAX_FAILURES = 3;
const MIME_TYPES = ['video/webm;codecs=vp9', 'video/webm;codecs=vp8', 'video/webm', 'video/mp4'];

const createMediaRecorder = (stream) => {
  const mimeType = MIME_TYPES.find((type) => MediaRecorder.isTypeSupported(type));
  return new MediaRecorder(stream, {
    videoBitsPerSecond: RECORDING_BITRATE,
    ...(mimeType && { mimeType }),
  });
};

export class RecordingSession {
  constructor({
    getAdTime,
    onStateChange = () => {},
    createRecorder = createMediaRecorder,
    now = () => performance.now(),
  }) {
    this.getAdTime = getAdTime;
    this.onStateChange = onStateChange;
    this.createRecorder = createRecorder;
    this.now = now;
    this.active = null;
    this.parts = new Set();
    this.segments = [];
    this.failures = 0;
  }

  record(stream) {
    if (this.active && this.active.stream !== stream) this.finishSegment();
    if (this.active) {
      this._resume(this.active);
    } else if (this.failures < MAX_FAILURES) {
      this._start(stream);
    }
  }

  pause() {
    const part = this.active;
    if (part?.recorder.state !== 'recording') return;
    this._sample(part);
    part.recordedMs = this._recordedMs(part);
    part.resumedAt = null;
    part.recorder.pause();
    this.onStateChange('paused');
  }

  finishSegment() {
    const part = this.active;
    if (!part) return;
    this._sample(part);
    this.active = null;
    if (part.recorder.state !== 'inactive') part.recorder.stop();
    this.onStateChange('idle');
  }

  async finish() {
    this.finishSegment();
    await Promise.all([...this.parts].map((part) => {
      const timer = setTimeout(part.close, STOP_TIMEOUT_MS);
      return part.closed.finally(() => clearTimeout(timer));
    }));
    const segments = this.segments;
    this.segments = [];
    return segments;
  }

  discard() {
    this.parts.forEach((part) => { part.discarded = true; });
    this.finishSegment();
    this.segments = [];
    this.failures = 0;
  }

  _recordedMs(part) {
    return part.recordedMs + (part.resumedAt === null ? 0 : this.now() - part.resumedAt);
  }

  _sample(part) {
    if (part.resumedAt === null) return;
    part.timeline.sample(this._recordedMs(part) / 1000, this.getAdTime());
  }

  _resume(part) {
    if (part.recorder.state !== 'paused') return;
    part.recorder.resume();
    part.resumedAt = this.now();
    this._sample(part);
    this.onStateChange('recording');
  }

  _start(stream) {
    const part = {
      stream, chunks: [], timeline: new AdTimeline(), recordedMs: 0, resumedAt: null, discarded: false,
    };
    try {
      part.recorder = this.createRecorder(stream);
      this._listen(part);
      part.recorder.start(CHUNK_MS);
    } catch (error) {
      console.error('Could not start recording:', error);
      this.parts.delete(part);
      this.failures += 1;
      return;
    }
    part.resumedAt = this.now();
    this.active = part;
    this._sample(part);
    this.onStateChange('recording');
  }

  _listen(part) {
    this.parts.add(part);
    part.closed = new Promise((resolve) => {
      part.close = () => {
        if (!this.parts.delete(part)) return;
        this._keep(part);
        resolve();
      };
    });
    part.recorder.ondataavailable = (event) => {
      if (event.data?.size > 0) part.chunks.push(event.data);
      if (this.active === part) this._sample(part);
    };
    part.recorder.onerror = () => {
      if (part.recorder.state !== 'inactive') part.recorder.stop();
    };
    part.recorder.onstop = part.close;
  }

  _keep(part) {
    if (part.chunks.length === 0) {
      this.failures += 1;
    } else if (!part.discarded) {
      const type = (part.recorder.mimeType || 'video/webm').split(';')[0];
      this.segments.push({ blob: new Blob(part.chunks, { type }), timeMap: part.timeline.points });
    }
    if (this.active === part) {
      this.active = null;
      this.onStateChange('idle');
    }
  }
}
