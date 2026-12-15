const MAX_DRIFT_SECONDS = 0.5;
export const MAX_TIMELINE_POINTS = 500;

const round = (value) => Math.round(Math.max(0, value) * 1000) / 1000;

export class AdTimeline {
  points = [];

  sample(recordedSeconds, adSeconds) {
    if (!Number.isFinite(recordedSeconds) || !Number.isFinite(adSeconds)) return;
    const last = this.points[this.points.length - 1];
    if (last) {
      const expected = last[1] + (recordedSeconds - last[0]);
      if (Math.abs(expected - adSeconds) <= MAX_DRIFT_SECONDS) return;
    }
    if (this.points.length >= MAX_TIMELINE_POINTS) return;
    this.points.push([round(recordedSeconds), round(adSeconds)]);
  }
}
