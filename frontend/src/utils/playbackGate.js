export class PlaybackGate {
  constructor(getVideo) {
    this.getVideo = getVideo;
    this.reset();
  }

  reset() {
    this.reasons = new Set();
    this.hasStarted = false;
    this.shouldPlay = false;
  }

  get isBlocked() {
    return this.reasons.size > 0;
  }

  markStarted() {
    this.hasStarted = true;
  }

  block(reason, { startsVideo = false } = {}) {
    const video = this.getVideo();
    if (!this.isBlocked) {
      this.shouldPlay = Boolean(video && !video.paused) || (startsVideo && !this.hasStarted);
    }
    this.reasons.add(reason);
    if (video && !video.paused) video.pause();
  }

  unblock(reason) {
    if (!this.reasons.delete(reason) || this.isBlocked) return;
    const video = this.getVideo();
    if (this.shouldPlay && video && !video.ended) video.play()?.catch(() => {});
    this.shouldPlay = false;
  }
}
