import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FaceGate } from '../faceGate';
import { PlaybackGate } from '../playbackGate';

const MET = { faceCriteriaMet: true, hasFace: true };
const VISIBLE = { faceCriteriaMet: false, hasFace: true };
const GONE = { faceCriteriaMet: false, hasFace: false };

describe('FaceGate', () => {
  let gate, now;

  beforeEach(() => { gate = new FaceGate(); now = 0; });

  const feed = (result, ms) => {
    const end = now + ms;
    while (now < end) { now += 150; gate.result(result, now); }
  };

  it('waits for a face, then opens', () => {
    gate.start();
    feed(GONE, 600);
    expect(gate.isBlocked).toBe(true);
    feed(MET, 150);
    expect([gate.state, gate.isBlocked]).toEqual(['present', false]);
  });

  it('stays open after the check was skipped, until a face was seen', () => {
    gate.start(); gate.skipCheck();
    feed(GONE, 10000);
    expect(gate.isBlocked).toBe(false);
    feed(MET, 150); feed(GONE, 1800);
    expect(gate.state).toBe('away');
  });

  it('ignores a blink and a quick look away', () => {
    gate.start(); feed(MET, 150); feed(GONE, 1200); feed(MET, 150); feed(GONE, 1200);
    expect(gate.state).toBe('present');
  });

  it('blocks when the viewer leaves and opens on return', () => {
    gate.start(); feed(MET, 150); feed(GONE, 60000);
    expect(gate.state).toBe('away');
    feed(MET, 150);
    expect(gate.state).toBe('present');
  });

  it('does not lock out a visible person it cannot read well', () => {
    gate.start(); feed(MET, 150); feed(VISIBLE, 1800);
    expect(gate.state).toBe('away');
    feed(VISIBLE, 3300);
    expect(gate.state).toBe('skipped');
  });

  it('does not block at once after a hidden tab', () => {
    gate.start(); feed(MET, 150);
    now += 60000; gate.result(GONE, now);
    expect(gate.state).toBe('present');
  });

  it('opens when detection stops', () => {
    const onChange = vi.fn();
    gate = new FaceGate(onChange);
    gate.start(); feed(MET, 150); feed(GONE, 1800); gate.open();
    expect(gate.isBlocked).toBe(false);
    expect(onChange).toHaveBeenLastCalledWith('off', 'away');
    feed(GONE, 5000);
    expect(gate.state).toBe('off');
  });
});

describe('PlaybackGate', () => {
  let video, gate;

  beforeEach(() => {
    video = { paused: true, ended: false, pause() { this.paused = true; }, play() { this.paused = false; return Promise.resolve(); } };
    gate = new PlaybackGate(() => video);
  });

  it('starts the ad after the first face check', () => {
    gate.block('face', { startsVideo: true }); gate.unblock('face');
    expect(video.paused).toBe(false);
  });

  it('does not start an ad the viewer paused', () => {
    gate.markStarted();
    gate.block('face', { startsVideo: true }); gate.unblock('face');
    expect(video.paused).toBe(true);
  });

  it('waits until every reason is gone', () => {
    video.play(); gate.markStarted();
    gate.block('hidden'); gate.block('face', { startsVideo: true });
    gate.unblock('hidden');
    expect(video.paused).toBe(true);
    gate.unblock('face');
    expect(video.paused).toBe(false);
  });

  it('never restarts a finished ad', () => {
    video.play(); gate.markStarted(); gate.block('face'); video.ended = true; gate.unblock('face');
    expect(video.paused).toBe(true);
  });

  it('ignores an unblock without a block', () => {
    gate.unblock('hidden');
    expect(video.paused).toBe(true);
  });
});
