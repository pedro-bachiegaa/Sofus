import { ParticleSphere } from "/static/particleSphere.js";
import { sanitizeForSpeech, splitCompleteSentences } from "/static/hud/speech/textUtils.js";
import { matchOpenIntent } from "/static/hud/agent/ActionIntents.js";
import { matchGreeting, matchTimeQuery, matchRememberCommand } from "/static/instantIntents.js";

const STATUS_LABELS = {
  remember_fact: "GUARDANDO MEMÓRIA",
  learn_from_wikipedia: "ESTUDANDO",
  learn_topic_deeply: "ESTUDANDO A FUNDO",
  search_knowledge: "CONSULTANDO",
  list_files: "EXPLORANDO ARQUIVOS",
  read_file: "LENDO ARQUIVO",
  open_path: "ABRINDO",
  run_script: "EXECUTANDO SCRIPT",
};

// Short, standalone utterances that mean "stop talking" rather than a new
// question — checked on length too, so "para" as a preposition inside a
// real sentence ("isso é para o trabalho") never misfires.
const STOP_WORDS = new Set(["para", "pare", "parar", "cancela", "cancelar", "chega"]);

function isStopCommand(text) {
  const words = text
    .toLowerCase()
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (words.length === 0 || words.length > 4) return false;
  return words.some((w) => STOP_WORDS.has(w.replace(/[.,!?]/g, "")));
}

// The mic is always on (see startListening), which means it also picks up
// ambient room noise/conversation not directed at Sofos at all — without a
// gate, every stray "Alexa", background TV line, etc. gets sent straight
// to the LLM. The wake word ("Sofos, ...") is required to start a new
// exchange from cold; once actively talking (within WAKE_GRACE_MS of the
// last real interaction), follow-ups/interruptions don't need it repeated
// — requiring "Sofos" on every single barge-in would defeat the whole
// point of "keep listening while it talks so I can steer the answer".
// Typed input (the text form) is always deliberate and never gated.
// \w[oó]\w — speech recognition sometimes transcribes "Sofos" as "Sófos"
// (confirmed happening: real commands were getting silently dropped by
// this gate because of that one accent).
const WAKE_WORD_PATTERN = /\bs[oó]fos\b/i;
const WAKE_GRACE_MS = 8000;
let lastInteractionAt = 0;

function markInteraction() {
  lastInteractionAt = performance.now();
}

// Returns the command text to act on (wake word stripped, if present), or
// null if this should be silently ignored as not directed at Sofos.
function resolveVoiceCommand(rawTranscript) {
  const hasWakeWord = WAKE_WORD_PATTERN.test(rawTranscript);
  const inGracePeriod = performance.now() - lastInteractionAt < WAKE_GRACE_MS;
  if (!hasWakeWord && !inGracePeriod) return null;
  return hasWakeWord ? rawTranscript.replace(WAKE_WORD_PATTERN, "").trim() : rawTranscript;
}

const sphereCanvas = document.getElementById("sphere-canvas");
const waveformCanvas = document.getElementById("waveform-canvas");
const clockEl = document.getElementById("clock");
const statusLabelEl = document.getElementById("status-label");
const statModelEl = document.getElementById("stat-model");
const statOnlineEl = document.getElementById("stat-online");
const statActionEl = document.getElementById("stat-action");
const statReadingEl = document.getElementById("stat-reading");
const transcriptBoxEl = document.getElementById("transcript-box");
const userTranscriptBoxEl = document.getElementById("user-transcript-box");
const statMessagesEl = document.getElementById("stat-messages");
const statMemoriesEl = document.getElementById("stat-memories");
const statKnowledgeEl = document.getElementById("stat-knowledge");
const bigMessagesEl = document.getElementById("big-messages");
const bigMemoriesEl = document.getElementById("big-memories");
const bigKnowledgeEl = document.getElementById("big-knowledge");
const formEl = document.getElementById("chat-form");
const inputEl = document.getElementById("chat-input");

const sphere = new ParticleSphere(sphereCanvas);
const waveformCtx = waveformCanvas.getContext("2d");

function resizeCanvases() {
  sphere.resize();
  const rect = waveformCanvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  waveformCanvas.width = rect.width * dpr;
  waveformCanvas.height = rect.height * dpr;
  waveformCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
}
window.addEventListener("resize", resizeCanvases);

function updateClock() {
  clockEl.textContent = new Date().toLocaleTimeString("pt-BR");
}
setInterval(updateClock, 1000);
updateClock();

async function refreshStats() {
  try {
    const res = await fetch("/api/stats");
    const stats = await res.json();
    statModelEl.textContent = stats.model;
    statOnlineEl.textContent = stats.model_online ? "ONLINE" : "OFFLINE";
    statOnlineEl.style.color = stats.model_online ? "#7CFFB2" : "#ff6b6b";
    statMessagesEl.textContent = stats.messages;
    statMemoriesEl.textContent = stats.memories;
    statKnowledgeEl.textContent = stats.knowledge_chunks;
    bigMessagesEl.textContent = stats.messages;
    bigMemoriesEl.textContent = stats.memories;
    bigKnowledgeEl.textContent = stats.knowledge_chunks;
  } catch {
    statOnlineEl.textContent = "OFFLINE";
    statOnlineEl.style.color = "#ff6b6b";
  }
}
refreshStats();

// --- Audio graph -----------------------------------------------------
// One AudioContext, two analysers: `outputAnalyser` taps the synthesized
// speech (TTS) so the core can react "as if it's expressing itself" while
// talking; `micAnalyser` taps the raw microphone stream (never connected
// to the speakers — analysis only) so the core can react to the user's
// own voice "as if it's listening". `phase` drives which one the render
// loop reads from each frame.
let audioCtx = null;
let outputAnalyser = null;
let micAnalyser = null;
let phase = "idle"; // idle | listening | thinking | speaking

function ensureAudioGraph() {
  if (audioCtx) return;
  audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  outputAnalyser = audioCtx.createAnalyser();
  outputAnalyser.fftSize = 256;
  outputAnalyser.connect(audioCtx.destination);
}

async function setupMicrophone() {
  try {
    // echoCancellation matters a lot here: the mic stays live even while
    // Sofos is talking (that's what makes barge-in possible at all), and
    // without it the mic would readily pick up Sofos's own voice off the
    // speakers and mistake it for the user interrupting. It helps a lot,
    // but it's not perfect — headphones make barge-in much more reliable.
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    ensureAudioGraph();
    micAnalyser = audioCtx.createAnalyser();
    micAnalyser.fftSize = 256;
    audioCtx.createMediaStreamSource(stream).connect(micAnalyser);
    return true;
  } catch (err) {
    console.warn("Microfone indisponível:", err.message);
    return false;
  }
}

function computeRms(analyserNode) {
  if (!analyserNode) return 0;
  const data = new Uint8Array(analyserNode.fftSize);
  analyserNode.getByteTimeDomainData(data);
  let sumSquares = 0;
  for (let i = 0; i < data.length; i++) {
    const v = (data[i] - 128) / 128;
    sumSquares += v * v;
  }
  return Math.sqrt(sumSquares / data.length);
}

function setPhase(newPhase, label) {
  phase = newPhase;
  statusLabelEl.textContent = label;
}

// Live transcript of whatever Sofos is saying/about to say — covers both
// the streamed LLM path (updated as text arrives) and instant replies
// (set once, in full, since there's no streaming to show).
function setTranscript(text) {
  transcriptBoxEl.textContent = text;
  transcriptBoxEl.scrollTop = transcriptBoxEl.scrollHeight;
}

// --- Speech input (STT) ------------------------------------------------
// Always listening, including while Sofos is thinking or speaking — that's
// what makes barge-in possible (see onresult below). continuous+auto-restart
// keeps it running indefinitely; it's never paused based on phase.
let recognition = null;

function isSpeechSupported() {
  return Boolean(window.SpeechRecognition || window.webkitSpeechRecognition);
}

function startListening() {
  if (recognition) return;

  const Impl = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Impl) return;

  recognition = new Impl();
  recognition.lang = "pt-BR";
  recognition.continuous = true;
  // Interim results are what make barge-in instant: they fire the moment
  // speech is detected, well before the sentence is finished, so Sofos
  // stops talking as soon as the user starts, not after they finish.
  recognition.interimResults = true;
  recognition.maxAlternatives = 1;

  recognition.onresult = async (event) => {
    const result = event.results[event.resultIndex];
    const rawTranscript = result[0]?.transcript?.trim();

    // Shown regardless of the wake-word gate below, on purpose: this is
    // what proves the mic actually picked up your voice, even on turns
    // where the command itself gets silently ignored (no wake word, grace
    // period expired) — without it, a gated command looks identical to the
    // mic just not hearing anything at all.
    if (rawTranscript) userTranscriptBoxEl.textContent = rawTranscript;

    if (!result.isFinal) {
      // The mic is muted during "speaking" (see pumpSpeechQueue), so this
      // only fires for the "thinking" phase — a genuine change-of-mind
      // while Sofos is silently working, not audio feedback.
      if (rawTranscript && phase === "thinking") {
        cancelCurrentTurn();
        setPhase("listening", "OUVINDO");
      }
      return;
    }

    if (!rawTranscript) return;

    const transcript = resolveVoiceCommand(rawTranscript);
    if (transcript === null) return; // ambient noise/room talk — not directed at Sofos

    if (isStopCommand(transcript)) {
      cancelCurrentTurn();
      setPhase("listening", "OUVINDO");
      return;
    }

    cancelCurrentTurn();
    markInteraction();
    ensureAudioGraph();
    if (audioCtx.state === "suspended") audioCtx.resume();
    if (await tryInstantReply(transcript)) return;
    sendMessage(transcript);
  };
  recognition.onerror = () => {};
  recognition.onend = () => {
    recognition = null;
    // Don't auto-restart mid-speech — pumpSpeechQueue explicitly restarts
    // listening once Sofos actually finishes talking. Restarting here too
    // would re-enable the mic between queued sentences of the same reply.
    if (!pumping) setTimeout(startListening, 250);
  };

  recognition.start();
  if (phase === "idle") setPhase("listening", "OUVINDO");
}

// --- Speech output (TTS) ------------------------------------------------
// Fetches /api/tts per sentence (queued, next one prefetches while the
// current plays). Reuses the same sentence-splitting/sanitizing helpers
// the HUD's voice pipeline already uses (static/hud/speech/textUtils.js).
const speechQueue = [];
// How long to keep the mic off after audio playback actually ends, before
// restarting listening and granting the wake-word-free grace window.
const POST_SPEECH_MUTE_MS = 600;
let pumping = false;
let currentAudioEl = null;
let currentResolvePlayback = null;
let currentChatController = null;

// Interrupt everything in-flight for the current turn: the LLM request
// (aborted server-side too, not just ignored client-side) and whatever
// Sofos is saying or about to say. Safe to call even if nothing is running.
function cancelCurrentTurn() {
  currentChatController?.abort();
  currentChatController = null;
  speechQueue.length = 0;
  if (currentAudioEl) {
    currentAudioEl.pause();
    currentAudioEl.currentTime = 0;
  }
  currentResolvePlayback?.();
  currentResolvePlayback = null;
}

function enqueueSpeech(text) {
  if (!text) return;
  ensureAudioGraph();
  const promise = fetch("/api/tts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, rate: 1.1 }),
  }).then((res) => (res.ok ? res.blob() : null));
  speechQueue.push(promise);
  pumpSpeechQueue();
}

async function pumpSpeechQueue() {
  if (pumping) return;
  pumping = true;
  // Mute the mic for the whole reply, not just this sentence — without
  // this, the speakers playing Sofos's own voice can get picked back up
  // by the mic and misread as the user repeating themselves, which
  // re-triggers the same command and loops (confirmed happening: saying
  // "bom dia" got stuck repeating the greeting until told to stop).
  // recognition.onend respects `pumping` and won't auto-restart mid-reply.
  recognition?.stop();
  setPhase("speaking", "FALANDO");

  while (speechQueue.length > 0) {
    const blob = await speechQueue.shift();
    if (!blob) continue;

    // Chrome suspends a freshly created AudioContext until a user gesture
    // resumes it; without this, routing an <audio> element through
    // createMediaElementSource can leave it silently stuck. ensureAudioGraph
    // is also called synchronously on form submit / recognition result
    // (closest point to the actual gesture) — this is a fallback.
    if (audioCtx.state === "suspended") {
      await audioCtx.resume();
    }

    const url = URL.createObjectURL(blob);
    const audioEl = new Audio(url);
    currentAudioEl = audioEl;
    const source = audioCtx.createMediaElementSource(audioEl);
    source.connect(outputAnalyser);

    await new Promise((resolve) => {
      let settled = false;
      const done = () => {
        if (settled) return;
        settled = true;
        currentResolvePlayback = null;
        resolve();
      };
      currentResolvePlayback = done;
      audioEl.onended = done;
      audioEl.onerror = done;
      audioEl.play().catch(done);
      // Safety net: a browser autoplay policy or media error should never
      // be able to hang the whole speech queue forever.
      setTimeout(done, 10000);
    });
    URL.revokeObjectURL(url);
    currentAudioEl = null;
  }

  pumping = false;
  if (phase === "speaking") setPhase("listening", "OUVINDO");
  // Leave the mic off a beat longer after audio actually stops — physical
  // echo/reverb from the speakers can still be picked up for a moment even
  // after the <audio> element's "ended" event fires, especially without
  // headphones. Restarting the mic immediately AND granting a wake-word-free
  // grace window (below) right at that instant reopened the old self-hearing
  // loop bug (see the note above): Sofos's own trailing voice gets heard as
  // a "command", which triggers a new reply, which triggers another, etc.
  await new Promise((resolve) => setTimeout(resolve, POST_SPEECH_MUTE_MS));
  // Refresh the grace window here, not just when the command was first
  // heard: replies routinely take 10-30s to think+speak (CPU model), so the
  // original 8s window from the initial "Sofos, ..." is long gone by the
  // time she's done talking and the mic comes back on. Without this, every
  // follow-up command needs "Sofos" repeated, which reads as "it doesn't
  // hear me" even though the mic is working fine.
  markInteraction();
  startListening();
}

// --- Instant replies (no LLM) --------------------------------------------
// The whole point of Ollama "thinking" is understanding open-ended
// language — a fixed greeting, "que horas são", or "abrir/pesquisar X"
// don't need that at all. Matching them here means zero model latency for
// the handful of exchanges common enough for that wait to be pure waste.
// Anything that doesn't match one of these still gets the full LLM
// treatment via the normal sendMessage() path.
async function tryInstantReply(text) {
  const greeting = matchGreeting(text);
  if (greeting) {
    statActionEl.textContent = "OCIOSO";
    statReadingEl.textContent = "—";
    setTranscript(greeting);
    enqueueSpeech(greeting);
    return true;
  }

  const timeReply = matchTimeQuery(text);
  if (timeReply) {
    statActionEl.textContent = "OCIOSO";
    statReadingEl.textContent = "—";
    setTranscript(timeReply);
    enqueueSpeech(timeReply);
    return true;
  }

  const remember = matchRememberCommand(text);
  if (remember) {
    statActionEl.textContent = "GUARDANDO MEMÓRIA";
    statReadingEl.textContent = remember.fact;
    try {
      const res = await fetch("/api/remember", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content: remember.fact, user_message: text }),
      });
      const { reply } = await res.json();
      setTranscript(reply);
      enqueueSpeech(reply);
    } catch {
      const failure = "Não consegui guardar isso na memória agora.";
      setTranscript(failure);
      enqueueSpeech(failure);
    }
    refreshStats();
    return true;
  }

  const openIntent = matchOpenIntent(text);
  if (openIntent) {
    const label = `Abrindo ${openIntent.label}`;
    statActionEl.textContent = "ABRINDO";
    statReadingEl.textContent = openIntent.label;
    setTranscript(`${label}.`);
    enqueueSpeech(`${label}.`);
    // Same caveat as the HUD's version: no real user-activation gesture is
    // behind this (voice/typed commands never produce one), so Chrome may
    // block the first attempt as a popup until pop-ups are allowed for
    // this origin once.
    window.open(openIntent.url, "_blank");
    return true;
  }

  return false;
}

function drawWaveform() {
  const width = waveformCanvas.getBoundingClientRect().width;
  const height = waveformCanvas.getBoundingClientRect().height;
  waveformCtx.clearRect(0, 0, width, height);
  waveformCtx.strokeStyle = "rgba(0, 220, 255, 0.85)";
  waveformCtx.lineWidth = 1.5;
  waveformCtx.beginPath();

  const activeAnalyser = phase === "speaking" ? outputAnalyser : phase === "listening" ? micAnalyser : null;

  if (activeAnalyser) {
    const data = new Uint8Array(activeAnalyser.fftSize);
    activeAnalyser.getByteTimeDomainData(data);
    const step = width / data.length;
    for (let i = 0; i < data.length; i++) {
      const v = data[i] / 128 - 1;
      const y = height / 2 + v * (height / 2) * 0.9;
      const x = i * step;
      if (i === 0) waveformCtx.moveTo(x, y);
      else waveformCtx.lineTo(x, y);
    }
  } else {
    // Gentle idle baseline so the panel doesn't look dead between turns.
    const t = performance.now() / 600;
    for (let x = 0; x <= width; x += 4) {
      const y = height / 2 + Math.sin(x / 18 + t) * 2.5;
      if (x === 0) waveformCtx.moveTo(x, y);
      else waveformCtx.lineTo(x, y);
    }
  }
  waveformCtx.stroke();
}

async function sendMessage(text) {
  markInteraction();
  setPhase("thinking", "PENSANDO");
  statActionEl.textContent = "OCIOSO";
  statReadingEl.textContent = "—";
  setTranscript("");
  let spoken = "";
  let accumulated = "";
  let sawText = false;

  const controller = new AbortController();
  currentChatController = controller;

  const speakNewText = () => {
    const { sentences, rest } = splitCompleteSentences(accumulated.slice(spoken.length));
    for (const sentence of sentences) {
      const clean = sanitizeForSpeech(sentence);
      if (clean) enqueueSpeech(clean);
    }
    spoken = accumulated.slice(0, accumulated.length - rest.length);
  };

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text }),
      signal: controller.signal,
    });

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const events = buffer.split("\n\n");
      buffer = events.pop();

      for (const event of events) {
        if (event.startsWith("event: done")) continue;

        if (event.startsWith("event: status")) {
          const line = event.split("\n").find((l) => l.startsWith("data: "));
          if (!line) continue;
          const raw = line.slice("data: ".length);
          let toolName = raw;
          let detail = "";
          try {
            const parsed = JSON.parse(raw);
            toolName = parsed.tool;
            detail = parsed.detail || "";
          } catch {
            // Fallback for any status event that isn't the {tool, detail}
            // JSON shape (shouldn't happen from the current backend, but
            // don't break the UI over it).
          }
          statActionEl.textContent = STATUS_LABELS[toolName] || toolName.toUpperCase();
          statReadingEl.textContent = detail || "—";
          continue;
        }

        const line = event.split("\n").find((l) => l.startsWith("data: "));
        if (!line) continue;
        const chunk = line.slice("data: ".length).replaceAll("\\n", "\n");
        sawText = true;
        accumulated += chunk;
        setTranscript(accumulated);
        speakNewText();
      }
    }

    const trailing = sanitizeForSpeech(accumulated.slice(spoken.length));
    if (trailing) enqueueSpeech(trailing);
  } catch (err) {
    if (err.name !== "AbortError") throw err;
  } finally {
    if (currentChatController === controller) currentChatController = null;
  }

  if (!sawText && phase === "thinking") setPhase("listening", "OUVINDO");
  refreshStats();
}

formEl.addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = inputEl.value.trim();
  if (!text) return;
  inputEl.value = "";
  cancelCurrentTurn();
  if (isStopCommand(text)) {
    setPhase("listening", "OUVINDO");
    return;
  }
  markInteraction();
  // Create/resume the AudioContext synchronously inside the submit handler
  // itself — the closest point to the actual user gesture. By the time
  // enqueueSpeech() would normally call this (after awaiting the /api/chat
  // stream), several async hops have passed and Chrome's autoplay policy
  // may no longer treat playback as gesture-initiated.
  ensureAudioGraph();
  if (audioCtx.state === "suspended") audioCtx.resume();
  if (await tryInstantReply(text)) return;
  sendMessage(text);
});

function loop(now) {
  const dt = Math.min(0.05, (loop._last ? now - loop._last : 16) / 1000);
  loop._last = now;

  let targetIntensity = 0.3;
  if (phase === "speaking") {
    targetIntensity = 0.35 + Math.min(1, computeRms(outputAnalyser) * 3.2);
  } else if (phase === "listening") {
    targetIntensity = 0.3 + Math.min(1, computeRms(micAnalyser) * 4.5);
  } else if (phase === "thinking") {
    targetIntensity = 0.6;
  }
  sphere.setIntensity(targetIntensity);
  sphere.step(dt);
  sphere.draw();
  drawWaveform();
  requestAnimationFrame(loop);
}

async function init() {
  resizeCanvases();
  requestAnimationFrame(loop);

  if (isSpeechSupported()) {
    const micReady = await setupMicrophone();
    if (micReady) {
      startListening();
      return;
    }
  }
  setPhase("idle", "SÓ TEXTO");
}

init();
