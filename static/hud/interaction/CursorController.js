const INDEX_FINGERTIP = 8;

function clamp01(value) {
  return Math.min(1, Math.max(0, value));
}

// Drives a single virtual cursor from the index fingertip landmark. Outputs
// normalized [0,1] coordinates in canvas space — same convention as hand
// landmarks — so only the renderer ever converts to pixels. Nothing here
// knows about MediaPipe; it only reads the SmoothedHandFrame shape, so a
// future multi-cursor or two-handed scheme can replace this without
// touching the renderer or main loop.
export class CursorController {
  constructor(config) {
    this.config = config;
    this._position = null;
  }

  update(smoothedFrame) {
    const hand = smoothedFrame && smoothedFrame.hands[0];
    if (!hand) {
      this._position = null;
      return null;
    }

    const tip = hand.landmarks[INDEX_FINGERTIP];
    const { cursorSpeed, deadZone } = this.config.cursor;

    // cursorSpeed is a gain around the center of the frame: >1 lets a
    // comfortable hand excursion reach the canvas edges instead of only
    // the raw fraction of the frame the hand physically covers.
    const candidate = {
      x: clamp01(0.5 + (tip.x - 0.5) * cursorSpeed),
      y: clamp01(0.5 + (tip.y - 0.5) * cursorSpeed),
    };

    if (this._position) {
      const dx = candidate.x - this._position.x;
      const dy = candidate.y - this._position.y;
      if (Math.hypot(dx, dy) < deadZone) {
        return this._position;
      }
    }

    this._position = candidate;
    return this._position;
  }
}
