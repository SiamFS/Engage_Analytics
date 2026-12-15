import { beforeEach, describe, expect, it, vi } from 'vitest';
import { RecordingSession } from '../recordingSession';
import { AdTimeline, MAX_TIMELINE_POINTS } from '../adTimeline';

class FakeRecorder {
  constructor(stream) {
    this.stream = stream;
    this.state = 'inactive';
    this.mimeType = 'video/webm;codecs=vp9';
  }
  start() { this.state = 'recording'; }
  pause() { this.state = 'paused'; }
  resume() { this.state = 'recording'; }
  data(text) { this.ondataavailable({ data: new Blob([text]) }); }
  stop() {
    if (this.state === 'inactive') throw new Error('InvalidStateError');
    this.state = 'inactive';
    if (!this.silent) Promise.resolve().then(() => this.onstop());
  }
  unplug() { this.state = 'inactive'; this.onstop(); }
}

describe('RecordingSession', () => {
  let clock, adTime, recorders, states, session;

  beforeEach(() => {
    clock = 0; adTime = 0; recorders = []; states = [];
    session = new RecordingSession({
      getAdTime: () => adTime,
      now: () => clock,
      onStateChange: (state) => states.push(state),
      createRecorder: (stream) => {
        const recorder = new FakeRecorder(stream);
        recorders.push(recorder);
        return recorder;
      },
    });
  });

  const tick = (seconds, text = 'x') => {
    clock += seconds * 1000;
    adTime += seconds;
    recorders[recorders.length - 1].data(text);
  };

  it('keeps one part through pause and resume', async () => {
    session.record('cam'); tick(1); session.pause();
    clock += 60000;
    session.record('cam'); tick(1);
    const segments = await session.finish();
    expect(recorders).toHaveLength(1);
    expect(segments).toHaveLength(1);
    expect(segments[0].timeMap).toEqual([[0, 0]]);
    expect(segments[0].blob.type).toBe('video/webm');
    expect(states).toEqual(['recording', 'paused', 'recording', 'idle']);
  });

  it('keeps the first camera when the viewer switches to another', async () => {
    session.record('cam1'); tick(5, 'first');
    session.record('cam2'); tick(3, 'second');
    const segments = await session.finish();
    expect(segments.map((s) => s.blob.size)).toEqual([5, 6]);
    expect(segments.map((s) => s.timeMap)).toEqual([[[0, 0]], [[0, 5]]]);
  });

  it('keeps the recording when the camera is unplugged', async () => {
    session.record('cam'); tick(4);
    recorders[0].unplug();
    expect(states.at(-1)).toBe('idle');
    expect(await session.finish()).toHaveLength(1);
  });

  it('does not wait forever when the browser never confirms the stop', async () => {
    vi.useFakeTimers();
    session.record('cam'); tick(1);
    recorders[0].silent = true;
    const result = session.finish();
    await vi.advanceTimersByTimeAsync(3000);
    expect(await result).toHaveLength(1);
    vi.useRealTimers();
  });

  it('returns nothing when nothing was recorded', async () => {
    expect(await session.finish()).toEqual([]);
    session.record('cam');
    expect(await session.finish()).toEqual([]);
  });

  it('stops trying after three broken starts', () => {
    const createRecorder = vi.fn(() => { throw new Error('NotSupportedError'); });
    const broken = new RecordingSession({ getAdTime: () => 0, createRecorder });
    for (let i = 0; i < 10; i += 1) broken.record('cam');
    expect(createRecorder).toHaveBeenCalledTimes(3);
  });

  it('drops everything on discard', async () => {
    session.record('cam'); tick(2); session.discard();
    expect(await session.finish()).toEqual([]);
  });

  it('follows a jump in the ad', async () => {
    session.record('cam'); tick(2);
    adTime = 30; tick(1); tick(1);
    const [segment] = await session.finish();
    expect(segment.timeMap).toEqual([[0, 0], [3, 31]]);
  });
});

describe('AdTimeline', () => {
  it('follows a frozen ad and ignores small drift and bad numbers', () => {
    const timeline = new AdTimeline();
    timeline.sample(0, 0); timeline.sample(1, 1.2); timeline.sample(2, NaN);
    timeline.sample(3, 1.2); timeline.sample(4, 2.2);
    expect(timeline.points).toEqual([[0, 0], [3, 1.2]]);
  });

  it('never grows past the server limit', () => {
    const timeline = new AdTimeline();
    for (let i = 0; i < 900; i += 1) timeline.sample(i, 0);
    expect(timeline.points).toHaveLength(MAX_TIMELINE_POINTS);
  });
});
