export const AWAY_AFTER_MS = 1500;
export const VISIBLE_ENOUGH_MS = 3000;
const LONG_GAP_MS = 1000;

export class FaceGate {
  constructor(onChange = () => {}) {
    this.onChange = onChange;
    this.state = 'off';
    this._reset();
  }

  get isBlocked() {
    return this.state === 'checking' || this.state === 'away';
  }

  start() {
    this._reset();
    this._set('checking');
  }

  skipCheck() {
    if (this.state === 'checking') this._set('skipped');
  }

  open() {
    this._set('off');
  }

  result({ faceCriteriaMet, hasFace }, now) {
    if (this.state === 'off') return;
    const wasInterrupted = this.lastResultAt !== null && now - this.lastResultAt > LONG_GAP_MS;
    this.lastResultAt = now;
    if (wasInterrupted) {
      this.lastMetAt = now;
      this.visibleSince = null;
    }

    if (faceCriteriaMet) {
      this.lastMetAt = now;
      this.visibleSince = null;
      this._set('present');
    } else if (this.state === 'present' && now - this.lastMetAt >= AWAY_AFTER_MS) {
      this.visibleSince = hasFace ? now : null;
      this._set('away');
    } else if (this.state === 'away') {
      this._checkVisible(hasFace, now);
    }
  }

  _checkVisible(hasFace, now) {
    if (!hasFace) {
      this.visibleSince = null;
    } else if (this.visibleSince === null) {
      this.visibleSince = now;
    } else if (now - this.visibleSince >= VISIBLE_ENOUGH_MS) {
      this._set('skipped');
    }
  }

  _reset() {
    this.lastMetAt = null;
    this.lastResultAt = null;
    this.visibleSince = null;
  }

  _set(state) {
    if (state === this.state) return;
    const previous = this.state;
    this.state = state;
    this.onChange(state, previous);
  }
}
