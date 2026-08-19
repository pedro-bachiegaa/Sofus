export class DebugOverlay {
  constructor(rootElement) {
    this.root = rootElement;
  }

  update({ fps, trackingLatencyMs, hand, cursor, gestureState, pinchDistance, activeObject }) {
    if (!this.root) return;

    const lines = [
      `FPS: ${fps.toFixed(0)}`,
      `Tracking: ${trackingLatencyMs.toFixed(1)} ms`,
    ];

    if (hand) {
      lines.push(`Hand: ${hand.handedness ?? "?"}`);
      lines.push(`Confidence: ${(hand.confidence * 100).toFixed(0)}%`);
      const wrist = hand.landmarks[0];
      lines.push(`X: ${wrist.x.toFixed(3)}  Y: ${wrist.y.toFixed(3)}  Z: ${wrist.z.toFixed(3)}`);
    } else {
      lines.push("Hand: none");
    }

    if (cursor) {
      lines.push(`Cursor: X:${cursor.x.toFixed(3)} Y:${cursor.y.toFixed(3)}`);
    }

    if (gestureState) {
      const pinchLabel = pinchDistance != null ? pinchDistance.toFixed(3) : "-";
      lines.push(`Gesture: ${gestureState}  Pinch: ${pinchLabel}`);
    }

    if (activeObject) {
      lines.push(`Object: ${activeObject.id} (${activeObject.state})`);
    }

    this.root.textContent = lines.join("\n");
  }
}
