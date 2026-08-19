import { computeHomography, invertHomography } from "./Homography.js";

const STORAGE_KEY = "sofos-hud-table-calibration";

// Clockwise from top-left, matching the same normalized [0,1] convention
// (y grows downward) used everywhere else in the HUD.
const UNIT_SQUARE = [
  { x: 0, y: 0 },
  { x: 1, y: 0 },
  { x: 1, y: 1 },
  { x: 0, y: 1 },
];

export const CORNER_LABELS = [
  "superior esquerdo",
  "superior direito",
  "inferior direito",
  "inferior esquerdo",
];

// Lets the user mark the table's usable area by pinching its 4 corners
// (reusing the existing pinch gesture) instead of requiring ArUco markers
// or OpenCV. Produces a homography between table space ([0,1]x[0,1]) and
// camera-normalized space, persisted in localStorage so it survives
// reloads until the camera moves and it needs redoing.
export class TableCalibrator {
  constructor() {
    this._points = [];
    this._collecting = false;
    this._homography = null;
    this._inverse = null;
    this._load();
  }

  isCalibrated() {
    return Boolean(this._homography);
  }

  isCollecting() {
    return this._collecting;
  }

  collectedCount() {
    return this._points.length;
  }

  getCollectedPoints() {
    return [...this._points];
  }

  nextCornerLabel() {
    return CORNER_LABELS[this._points.length];
  }

  start() {
    this._points = [];
    this._collecting = true;
    this._homography = null;
    this._inverse = null;
  }

  // Called with the camera-normalized cursor position on each pinchstart
  // while collecting. Returns true once the 4th corner completes calibration.
  addPoint(point) {
    if (!this._collecting) return false;
    this._points.push({ x: point.x, y: point.y });
    if (this._points.length < 4) return false;

    this._homography = computeHomography(UNIT_SQUARE, this._points);
    this._inverse = invertHomography(this._homography);
    this._collecting = false;
    this._save();
    return true;
  }

  getHomography() {
    return this._homography;
  }

  getInverse() {
    return this._inverse;
  }

  _save() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(this._homography));
    } catch {
      // localStorage can be unavailable (private mode, quota) — calibration
      // just won't survive a reload, not worth surfacing as an error.
    }
  }

  _load() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return;
      this._homography = JSON.parse(raw);
      this._inverse = invertHomography(this._homography);
    } catch {
      this._homography = null;
      this._inverse = null;
    }
  }
}
