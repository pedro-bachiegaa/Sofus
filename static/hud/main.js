import { CONFIG } from "./config.js";
import { CameraService } from "./services/CameraService.js";
import { MediaPipeHandTrackingService } from "./services/HandTrackingService.js";
import { LandmarkSmoother } from "./tracking/LandmarkSmoother.js";
import { CursorController } from "./interaction/CursorController.js";
import { InteractionManager } from "./interaction/InteractionManager.js";
import { GestureEngine } from "./gesture/GestureEngine.js";
import { Canvas2DRenderer } from "./render/Canvas2DRenderer.js";
import { DebugOverlay } from "./debug/DebugOverlay.js";
// SpeechService só é usado aqui pro lado de SAÍDA (falar a resposta em voz,
// via /api/tts) — sem reconhecimento de voz/microfone, então nunca pede
// permissão de mic nem chama startListening().
import { SpeechService } from "./speech/SpeechService.js";
import { sanitizeForSpeech, splitCompleteSentences } from "./speech/textUtils.js";
import { AgentClient } from "./agent/AgentClient.js";
import { matchOpenIntent } from "./agent/ActionIntents.js";
import { AgentPanel } from "./ui/AgentPanel.js";
import { applyHomography } from "./vision/Homography.js";
import { TableCalibrator } from "./vision/TableCalibrator.js";
import { CalibrationPanel } from "./ui/CalibrationPanel.js";
import { criarObjetosTeclado } from "./keyboard/VirtualKeyboard.js";

// FASE 9 — tela reduzida ao essencial pra testar o teclado: só a mesa
// calibrada virando um teclado visível (sem card/mic/grid de apps do FASE
// 5–8, que eram só cenário de teste) e o painel de texto à esquerda
// mostrando o que foi digitado/a conversa. Sem calibração salva (primeira
// vez, ou localStorage limpo), o fluxo de 4 cantos dispara sozinho — pra
// recalibrar depois (câmera mexeu de lugar), aperta "C" no teclado físico
// do PC, não tem mais botão CALIBRAR na tela.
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
  const tableCalibrator = new TableCalibrator();

  const keyboardObjects = criarObjetosTeclado();
  const keyboardInteractionManager = new InteractionManager(keyboardObjects);
  let textoDigitado = "";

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
  // (open the site) instead of going through the LLM — doesn't depend on a
  // small local model reliably recognizing the intent. Only
  // questions/explanations (nothing matches here) fall through to the full
  // spoken LLM answer below.
  function handleActionIntent(intent) {
    const message = `Abrindo ${intent.label}...`;
    agentPanel.showReply(message);
    speech.enqueue(message.slice(0, -3) + ".");
    // window.open here has no real user-activation gesture behind it
    // (pinch/voice never produce one) — Chrome will block it as a popup
    // the first time; the user has to allow pop-ups for this origin once,
    // after which it works normally.
    window.open(intent.url, "_blank");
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

  // Cada clique numa tecla chama isto uma vez. ENTER reaproveita
  // handleVoiceQuery inteiro — mesmo caminho de matchOpenIntent +
  // agentClient + fala da resposta que a voz usa, só que o "transcript"
  // veio de tecla em vez de reconhecimento de voz.
  function handleKeyPress(id) {
    if (id === "BACKSPACE") {
      textoDigitado = textoDigitado.slice(0, -1);
    } else if (id === "SPACE") {
      textoDigitado += " ";
    } else if (id === "ENTER") {
      const texto = textoDigitado.trim();
      textoDigitado = "";
      if (texto) handleVoiceQuery(texto);
      else agentPanel.hide();
      return;
    } else {
      textoDigitado += id.toLowerCase();
    }
    agentPanel.showTyping(textoDigitado);
  }

  // Tecla ativa por CLIQUE de verdade do mouse, não por pinça — a mesma
  // precisão de pixel que já tirou os cards antigos "do ar" (ver commit
  // anterior). A tecla é desenhada exatamente sobre a imagem da câmera
  // (mesma homografia), então a mesma conversão tela -> mesa que o cursor
  // da mão usa serve pro clique: não precisa desfazer o espelhamento do
  // vídeo porque o clique já nasce no mesmo espaço "tela" que a homografia
  // foi calibrada contra.
  function hitTestKey(point, key) {
    return (
      point.x >= key.x &&
      point.x <= key.x + key.width &&
      point.y >= key.y &&
      point.y <= key.y + key.height
    );
  }

  // O canvas usa `object-fit: contain` (style.css) — a caixa do elemento
  // preenche a tela inteira, mas a imagem desenhada dentro dela fica com
  // barras pretas nas bordas sempre que a proporção da janela não bater com
  // a da câmera (640x480). getBoundingClientRect() só dá o tamanho da CAIXA,
  // não da imagem — usar ele direto sem descontar as barras é o motivo do
  // clique errar tudo (ou não achar tecla nenhuma) fora de janelas 4:3.
  function screenToCameraSpace(event) {
    const rect = canvas.getBoundingClientRect();
    const contentAspect = canvas.width / canvas.height;
    const boxAspect = rect.width / rect.height;

    let renderedWidth = rect.width;
    let renderedHeight = rect.height;
    let offsetX = 0;
    let offsetY = 0;

    if (boxAspect > contentAspect) {
      renderedWidth = rect.height * contentAspect;
      offsetX = (rect.width - renderedWidth) / 2;
    } else {
      renderedHeight = rect.width / contentAspect;
      offsetY = (rect.height - renderedHeight) / 2;
    }

    return {
      x: (event.clientX - rect.left - offsetX) / renderedWidth,
      y: (event.clientY - rect.top - offsetY) / renderedHeight,
    };
  }

  canvas.addEventListener("click", (event) => {
    if (tableCalibrator.isCollecting() || !tableCalibrator.isCalibrated()) return;

    const clickCameraSpace = screenToCameraSpace(event);
    // Clique caiu numa das barras pretas (fora da imagem) — não existe
    // posição de mesa válida pra converter.
    if (clickCameraSpace.x < 0 || clickCameraSpace.x > 1 || clickCameraSpace.y < 0 || clickCameraSpace.y > 1) return;

    const tableClick = applyHomography(tableCalibrator.getInverse(), clickCameraSpace);
    const key = keyboardObjects.find((k) => hitTestKey(tableClick, k));
    if (!key) return;

    clickEffects.push({ x: clickCameraSpace.x, y: clickCameraSpace.y, startTime: performance.now() });
    handleKeyPress(key.id);
  });

  // Sem botão CALIBRAR na tela — recalibrar (câmera mudou de posição) é
  // "C" no teclado físico do PC, não interfere com nenhuma tecla do
  // teclado virtual (que só reage a pinça, nunca a teclado físico).
  window.addEventListener("keydown", (event) => {
    if (event.key.toLowerCase() === "c" && !tableCalibrator.isCollecting()) {
      tableCalibrator.start();
      calibrationPanel.showStep(tableCalibrator.nextCornerLabel(), tableCalibrator.collectedCount());
    }
  });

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

  // No saved calibration (first run, or localStorage was cleared) — start
  // the 4-corner flow right away instead of making the user press C first.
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

    let keyboardStates = [];
    if (tableCalibrator.isCollecting()) {
      // Every pinch while collecting marks a table corner, not a key press.
      if (gesture.events.includes("pinchstart") && cursor) {
        const done = tableCalibrator.addPoint(cursor);
        if (done) {
          calibrationPanel.showDone();
        } else {
          calibrationPanel.showStep(tableCalibrator.nextCornerLabel(), tableCalibrator.collectedCount());
        }
      }
    } else if (tableCalibrator.isCalibrated()) {
      const inverse = tableCalibrator.getInverse();
      const tableCursor = cursor ? applyHomography(inverse, cursor) : null;
      // events:[] de propósito — as teclas não ativam mais por pinça (ver o
      // listener de clique acima), isso aqui só mantém o hover visual (a
      // tecla acende quando o cursor da mão passa por cima).
      keyboardStates = keyboardInteractionManager.update(tableCursor, { ...gesture, events: [] });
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
      objects: [],
      gestureState: gesture.state,
      tableObjects: keyboardStates,
      tableHomography: tableCalibrator.getHomography(),
      calibrationPoints: tableCalibrator.isCollecting() ? tableCalibrator.getCollectedPoints() : null,
    });

    const firstHand = smoothedFrame && smoothedFrame.hands[0] ? smoothedFrame.hands[0] : null;
    const activeObject = keyboardStates.find((o) => o.state !== "idle") || null;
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
