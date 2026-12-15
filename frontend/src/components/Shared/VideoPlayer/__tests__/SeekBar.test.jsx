import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import SeekBar from '../SeekBar';

const formatTime = (seconds) => `${seconds}s`;
const setup = (props = {}) => {
  const onSeek = vi.fn();
  const onDrag = vi.fn();
  render(<SeekBar currentTime={2} duration={14} onSeek={onSeek} onDrag={onDrag} formatTime={formatTime} {...props} />);
  return { onSeek, onDrag, bar: screen.getByLabelText('Video position') };
};
const release = (bar) => bar.dispatchEvent(new Event('change', { bubbles: true }));

describe('SeekBar', () => {
  afterEach(cleanup);

  it('shows the video position', () => {
    const { bar } = setup();
    expect(bar.value).toBe('2');
    expect(bar.max).toBe('14');
  });

  it('moves with the finger but jumps once, on release', () => {
    const { bar, onSeek, onDrag } = setup();
    fireEvent.input(bar, { target: { value: '6' } });
    fireEvent.input(bar, { target: { value: '9' } });
    expect(bar.value).toBe('9');
    expect(onDrag).toHaveBeenCalledTimes(2);
    expect(onSeek).not.toHaveBeenCalled();
    release(bar);
    expect(onSeek).toHaveBeenCalledTimes(1);
    expect(onSeek).toHaveBeenCalledWith(9);
  });

  it.each([0, NaN, Infinity])('cannot be used when the length is %s', (duration) => {
    const { bar } = setup({ duration });
    expect(bar.disabled).toBe(true);
  });
});
