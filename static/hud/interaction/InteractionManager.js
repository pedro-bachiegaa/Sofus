function hitTest(cursor, obj) {
  if (obj.shape === "circle") {
    return Math.hypot(cursor.x - obj.cx, cursor.y - obj.cy) <= obj.radius;
  }
  return (
    cursor.x >= obj.x &&
    cursor.x <= obj.x + obj.width &&
    cursor.y >= obj.y &&
    cursor.y <= obj.y + obj.height
  );
}

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function dragOffsetFor(obj, cursor) {
  return obj.shape === "circle"
    ? { x: obj.cx - cursor.x, y: obj.cy - cursor.y }
    : { x: obj.x - cursor.x, y: obj.y - cursor.y };
}

function applyDrag(obj, cursor, offset) {
  if (obj.shape === "circle") {
    obj.cx = clamp(cursor.x + offset.x, obj.radius, 1 - obj.radius);
    obj.cy = clamp(cursor.y + offset.y, obj.radius, 1 - obj.radius);
  } else {
    obj.x = clamp(cursor.x + offset.x, 0, 1 - obj.width);
    obj.y = clamp(cursor.y + offset.y, 0, 1 - obj.height);
  }
}

// Turns cursor position + pinch gesture state into per-object interaction
// state (idle/hover/dragging/active), and owns the objects' positions so
// dragging can move them. Gesture logic (what counts as a pinch) stays in
// GestureEngine; hit-test geometry, shape, and "what does the pinch act on"
// live here, matching gestureEngine -> InteractionManager -> UI element.
//
// Objects come in two flavors: draggable (follow the cursor for as long as
// the pinch holds, e.g. a card) and click-only (fire once on pinchstart and
// just report an "active" state while held, e.g. a button or an icon).
export class InteractionManager {
  constructor(objects) {
    this.objects = objects;
    this._engagedId = null;
    this._dragOffset = { x: 0, y: 0 };
  }

  update(cursor, gesture) {
    if (!cursor) {
      // Hand left the frame: drop whatever was engaged rather than leaving
      // it stuck to a cursor that no longer exists.
      this._engagedId = null;
      return this._snapshot(null);
    }

    if (this._engagedId !== null) {
      if (gesture.state === "PINCH_HOLD") {
        const obj = this.objects.find((o) => o.id === this._engagedId);
        if (obj && obj.draggable) {
          applyDrag(obj, cursor, this._dragOffset);
        }
      } else {
        this._engagedId = null;
      }
      return this._snapshot(cursor);
    }

    const hovered = this.objects.find((o) => hitTest(cursor, o)) || null;

    if (hovered && gesture.events.includes("pinchstart")) {
      this._engagedId = hovered.id;
      if (hovered.draggable) {
        this._dragOffset = dragOffsetFor(hovered, cursor);
      } else {
        hovered.activated = !hovered.activated;
        hovered.onActivate?.(hovered.activated);
      }
    }

    return this._snapshot(cursor, hovered);
  }

  _snapshot(cursor, hovered) {
    return this.objects.map((obj) => {
      const engaged = obj.id === this._engagedId;
      const state = engaged
        ? obj.draggable
          ? "dragging"
          : "active"
        : hovered && obj.id === hovered.id
        ? "hover"
        : "idle";
      return { ...obj, state };
    });
  }
}
