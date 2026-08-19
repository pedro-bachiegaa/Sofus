export const CONFIG = Object.freeze({
  camera: {
    deviceIndex: 0,
    width: 640,
    height: 480,
    mirror: true,
    targetFps: 30,
  },
  tracking: {
    minDetectionConfidence: 0.6,
    minTrackingConfidence: 0.5,
    maxHands: 1,
  },
  smoothing: {
    smoothingFactor: 0.5,
    beta: 0.007,
  },
  gesture: {
    pinchThreshold: 0.35,
    pinchReleaseThreshold: 0.5,
    gestureHoldTime: 150,
    poseDebounceMs: 100,
    swipeCooldownMs: 600,
    clickEffectDurationMs: 350,
    swipeWindowMs: 350,
    swipeDistanceThreshold: 0.16,
    swipeMaxVerticalRatio: 0.6,
    swipeEffectDurationMs: 400,
  },
  cursor: {
    cursorSpeed: 1.0,
    deadZone: 0.01,
  },
  voice: {
    lang: "pt-BR",
    rate: 1.15,
    autoListen: true,
  },
  debug: {
    debugMode: true,
  },
});
