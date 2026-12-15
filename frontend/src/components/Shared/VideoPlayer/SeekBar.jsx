import { useEffect, useRef, useState } from 'react';
import PropTypes from 'prop-types';

const KNOB_SIZE = 14;

const SeekBar = ({ currentTime, duration, onSeek, onDrag, formatTime }) => {
  const [dragTime, setDragTime] = useState(null);
  const inputRef = useRef(null);
  const onSeekRef = useRef(onSeek);

  useEffect(() => { onSeekRef.current = onSeek; }, [onSeek]);

  useEffect(() => {
    const input = inputRef.current;
    const handleRelease = () => {
      onSeekRef.current(Number(input.value));
      setDragTime(null);
    };
    input.addEventListener('change', handleRelease);
    return () => input.removeEventListener('change', handleRelease);
  }, []);

  const isReady = Number.isFinite(duration) && duration > 0;
  const max = isReady ? duration : 0;
  const shownTime = Math.min(dragTime ?? currentTime, max);
  const fraction = isReady ? shownTime / max : 0;
  const knobLeft = `calc(${fraction * 100}% - ${fraction * KNOB_SIZE}px)`;

  return (
    <div className="relative h-6 flex items-center">
      <div className="absolute inset-x-0 h-1.5 bg-surface-500/50 rounded-full overflow-hidden pointer-events-none">
        <div
          className="h-full bg-brand-500"
          style={{ width: `calc(${fraction * 100}% + ${(0.5 - fraction) * KNOB_SIZE}px)` }}
        />
      </div>
      <input
        ref={inputRef}
        type="range"
        min="0"
        max={max}
        step="any"
        value={shownTime}
        disabled={!isReady}
        onChange={(e) => {
          setDragTime(Number(e.target.value));
          onDrag?.();
        }}
        className="peer absolute inset-0 w-full h-full m-0 opacity-0 cursor-pointer touch-none disabled:cursor-default"
        aria-label="Video position"
        aria-valuetext={`${formatTime(shownTime)} of ${formatTime(max)}`}
      />
      <div
        className={`absolute bg-white rounded-full shadow-md pointer-events-none transition-transform peer-hover:scale-125 peer-focus-visible:ring-2 peer-focus-visible:ring-brand-400 ${
          dragTime === null ? '' : 'scale-125'
        }`}
        style={{ left: knobLeft, width: KNOB_SIZE, height: KNOB_SIZE }}
      />
    </div>
  );
};

SeekBar.propTypes = {
  currentTime: PropTypes.number.isRequired,
  duration: PropTypes.number.isRequired,
  onSeek: PropTypes.func.isRequired,
  onDrag: PropTypes.func,
  formatTime: PropTypes.func.isRequired,
};

export default SeekBar;
