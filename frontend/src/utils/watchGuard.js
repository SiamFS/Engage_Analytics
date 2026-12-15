const TOLERANCE_SECONDS = 0.3;

export class WatchGuard {
  constructor() {
    this.isActive = false;
    this.reset();
  }

  reset() {
    this.furthest = 0;
    this.position = 0;
  }

  setActive(isActive) {
    this.isActive = isActive;
  }

  watched(seconds) {
    if (this.position <= this.furthest + TOLERANCE_SECONDS) {
      this.furthest = Math.max(this.furthest, seconds);
    }
    this.position = seconds;
  }

  jumped(seconds) {
    this.position = seconds;
  }

  isAhead(seconds) {
    return this.isActive && seconds > this.furthest + TOLERANCE_SECONDS;
  }

  allowed(seconds) {
    return this.isAhead(seconds) ? this.furthest : seconds;
  }
}
