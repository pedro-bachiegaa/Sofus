import {
  HandLandmarker,
  FilesetResolver,
} from "../vendor/tasks-vision/vision_bundle.mjs";

// Abstract contract every hand-tracking provider must satisfy. Nothing
// outside this file should ever import MediaPipe directly — swapping to a
// depth sensor / Leap Motion later means writing a new class here, with the
// same three methods, emitting the same HandFrame shape.
export class HandTrackingService {
  async init(config) {
    throw new Error("not implemented");
  }

  // Returns a HandFrame:
  // {
  //   timestampMs: number,
  //   hands: [{ handedness, confidence, landmarks: [{x,y,z}, ...21], worldLandmarks }]
  // }
  detect(videoElement, timestampMs) {
    throw new Error("not implemented");
  }

  dispose() {}
}

export class MediaPipeHandTrackingService extends HandTrackingService {
  constructor() {
    super();
    this._landmarker = null;
    this._mirror = true;
  }

  async init(config) {
    this._mirror = config.camera.mirror;

    const wasmBase = new URL("../vendor/tasks-vision/wasm", import.meta.url).href;
    const modelPath = new URL("../vendor/hand_landmarker.task", import.meta.url).href;

    const vision = await FilesetResolver.forVisionTasks(wasmBase);

    const baseOptions = {
      modelAssetPath: modelPath,
      delegate: "CPU",
    };

    try {
      this._landmarker = await HandLandmarker.createFromOptions(vision, {
        baseOptions,
        runningMode: "VIDEO",
        numHands: config.tracking.maxHands,
        minHandDetectionConfidence: config.tracking.minDetectionConfidence,
        minTrackingConfidence: config.tracking.minTrackingConfidence,
      });
    } catch (err) {
      // GPU delegate can fail on some setups (no WebGL2, driver issues) —
      // fall back to CPU rather than leaving the whole HUD unusable.
      this._landmarker = await HandLandmarker.createFromOptions(vision, {
        baseOptions: { ...baseOptions, delegate: "CPU" },
        runningMode: "VIDEO",
        numHands: config.tracking.maxHands,
        minHandDetectionConfidence: config.tracking.minDetectionConfidence,
        minTrackingConfidence: config.tracking.minTrackingConfidence,
      });
    }
  }

  detect(videoElement, timestampMs) {
    if (!this._landmarker) {
      return { timestampMs, hands: [] };
    }

    const result = this._landmarker.detectForVideo(videoElement, timestampMs);

    const hands = (result.landmarks || []).map((landmarks, i) => {
      const handednessInfo = result.handednesses?.[i]?.[0];
      const worldLandmarks = result.worldLandmarks?.[i] || null;

      const mappedLandmarks = landmarks.map((lm) => ({
        x: this._mirror ? 1 - lm.x : lm.x,
        y: lm.y,
        z: lm.z,
      }));

      return {
        handedness: this._mapHandedness(handednessInfo?.categoryName),
        confidence: handednessInfo?.score ?? 0,
        landmarks: mappedLandmarks,
        worldLandmarks,
      };
    });

    return { timestampMs, hands };
  }

  _mapHandedness(categoryName) {
    if (!categoryName) return null;
    // MediaPipe reports handedness from the camera's point of view. Once we
    // mirror the image for display (so it feels like a mirror to the user),
    // left/right must swap too, or the label would contradict what's on screen.
    if (!this._mirror) return categoryName;
    return categoryName === "Left" ? "Right" : "Left";
  }

  dispose() {
    this._landmarker?.close();
    this._landmarker = null;
  }
}
