import { CONFIG } from "./config.js";
import { CameraService } from "./services/CameraService.js";
import { MediaPipeHandTrackingService } from "./services/HandTrackingService.js";
import { LandmarkSmoother } from "./tracking/LandmarkSmoother.js";
import { CursorController } from "./interaction/CursorController.js";
import { InteractionManager } from "./interaction/InteractionManager.js";
import { GestureEngine } from "./gesture/GestureEngine.js";
import { Canvas2DRenderer } from "./render/Canvas2DRenderer.js";
import { DebugOverlay } from "./debug/DebugOverlay.js";
import { SpeechService } from "./speech/SpeechService.js";
import { sanitizeForSpeech, splitCompleteSentences } from "./speech/textUtils.js";
import { AgentClient } from "./agent/AgentClient.js";
import { matchOpenIntent } from "./agent/ActionIntents.js";
import { AgentPanel } from "./ui/AgentPanel.js";
import { applyHomography } from "./vision/Homography.js";
import { TableCalibrator } from "./vision/TableCalibrator.js";
import { CalibrationPanel } from "./ui/CalibrationPanel.js";

async function main() {
  const video = document.getElementById("camera-feed");
  const canvas = document.getElementById("hud-canvas");
  const debugRoot = document.getElementById("debug-overlay");
  const statusEl = document.getElementById("status-message");

  canvas.width = CONFIG.camera.width;
  canvas.height = CONFIG.camera.height;

  const camera = new CameraService(CONFIG.camera);
  const tracker = new MediaPipeHandTrackingService();
  const smoother = new LandmarkSmoother(CONFIG);
  const cursorController = new CursorController(CONFIG);
  const gestureEngine = new GestureEngine(CONFIG);
  // FASE 5 test scene: a draggable card (rect), a click-only button (rect),
  // and a click-only icon (circle) — enough shape/interaction variety to
  // prove InteractionManager generalizes beyond the single FASE 4 card.
  // button-1 doubles as the FASE 7 mic control (wired up below): with
  // always-listening on, pinching it is a manual interrupt — cuts off
  // whatever Sofos is saying and makes sure listening is running.
  // "CALIBRAR" starts/redoes the FASE 8 table calibration (wired up below);
  // it lives here, in camera space, so it's always reachable regardless of
  // whether the table has been calibrated yet.
  const sceneObjects = [
    { id: "card-1", shape: "rect", x: 0.4, y: 0.4, width: 0.2, height: 0.15, label: "CARD", draggable: true },
    { id: "button-1", shape: "rect", x: 0.05, y: 0.06, width: 0.16, height: 0.08, label: "MIC", draggable: false, activated: false },
    { id: "icon-1", shape: "circle", cx: 0.9, cy: 0.15, radius: 0.05, label: "APP", draggable: false, activated: false },
    { id: "calibrate-1", shape: "rect", x: 0.05, y: 0.86, width: 0.22, height: 0.08, label: "CALIBRAR", draggable: false, activated: false },
  ];
  const interactionManager = new InteractionManager(sceneObjects);

  // FASE 8 test scene, matching the Spotify/Notícias/Sistema/Apps mockup
  // from the spec — defined in table space ([0,1]x[0,1]) rather than camera
  // space, so it only renders/reacts once a calibration homography exists.
  const tableObjects = [
    { id: "spotify", shape: "rect", x: 0.05, y: 0.08, width: 0.35, height: 0.25, label: "SPOTIFY", draggable: false, activated: false },
    { id: "noticias", shape: "rect", x: 0.6, y: 0.08, width: 0.35, height: 0.25, label: "NOTICIAS", draggable: false, activated: false },
    { id: "sistema", shape: "rect", x: 0.05, y: 0.67, width: 0.35, height: 0.25, label: "SISTEMA", draggable: false, activated: false },
    { id: "apps", shape: "rect", x: 0.6, y: 0.67, width: 0.35, height: 0.25, label: "APPS", draggable: false, activated: false },
  ];
  const tableInteractionManager = new InteractionManager(tableObjects);
  const tableCalibrator = new TableCalibrator();

  const renderer = new Canvas2DRenderer(canvas, CONFIG);
  const debugOverlay = new DebugOverlay(debugRoot);
  const speech = new SpeechService({ lang: CONFIG.voice.lang, rate: CONFIG.voice.rate });
  const agentClient = new AgentClient();
  const agentPanel = new AgentPanel(document.getElementById("agent-panel"));
  const calibrationPanel = new CalibrationPanel(document.getElementById("calibration-panel"));

  debugRoot.style.display = CONFIG.debug.debugMode ? "block" : "none";

  // Speaks the reply as it streams in (sentence by sentence) instead of
  // waiting for the full text — much lower latency to first sound, and
  // matches how a person reads aloud while still composing the next
  // sentence. `spoken` tracks how much of `accumulated` has already been
  // queued so each chunk only looks at the new, unspoken tail.
  // "Abrir X" commands are matched deterministically and handled locally
  // (open the site, highlight the matching table block) instead of going
  // through the LLM — doesn't depend on a small local model reliably
  // recognizing the intent. Only questions/explanations (nothing matches
  // here) fall through to the full spoken LLM answer below.
  function handleActionIntent(intent) {
    const message = `Abrindo ${intent.label}...`;
    agentPanel.showReply(message);
    speech.enqueue(message.slice(0, -3) + ".");
    // window.open here has no real user-activation gesture behind it
    // (pinch/voice never produce one) — Chrome will block it as a popup
    // the first time; the user has to allow pop-ups for this origin once,
    // after which it works normally.
    window.open(intent.url, "_blank");
    const obj = tableObjects.find((o) => o.id === intent.id);
    if (obj) obj.activated = true;
  }

  async function handleVoiceQuery(transcript) {
    agentPanel.showTranscript(transcript);

    const intent = matchOpenIntent(transcript);
    if (intent) {
      handleActionIntent(intent);
      return;
    }

    let spoken = "";

    const speakNewText = (accumulated) => {
      const { sentences, rest } = splitCompleteSentences(accumulated.slice(spoken.length));
      for (const sentence of sentences) {
        const clean = sanitizeForSpeech(sentence);
        if (clean) speech.enqueue(clean);
      }
      spoken = accumulated.slice(0, accumulated.length - rest.length);
    };

    try {
      const fullReply = await agentClient.sendMessage(transcript, {
        onStatus: (tool) => agentPanel.showStatus(tool),
        onChunk: (_chunk, accumulated) => {
          agentPanel.showReply(accumulated);
          speakNewText(accumulated);
        },
      });
      // Flush whatever trailing text never hit a sentence-ending
      // punctuation mark (e.g. the reply just ends without one).
      const trailing = sanitizeForSpeech(fullReply.slice(spoken.length));
      if (trailing) speech.enqueue(trailing);
    } catch (err) {
      agentPanel.showError(err.message);
    }
  }

  const micButton = sceneObjects.find((o) => o.id === "button-1");

  speech.addEventListener("result", (event) => handleVoiceQuery(event.detail.transcript));
  speech.addEventListener("error", (event) => agentPanel.showError(event.detail.message));
  speech.addEventListener("start", () => agentPanel.showListening());

  // Manual interrupt: stop Sofos talking right now and make sure we're
  // listening again, regardless of whatever auto-restart timing is doing.
  micButton.onActivate = () => {
    speech.stopSpeaking();
    if (!speech.isListening() && speech.isSupported()) {
      speech.startListening({ continuous: true });
    }
  };

  const calibrateButton = sceneObjects.find((o) => o.id === "calibrate-1");
  calibrateButton.onActivate = () => {
    tableCalibrator.start();
    calibrationPanel.showStep(tableCalibrator.nextCornerLabel(), tableCalibrator.collectedCount());
  };

  function showStatus(message) {
    statusEl.textContent = message;
    statusEl.style.display = "block";
  }

  camera.addEventListener("error", (event) => {
    showStatus("Não foi possível acessar a webcam: " + event.detail.message);
  });
  camera.addEventListener("disconnected", () => {
    showStatus("Webcam desconectada.");
  });

  try {
    showStatus("Solicitando acesso à webcam...");
    await camera.start(video);
    showStatus("Carregando modelo de rastreamento de mãos...");
    await tracker.init(CONFIG);
    statusEl.style.display = "none";
  } catch (err) {
    showStatus("Erro ao iniciar: " + err.message);
    return;
  }

  if (CONFIG.voice.autoListen) {
    if (speech.isSupported()) {
      speech.startListening({ continuous: true });
    } else {
      agentPanel.showError("Reconhecimento de voz não é suportado neste navegador.");
    }
  }

  // No saved calibration (first run, or localStorage was cleared) — start
  // the 4-corner flow right away instead of making the user find and pinch
  // CALIBRAR first.
  if (!tableCalibrator.isCalibrated()) {
    tableCalibrator.start();
    calibrationPanel.showStep(tableCalibrator.nextCornerLabel(), tableCalibrator.collectedCount());
  }

  let lastFrameTime = performance.now();
  let fps = 0;
  let clickEffects = [];
  let swipeEffects = [];

  function loop() {
    const now = performance.now();
    const dt = now - lastFrameTime;
    lastFrameTime = now;
    if (dt > 0) {
      fps = fps * 0.9 + (1000 / dt) * 0.1;
    }

    let smoothedFrame = null;
    let trackingLatencyMs = 0;

    if (camera.isActive() && video.readyState >= 2) {
      const t0 = performance.now();
      const rawFrame = tracker.detect(video, now);
      trackingLatencyMs = performance.now() - t0;
      smoothedFrame = smoother.process(rawFrame);
    }

    const cursor = cursorController.update(smoothedFrame);
    const gesture = gestureEngine.update(smoothedFrame, now);

    if (gesture.events.includes("pinchstart") && cursor) {
      clickEffects.push({ x: cursor.x, y: cursor.y, startTime: now });
    }
    clickEffects = clickEffects.filter(
      (effect) => now - effect.startTime < CONFIG.gesture.clickEffectDurationMs
    );

    if (gesture.events.includes("swipeleft")) {
      swipeEffects.push({ direction: "left", startTime: now });
    }
    if (gesture.events.includes("swiperight")) {
      swipeEffects.push({ direction: "right", startTime: now });
    }
    swipeEffects = swipeEffects.filter(
      (effect) => now - effect.startTime < CONFIG.gesture.swipeEffectDurationMs
    );

    // Drive the button's visual state from what's actually happening with
    // the mic, rather than trusting InteractionManager's generic activate
    // toggle — this button doesn't behave like a normal on/off switch.
    micButton.activated = speech.isListening();

    let tableObjectStates = [];
    let objects;
    if (tableCalibrator.isCollecting()) {
      // Every pinch while collecting marks a table corner, not a normal
      // click — suppress the regular scene's events for this frame so
      // CARD/MIC/CALIBRAR don't also react to the same pinch.
      if (gesture.events.includes("pinchstart") && cursor) {
        const done = tableCalibrator.addPoint(cursor);
        if (done) {
          calibrationPanel.showDone();
        } else {
          calibrationPanel.showStep(tableCalibrator.nextCornerLabel(), tableCalibrator.collectedCount());
        }
      }
      objects = interactionManager.update(cursor, { ...gesture, events: [] });
    } else {
      objects = interactionManager.update(cursor, gesture);
      if (tableCalibrator.isCalibrated()) {
        const inverse = tableCalibrator.getInverse();
        const tableCursor = cursor ? applyHomography(inverse, cursor) : null;
        tableObjectStates = tableInteractionManager.update(tableCursor, gesture);
      }
    }

    const cursorActive = gesture.state === "PINCH_HOLD";
    renderer.drawFrame({
      video,
      smoothedFrame,
      cursor,
      cursorActive,
      clickEffects,
      swipeEffects,
      now,
      objects,
      gestureState: gesture.state,
      tableObjects: tableObjectStates,
      tableHomography: tableCalibrator.getHomography(),
      calibrationPoints: tableCalibrator.isCollecting() ? tableCalibrator.getCollectedPoints() : null,
    });

    const firstHand = smoothedFrame && smoothedFrame.hands[0] ? smoothedFrame.hands[0] : null;
    const activeObject = objects.find((o) => o.state !== "idle") || null;
    debugOverlay.update({
      fps,
      trackingLatencyMs,
      hand: firstHand,
      cursor,
      gestureState: gesture.state,
      pinchDistance: gesture.pinchDistance,
      activeObject,
    });

    requestAnimationFrame(loop);
  }

  requestAnimationFrame(loop);
}

main();
