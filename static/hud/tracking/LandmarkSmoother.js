import { OneEuroFilter } from "./OneEuroFilter.js";

const NUM_LANDMARKS = 21;

// Applies a One Euro filter to every landmark's x/y/z, per hand. Raw
// HandFrame in, SmoothedHandFrame (same shape) out — everything downstream
// (gestures, rendering) reads only the smoothed values.
export class LandmarkSmoother {
  constructor(config) {
    this.config = config;
    this._filtersByHand = new Map();
  }

  _getFiltersFor(handedness) {
    const key = handedness || "Unknown";
    if (!this._filtersByHand.has(key)) {
      const makeAxisFilters = () =>
        Array.from(
          { length: NUM_LANDMARKS },
          () =>
            new OneEuroFilter({
              minCutoff: this.config.smoothing.smoothingFactor,
              beta: this.config.smoothing.beta,
            })
        );
      this._filtersByHand.set(key, {
        x: makeAxisFilters(),
        y: makeAxisFilters(),
        z: makeAxisFilters(),
      });
    }
    return this._filtersByHand.get(key);
  }

  process(handFrame) {
    const smoothedHands = handFrame.hands.map((hand) => {
      const filters = this._getFiltersFor(hand.handedness);
      const landmarks = hand.landmarks.map((lm, i) => ({
        x: filters.x[i].filter(lm.x, handFrame.timestampMs),
        y: filters.y[i].filter(lm.y, handFrame.timestampMs),
        z: filters.z[i].filter(lm.z, handFrame.timestampMs),
      }));
      return { ...hand, landmarks };
    });

    // Drop filters for hands no longer present so a re-appearing hand starts
    // fresh instead of jumping from a stale filtered position.
    const present = new Set(handFrame.hands.map((h) => h.handedness || "Unknown"));
    for (const key of this._filtersByHand.keys()) {
      if (!present.has(key)) this._filtersByHand.delete(key);
    }

    return { timestampMs: handFrame.timestampMs, hands: smoothedHands };
  }
}
