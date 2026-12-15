import { describe, expect, it } from 'vitest';
import { WatchGuard } from '../watchGuard';

const watch = (guard, from, to) => {
  for (let second = from; second <= to; second += 0.25) guard.watched(second);
};

describe('WatchGuard', () => {
  it('lets the viewer go anywhere while nothing is recorded', () => {
    expect(new WatchGuard().allowed(40)).toBe(40);
  });

  it('stops a skip at the last watched second, but lets the viewer go back', () => {
    const guard = new WatchGuard();
    guard.setActive(true);
    watch(guard, 0, 10);
    expect(guard.allowed(30)).toBe(10);
    expect(guard.allowed(4)).toBe(4);
    guard.jumped(4);
    expect(guard.allowed(10)).toBe(10);
  });

  it('does not count a part that was skipped with the webcam off', () => {
    const guard = new WatchGuard();
    watch(guard, 0, 5);
    guard.jumped(40);
    watch(guard, 40, 50);
    guard.setActive(true);
    expect(guard.allowed(50)).toBe(5);
  });

  it('counts again after the viewer returns to the watched part', () => {
    const guard = new WatchGuard();
    watch(guard, 0, 5);
    guard.jumped(40);
    guard.jumped(3);
    watch(guard, 3, 8);
    guard.setActive(true);
    expect(guard.allowed(40)).toBe(8);
  });

  it('keeps counting when the browser was slow to report the time', () => {
    const guard = new WatchGuard();
    guard.setActive(true);
    guard.watched(1);
    guard.watched(9);
    expect(guard.allowed(20)).toBe(9);
  });

  it('starts from zero for the next ad', () => {
    const guard = new WatchGuard();
    guard.setActive(true);
    watch(guard, 0, 10);
    guard.reset();
    expect(guard.allowed(5)).toBe(0);
  });
});
