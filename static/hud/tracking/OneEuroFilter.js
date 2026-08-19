function smoothingFactor(te, cutoff) {
  const r = 2 * Math.PI * cutoff * te;
  return r / (r + 1);
}

function exponentialSmoothing(a, x, xPrev) {
  return a * x + (1 - a) * xPrev;
}

// Standard One Euro Filter: adapts its cutoff to signal speed, so a still
// hand gets heavy smoothing (kills jitter) while a fast motion gets light
// smoothing (kills lag) — a single fixed-alpha EMA cannot do both at once.
export class OneEuroFilter {
  constructor({ minCutoff = 1.0, beta = 0.0, dCutoff = 1.0 } = {}) {
    this.minCutoff = minCutoff;
    this.beta = beta;
    this.dCutoff = dCutoff;
    this._xPrev = null;
    this._dxPrev = 0;
    this._tPrev = null;
  }

  filter(x, timestampMs) {
    const t = timestampMs / 1000;

    if (this._tPrev === null) {
      this._tPrev = t;
      this._xPrev = x;
      this._dxPrev = 0;
      return x;
    }

    const te = Math.max(t - this._tPrev, 1e-6);

    const dx = (x - this._xPrev) / te;
    const aD = smoothingFactor(te, this.dCutoff);
    const dxHat = exponentialSmoothing(aD, dx, this._dxPrev);

    const cutoff = this.minCutoff + this.beta * Math.abs(dxHat);
    const a = smoothingFactor(te, cutoff);
    const xHat = exponentialSmoothing(a, x, this._xPrev);

    this._tPrev = t;
    this._xPrev = xHat;
    this._dxPrev = dxHat;

    return xHat;
  }

  reset() {
    this._xPrev = null;
    this._dxPrev = 0;
    this._tPrev = null;
  }
}
