// STT (speech-to-text) uses the browser's native SpeechRecognition — free,
// but sends audio to Google's servers to transcribe, unlike the rest of
// Sofos (Ollama, local). TTS (text-to-speech) calls the backend's
// /api/tts endpoint (Microsoft Edge's free neural voices via edge-tts) —
// far more natural than the browser's built-in speechSynthesis voices,
// and the backend is the only place that needs to know how.
//
// Barge-in caveat: the mic stays on while Sofos is speaking (that's what
// makes interrupting her possible at all), and there's no way from here to
// tell the browser "ignore audio coming from this device's own speakers"
// (real acoustic echo cancellation isn't exposed by the Web Speech API).
// Without headphones, Sofos's own voice bleeding into the mic can trigger
// a false interrupt. Headphones (or a quieter speaker) make this reliable.
export class SpeechService extends EventTarget {
  constructor({ lang = "pt-BR", rate = 1.15 } = {}) {
    super();
    this.lang = lang;
    this.rate = rate;
    this._recognition = null;
    this._listening = false;
    this._autoMode = false;
    this._lastError = null;
    this._speakingCount = 0;
    this._queue = [];
    this._pumping = false;
    this._currentAudio = null;
    this._currentEntry = null;
  }

  isSupported() {
    return Boolean(window.SpeechRecognition || window.webkitSpeechRecognition);
  }

  isListening() {
    return this._listening;
  }

  isSpeaking() {
    return this._speakingCount > 0;
  }

  // continuous:true keeps listening across multiple utterances and
  // auto-restarts itself if the browser ends the session on its own
  // (silence timeout, transient errors) — this is what makes "always
  // listening" mode actually stay listening without the user pressing
  // anything.
  startListening({ continuous = false } = {}) {
    if (this._listening) return;

    const SpeechRecognitionImpl = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRecognitionImpl) {
      this.dispatchEvent(
        new CustomEvent("error", { detail: { message: "Reconhecimento de voz não é suportado neste navegador." } })
      );
      return;
    }

    this._autoMode = continuous;

    const recognition = new SpeechRecognitionImpl();
    recognition.lang = this.lang;
    // Interim results are what make barge-in possible: they fire the
    // moment speech is detected, well before the sentence is finished, so
    // the interrupt happens immediately instead of after the user stops
    // talking.
    recognition.interimResults = true;
    recognition.continuous = continuous;
    recognition.maxAlternatives = 1;

    recognition.onresult = (event) => {
      // With continuous mode, results accumulate across utterances — always
      // read the one this event is actually reporting, not index 0.
      const result = event.results[event.resultIndex];
      if (!result) return;

      if (this.isSpeaking()) {
        this.stopSpeaking();
      }

      if (!result.isFinal) return;
      const transcript = result[0]?.transcript?.trim();
      if (transcript) {
        this.dispatchEvent(new CustomEvent("result", { detail: { transcript } }));
      }
    };
    recognition.onerror = (event) => {
      this._lastError = event.error;
      this.dispatchEvent(new CustomEvent("error", { detail: { message: event.error } }));
    };
    recognition.onend = () => {
      this._listening = false;
      this._recognition = null;
      this.dispatchEvent(new CustomEvent("end"));

      // "not-allowed" (permissão de microfone negada) e "service-not-allowed"
      // nunca vão se resolver sozinhos — reiniciar em loop só spamma o
      // painel de erro a cada 250ms por cima de qualquer outra coisa que
      // devesse aparecer ali (tipo o texto sendo digitado no teclado). Erros
      // transitórios (ex: "no-speech") continuam reiniciando normalmente.
      const permanent = this._lastError === "not-allowed" || this._lastError === "service-not-allowed";
      this._lastError = null;

      if (this._autoMode && !permanent) {
        setTimeout(() => {
          if (this._autoMode && !this._listening) this.startListening({ continuous: true });
        }, 250);
      } else if (permanent) {
        this._autoMode = false;
      }
    };

    this._recognition = recognition;
    this._listening = true;
    recognition.start();
    this.dispatchEvent(new CustomEvent("start"));
  }

  stopListening() {
    this._autoMode = false;
    this._recognition?.stop();
  }

  // Immediate interrupt: aborts every /api/tts fetch still in flight,
  // drops anything already fetched but not yet played, and stops whatever
  // is currently playing. Also has to manually resolve the current
  // playback's pending promise — pausing an <audio> element never fires
  // 'ended', so without this the queue runner (_pump) would stay stuck
  // waiting on that sentence forever.
  stopSpeaking() {
    for (const entry of this._queue) {
      entry.cancelled = true;
      entry.controller.abort();
    }
    this._queue = [];

    if (this._currentAudio) {
      this._currentAudio.pause();
      this._currentAudio.currentTime = 0;
    }
    if (this._currentEntry) {
      this._currentEntry.cancelled = true;
      this._currentEntry.resolvePlayback?.();
    }
    this._speakingCount = 0;
  }

  // Queues one chunk of text after anything already speaking/queued, so
  // the caller can feed sentences as they stream in instead of waiting for
  // the whole reply. The /api/tts fetch for this sentence starts
  // immediately (not when its turn comes up in _pump), so by the time the
  // previous sentence finishes playing, this one is usually already
  // downloaded — hides the network round-trip instead of pausing on it.
  enqueue(text) {
    if (!text) return;

    const controller = new AbortController();
    const entry = { controller, cancelled: false, resolvePlayback: null };
    entry.blobPromise = fetch("/api/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, rate: this.rate }),
      signal: controller.signal,
    })
      .then((res) => (res.ok ? res.blob() : null))
      .catch(() => null);

    this._speakingCount += 1;
    this._queue.push(entry);
    this._pump();
  }

  async _pump() {
    if (this._pumping) return;
    this._pumping = true;

    while (this._queue.length > 0) {
      const entry = this._queue.shift();
      if (entry.cancelled) {
        this._speakingCount = Math.max(0, this._speakingCount - 1);
        continue;
      }

      const blob = await entry.blobPromise;
      if (entry.cancelled || !blob) {
        this._speakingCount = Math.max(0, this._speakingCount - 1);
        continue;
      }

      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      this._currentAudio = audio;
      this._currentEntry = entry;

      await new Promise((resolve) => {
        entry.resolvePlayback = resolve;
        audio.onended = resolve;
        audio.onerror = resolve;
        audio.play().catch(resolve);
      });

      URL.revokeObjectURL(url);
      this._currentAudio = null;
      this._currentEntry = null;
      this._speakingCount = Math.max(0, this._speakingCount - 1);
    }

    this._pumping = false;
  }
}
