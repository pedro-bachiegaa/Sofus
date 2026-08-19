const THUMB_TIP = 4;
const INDEX_TIP = 8;
const WRIST = 0;
const MIDDLE_MCP = 9;

// index, middle, ring, pinky — thumb excluded, its resting angle makes the
// same tip-vs-pip distance test unreliable.
const FINGERS = [
  { pip: 6, tip: 8 },
  { pip: 10, tip: 12 },
  { pip: 14, tip: 16 },
  { pip: 18, tip: 20 },
];

function distance(a, b) {
  return Math.hypot(a.x - b.x, a.y - b.y);
}

// A finger reads as "extended" when its tip is farther from the wrist than
// its own PIP joint — curled fingers pull the tip back toward the palm.
// The 1.15 margin avoids flip-flopping right at a fully-flat finger.
function countExtendedFingers(landmarks) {
  const wrist = landmarks[WRIST];
  return FINGERS.filter(
    (f) => distance(wrist, landmarks[f.tip]) > distance(wrist, landmarks[f.pip]) * 1.15
  ).length;
}

export const GestureState = Object.freeze({
  IDLE: "IDLE",
  PINCH_HOLD: "PINCH_HOLD",
  OPEN_PALM: "OPEN_PALM",
  CLOSED_HAND: "CLOSED_HAND",
});

// Turns raw landmarks into debounced, discrete gestures:
//   - pinch (thumb+index) drives click/drag and takes priority every frame
//     over pose classification — if the fingers are pinched, we don't also
//     try to read the hand as a fist.
//   - open palm / closed hand are whole-hand poses, classified by counting
//     extended fingers.
//   - swipe is a transient event (fast, mostly-horizontal wrist movement)
//     detected independently of the sustained state, gated by a cooldown so
//     one physical swipe can't refire on every frame while it's happening.
// Every transition is debounced (gestureHoldTime for pinch, poseDebounceMs
// for palm/fist) so a brief, accidental hand shape doesn't register.
export class GestureEngine {
  constructor(config) {
    this.config = config;
    this._state = GestureState.IDLE;
    this._pinchCandidateSince = null;
    this._poseCandidate = null;
    this._poseCandidateSince = null;
    this._swipeSamples = [];
    this._lastSwipeAt = -Infinity;
  }

  update(smoothedFrame, now) {
    const hand = smoothedFrame && smoothedFrame.hands[0];
    const events = [];

    if (!hand) {
      if (this._state !== GestureState.IDLE) events.push("pinchrelease");
      this._resetTo(GestureState.IDLE);
      return { state: this._state, pinchDistance: null, events };
    }

    const landmarks = hand.landmarks;
    const palmSize = distance(landmarks[WRIST], landmarks[MIDDLE_MCP]) || 1;
    const pinchDistance = distance(landmarks[THUMB_TIP], landmarks[INDEX_TIP]) / palmSize;

    const { pinchThreshold, pinchReleaseThreshold, gestureHoldTime, poseDebounceMs } =
      this.config.gesture;

    if (this._state === GestureState.PINCH_HOLD) {
      if (pinchDistance > pinchReleaseThreshold) {
        this._resetTo(GestureState.IDLE);
        events.push("pinchrelease");
      }
    } else if (pinchDistance < pinchThreshold) {
      if (this._pinchCandidateSince === null) this._pinchCandidateSince = now;
      if (now - this._pinchCandidateSince >= gestureHoldTime) {
        this._state = GestureState.PINCH_HOLD;
        this._pinchCandidateSince = null;
        this._poseCandidate = null;
        this._poseCandidateSince = null;
        events.push("pinchstart");
      }
    } else {
      this._pinchCandidateSince = null;

      const extended = countExtendedFingers(landmarks);
      const poseCandidate =
        extended >= 4
          ? GestureState.OPEN_PALM
          : extended === 0
          ? GestureState.CLOSED_HAND
          : GestureState.IDLE;

      if (poseCandidate !== this._poseCandidate) {
        this._poseCandidate = poseCandidate;
        this._poseCandidateSince = now;
      } else if (poseCandidate !== this._state && now - this._poseCandidateSince >= poseDebounceMs) {
        this._state = poseCandidate;
        if (poseCandidate === GestureState.OPEN_PALM) events.push("openpalm");
        if (poseCandidate === GestureState.CLOSED_HAND) events.push("closedhand");
      }
    }

    if (this._state === GestureState.PINCH_HOLD) {
      this._swipeSamples = [];
    } else {
      const swipeEvent = this._detectSwipe(landmarks, now);
      if (swipeEvent) events.push(swipeEvent);
    }

    return { state: this._state, pinchDistance, events };
  }

  _resetTo(state) {
    this._state = state;
    this._pinchCandidateSince = null;
    // Force pose classification to re-debounce from scratch rather than
    // instantly reusing a stale candidate timestamp from before the pinch.
    this._poseCandidate = null;
    this._poseCandidateSince = null;
  }

  _detectSwipe(landmarks, now) {
    const { swipeWindowMs, swipeDistanceThreshold, swipeMaxVerticalRatio, swipeCooldownMs } =
      this.config.gesture;

    this._swipeSamples.push({ x: landmarks[WRIST].x, y: landmarks[WRIST].y, t: now });
    this._swipeSamples = this._swipeSamples.filter((s) => now - s.t <= swipeWindowMs);

    if (now - this._lastSwipeAt < swipeCooldownMs || this._swipeSamples.length < 2) {
      return null;
    }

    const oldest = this._swipeSamples[0];
    const latest = this._swipeSamples[this._swipeSamples.length - 1];
    const dx = latest.x - oldest.x;
    const dy = latest.y - oldest.y;

    if (Math.abs(dx) < swipeDistanceThreshold || Math.abs(dy) > Math.abs(dx) * swipeMaxVerticalRatio) {
      return null;
    }

    this._lastSwipeAt = now;
    this._swipeSamples = [];
    return dx > 0 ? "swiperight" : "swipeleft";
  }
}
