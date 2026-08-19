import { Renderer } from "./Renderer.js";
import { applyHomography } from "../vision/Homography.js";

// MediaPipe's standard 21-point hand connection graph.
const HAND_CONNECTIONS = [
  [0, 1], [1, 2], [2, 3], [3, 4],
  [0, 5], [5, 6], [6, 7], [7, 8],
  [0, 9], [9, 10], [10, 11], [11, 12],
  [0, 13], [13, 14], [14, 15], [15, 16],
  [0, 17], [17, 18], [18, 19], [19, 20],
  [5, 9], [9, 13], [13, 17],
];

export class Canvas2DRenderer extends Renderer {
  constructor(canvas, config) {
    super();
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.config = config;
  }

  drawFrame({
    video,
    smoothedFrame,
    cursor,
    cursorActive,
    clickEffects,
    now,
    objects,
    gestureState,
    swipeEffects,
    tableObjects,
    tableHomography,
    calibrationPoints,
  }) {
    const { ctx, canvas, config } = this;

    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    if (video && video.readyState >= 2) {
      if (config.camera.mirror) {
        ctx.save();
        ctx.translate(canvas.width, 0);
        ctx.scale(-1, 1);
        ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
        ctx.restore();
      } else {
        ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
      }
    }

    // Landmarks are already mirror-corrected upstream (HandTrackingService),
    // so they're drawn here in plain, unflipped canvas space.
    if (smoothedFrame) {
      for (const hand of smoothedFrame.hands) {
        this._drawSkeleton(hand.landmarks, gestureState);
      }
    }

    if (tableHomography && tableObjects && tableObjects.length) {
      this._drawTableObjects(tableObjects, tableHomography);
    }

    if (calibrationPoints && calibrationPoints.length) {
      this._drawCalibrationPoints(calibrationPoints);
    }

    if (objects && objects.length) {
      this._drawObjects(objects);
    }

    if (cursor) {
      this._drawCursor(cursor, cursorActive);
    }

    if (clickEffects && clickEffects.length) {
      this._drawClickEffects(clickEffects, now);
    }

    if (swipeEffects && swipeEffects.length) {
      this._drawSwipeEffects(swipeEffects, now);
    }
  }

  // Objects carry their own normalized geometry (same [0,1] convention as
  // landmarks and cursor: rects use x/y/width/height, circles use
  // cx/cy/radius) plus an interaction `state` computed by InteractionManager
  // — this method only renders, never decides state.
  _drawObjects(objects) {
    for (const obj of objects) {
      if (obj.shape === "circle") {
        this._drawCircleObject(obj);
      } else {
        this._drawRectObject(obj);
      }
    }
  }

  // Engaged covers both "dragging" (a card following the cursor) and
  // "active" (a button/icon being pressed) — both mean the pinch is
  // currently acting on this object. `activated` is a separate, persistent
  // toggle so a click-only object still shows something after the pinch
  // releases, instead of the state flashing and leaving no visible trace.
  _styleFor(obj) {
    const engaged = obj.state === "dragging" || obj.state === "active";
    const isHover = obj.state === "hover";

    const fill = engaged
      ? "rgba(255, 200, 0, 0.18)"
      : isHover
      ? "rgba(0, 220, 255, 0.15)"
      : obj.activated
      ? "rgba(0, 255, 140, 0.08)"
      : "rgba(0, 220, 255, 0.06)";

    const stroke = engaged
      ? "rgba(255, 200, 0, 0.95)"
      : isHover
      ? "rgba(0, 255, 255, 0.95)"
      : obj.activated
      ? "rgba(0, 255, 140, 0.7)"
      : "rgba(0, 220, 255, 0.5)";

    const lineWidth = engaged || isHover ? 2 : 1;

    return { fill, stroke, lineWidth };
  }

  _drawRectObject(obj) {
    const { ctx, canvas } = this;
    const x = obj.x * canvas.width;
    const y = obj.y * canvas.height;
    const w = obj.width * canvas.width;
    const h = obj.height * canvas.height;
    const { fill, stroke, lineWidth } = this._styleFor(obj);

    ctx.save();
    ctx.fillStyle = fill;
    ctx.strokeStyle = stroke;
    ctx.lineWidth = lineWidth;
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, 8);
    ctx.fill();
    ctx.stroke();
    ctx.restore();

    this._drawLabel(obj.label, x + w / 2, y + h / 2);
  }

  // Drawn as an ellipse (rx/ry scaled independently by canvas width/height)
  // rather than a true circle so it exactly matches InteractionManager's
  // hit test, which compares raw normalized x/y distance without correcting
  // for the canvas's aspect ratio.
  _drawCircleObject(obj) {
    const { ctx, canvas } = this;
    const cx = obj.cx * canvas.width;
    const cy = obj.cy * canvas.height;
    const rx = obj.radius * canvas.width;
    const ry = obj.radius * canvas.height;
    const { fill, stroke, lineWidth } = this._styleFor(obj);

    ctx.save();
    ctx.fillStyle = fill;
    ctx.strokeStyle = stroke;
    ctx.lineWidth = lineWidth;
    ctx.beginPath();
    ctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    ctx.restore();

    this._drawLabel(obj.label, cx, cy);
  }

  _drawLabel(label, x, y) {
    if (!label) return;
    const { ctx } = this;
    ctx.save();
    ctx.fillStyle = "rgba(200, 245, 255, 0.9)";
    ctx.font = "13px monospace";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(label, x, y);
    ctx.restore();
  }

  // Table-anchored objects are defined in table space ([0,1]x[0,1], same
  // convention as everything else) and projected through the calibration
  // homography before drawing — a homography turns an axis-aligned rect
  // into a general quadrilateral (not necessarily a rect on screen), so
  // these are drawn as projected polygons rather than reusing
  // roundRect/ellipse like the camera-space objects.
  _drawTableObjects(objects, homography) {
    for (const obj of objects) {
      const shapePoints =
        obj.shape === "circle" ? this._circlePolygon(obj) : this._rectCorners(obj);
      const projected = shapePoints.map((p) => applyHomography(homography, p));
      this._drawProjectedPolygon(projected, obj);
    }
  }

  _rectCorners(obj) {
    return [
      { x: obj.x, y: obj.y },
      { x: obj.x + obj.width, y: obj.y },
      { x: obj.x + obj.width, y: obj.y + obj.height },
      { x: obj.x, y: obj.y + obj.height },
    ];
  }

  // A circle has no exact equivalent under a projective transform, so it's
  // approximated as a many-sided polygon sampled around its table-space
  // boundary — dense enough (24 points) that the projected result still
  // reads as a smooth (if perspective-skewed) curve.
  _circlePolygon(obj, segments = 24) {
    const points = [];
    for (let i = 0; i < segments; i++) {
      const angle = (i / segments) * Math.PI * 2;
      points.push({
        x: obj.cx + Math.cos(angle) * obj.radius,
        y: obj.cy + Math.sin(angle) * obj.radius,
      });
    }
    return points;
  }

  _drawProjectedPolygon(points, obj) {
    const { ctx, canvas } = this;
    const { fill, stroke, lineWidth } = this._styleFor(obj);
    const pixelPoints = points.map((p) => ({ x: p.x * canvas.width, y: p.y * canvas.height }));

    ctx.save();
    ctx.fillStyle = fill;
    ctx.strokeStyle = stroke;
    ctx.lineWidth = lineWidth;
    ctx.beginPath();
    ctx.moveTo(pixelPoints[0].x, pixelPoints[0].y);
    for (const p of pixelPoints.slice(1)) ctx.lineTo(p.x, p.y);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    ctx.restore();

    const centroid = pixelPoints.reduce(
      (sum, p) => ({ x: sum.x + p.x / pixelPoints.length, y: sum.y + p.y / pixelPoints.length }),
      { x: 0, y: 0 }
    );
    this._drawLabel(obj.label, centroid.x, centroid.y);
  }

  // Dots at each corner already pinched during calibration, so the user
  // sees their taps register before the 4th corner completes the quad.
  _drawCalibrationPoints(points) {
    const { ctx, canvas } = this;
    ctx.save();
    ctx.fillStyle = "rgba(255, 200, 0, 0.9)";
    for (const p of points) {
      ctx.beginPath();
      ctx.arc(p.x * canvas.width, p.y * canvas.height, 6, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
  }

  _drawCursor(cursor, active) {
    const { ctx, canvas } = this;
    const x = cursor.x * canvas.width;
    const y = cursor.y * canvas.height;

    const glowColor = active ? "rgba(255, 200, 0, 0.35)" : "rgba(0, 220, 255, 0.35)";
    const ringColor = active ? "rgba(255, 200, 0, 0.9)" : "rgba(0, 220, 255, 0.9)";
    const dotColor = active ? "rgba(255, 230, 120, 0.95)" : "rgba(0, 255, 200, 0.95)";
    const dotRadius = active ? 7 : 4;

    ctx.save();

    ctx.strokeStyle = glowColor;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.arc(x, y, 22, 0, Math.PI * 2);
    ctx.stroke();

    ctx.strokeStyle = ringColor;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(x, y, 14, 0, Math.PI * 2);
    ctx.stroke();

    ctx.fillStyle = dotColor;
    ctx.beginPath();
    ctx.arc(x, y, dotRadius, 0, Math.PI * 2);
    ctx.fill();

    ctx.restore();
  }

  // Pinch-triggered clicks fire a short outward ring at the cursor position
  // so a single instantaneous event still reads as visible feedback.
  _drawClickEffects(effects, now) {
    const { ctx, canvas, config } = this;
    const duration = config.gesture.clickEffectDurationMs;

    ctx.save();
    for (const effect of effects) {
      const age = now - effect.startTime;
      if (age < 0 || age > duration) continue;
      const t = age / duration;
      const radius = 14 + t * 26;
      const x = effect.x * canvas.width;
      const y = effect.y * canvas.height;

      ctx.strokeStyle = `rgba(255, 200, 0, ${0.9 * (1 - t)})`;
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(x, y, radius, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.restore();
  }

  // Tints the whole skeleton by the current sustained gesture, so a pose
  // (open palm, closed fist, pinch) reads as instant feedback on the hand
  // itself, not just in the debug overlay.
  _skeletonColors(gestureState) {
    switch (gestureState) {
      case "PINCH_HOLD":
        return { line: "rgba(255, 200, 0, 0.9)", dot: "rgba(255, 230, 120, 0.95)" };
      case "OPEN_PALM":
        return { line: "rgba(220, 255, 255, 0.9)", dot: "rgba(255, 255, 255, 0.95)" };
      case "CLOSED_HAND":
        return { line: "rgba(255, 120, 60, 0.9)", dot: "rgba(255, 160, 90, 0.95)" };
      default:
        return { line: "rgba(0, 220, 255, 0.85)", dot: "rgba(0, 255, 200, 0.95)" };
    }
  }

  _drawSkeleton(landmarks, gestureState) {
    const { ctx, canvas } = this;
    const { line, dot } = this._skeletonColors(gestureState);

    ctx.strokeStyle = line;
    ctx.lineWidth = 2;
    ctx.beginPath();
    for (const [a, b] of HAND_CONNECTIONS) {
      const pa = landmarks[a];
      const pb = landmarks[b];
      ctx.moveTo(pa.x * canvas.width, pa.y * canvas.height);
      ctx.lineTo(pb.x * canvas.width, pb.y * canvas.height);
    }
    ctx.stroke();

    ctx.fillStyle = dot;
    for (const lm of landmarks) {
      ctx.beginPath();
      ctx.arc(lm.x * canvas.width, lm.y * canvas.height, 4, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  // A swipe is instantaneous, so the only feedback is a short label flash
  // (with direction arrow) fading out at screen center.
  _drawSwipeEffects(effects, now) {
    const { ctx, canvas, config } = this;
    const duration = config.gesture.swipeEffectDurationMs;

    ctx.save();
    for (const effect of effects) {
      const age = now - effect.startTime;
      if (age < 0 || age > duration) continue;
      const alpha = 0.9 * (1 - age / duration);
      const arrow = effect.direction === "right" ? "→" : "←";

      ctx.fillStyle = `rgba(0, 255, 200, ${alpha})`;
      ctx.font = "bold 28px monospace";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(`SWIPE ${arrow}`, canvas.width / 2, canvas.height * 0.5);
    }
    ctx.restore();
  }
}
