const STATUS_LABELS = {
  remember_fact: "Guardando na memória...",
  learn_from_wikipedia: "Estudando na Wikipédia...",
  search_knowledge: "Consultando o que já aprendi...",
  list_files: "Explorando arquivos...",
  read_file: "Lendo arquivo...",
  open_path: "Abrindo...",
  run_script: "Executando script...",
};

// Plain DOM overlay (same approach as the debug overlay / status message)
// showing the voice conversation — not drawn on the canvas, since wrapping
// long streamed text on a 2D context is a lot of extra work canvas doesn't
// need to redo every frame.
export class AgentPanel {
  constructor(rootElement) {
    this.root = rootElement;
  }

  showListening() {
    this.root.style.display = "block";
    this.root.textContent = "Ouvindo...";
  }

  showTranscript(text) {
    this.root.style.display = "block";
    this.root.textContent = `Você: ${text}\nSofos: ...`;
    this._userLine = `Você: ${text}`;
  }

  // Teclado invisível na mesa (FASE 9) — mostra o texto sendo montado tecla
  // a tecla, antes do ENVIAR. Sem a linha "Sofos: ..." do showTranscript,
  // que implicaria uma resposta já a caminho.
  showTyping(text) {
    this.root.style.display = "block";
    this.root.textContent = `Digitando: ${text}▌`;
  }

  showStatus(toolName) {
    this.root.textContent = `${this._userLine}\nSofos: ${STATUS_LABELS[toolName] || "Trabalhando nisso..."}`;
  }

  showReply(fullText) {
    this.root.textContent = `${this._userLine}\nSofos: ${fullText}`;
  }

  showError(message) {
    this.root.style.display = "block";
    this.root.textContent = `Erro: ${message}`;
  }

  hide() {
    this.root.style.display = "none";
  }
}
