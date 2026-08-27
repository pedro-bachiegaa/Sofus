// ══════════════ núcleo: esfera de energia densa (canvas) ══════════════
// Motor de render mora em static/shared/holo-core.js (compartilhado com
// a página mobile) — ver index.html, carrega antes deste script.
const core = createSofosCore(document.getElementById('core-canvas'), 246);

// ══════════════ estado + ponte com o Python (widget.py) ══════════════
const stage = document.getElementById('core-stage');
const coreState = document.getElementById('core-state');
const tbState = document.getElementById('tb-state-text');
const messages = document.getElementById('messages');
const form = document.getElementById('command-form');
const input = document.getElementById('command-input');
const micBtn = document.getElementById('mic-btn');
const historyPanel = document.getElementById('history-panel');
const historyBody = document.getElementById('history-body');
const commandBar = document.getElementById('command-form');

const STATE_LABEL = {
  idle: 'Online', ouvindo: 'Ouvindo', processando: 'Processando',
  falando: 'Falando', executando: 'Executando',
};

let currentBaseState = 'idle';

// setState: nome do estado ("idle"/"ouvindo"/"processando"/"falando"/
// "executando") + detalhe opcional (texto curto, ex: "Abrindo Steam...")
// que aparece no lugar do rótulo padrão do estado.
function setState(name, detalhe) {
  currentBaseState = name;
  stage.dataset.state = name;
  coreState.textContent = detalhe || STATE_LABEL[name] || name;
  tbState.textContent = STATE_LABEL[name] || name;
  core.setStateMult(name === 'idle' ? 1 : name === 'processando' || name === 'executando' ? 2.2 : name === 'ouvindo' ? 1.6 : 1);
  core.setHotShift(name === 'executando' ? 1 : 0);
}

function setDetail(texto) {
  // Atualiza só o texto embaixo do núcleo, sem trocar a animação de
  // estado — usado pra granularidade tipo "Executando list_files..."
  coreState.textContent = texto;
}

let ampT = 0, ampRaf = null;
function ampLoop() {
  ampT += 0.06;
  const v = Math.abs(Math.sin(ampT) * 0.6 + Math.sin(ampT * 2.3) * 0.4);
  document.documentElement.style.setProperty('--amp', v.toFixed(3));
  ampRaf = requestAnimationFrame(ampLoop);
}
function startAmp() { if (!ampRaf) ampLoop(); }
function stopAmp() {
  if (ampRaf) { cancelAnimationFrame(ampRaf); ampRaf = null; }
  document.documentElement.style.setProperty('--amp', '0');
}

// Fica com as últimas MAX_MENSAGENS_VISIVEIS visíveis, sem sumir sozinhas
// — o histórico completo mora no painel de Histórico (qa-historico).
const MAX_MENSAGENS_VISIVEIS = 4;

function addMessage(who, text) {
  const b = document.createElement('div');
  b.className = `bubble ${who}`;
  b.innerHTML = `<div class="who">${who === 'you' ? 'Você' : 'Sofos'}</div><p></p>`;
  b.querySelector('p').textContent = text;
  messages.appendChild(b);
  while (messages.children.length > MAX_MENSAGENS_VISIVEIS) {
    messages.removeChild(messages.firstElementChild);
  }
  messages.scrollTop = messages.scrollHeight;
}

function addHistory(estilo, texto) {
  const linha = document.createElement('div');
  linha.className = `history-entry ${estilo || 'normal'}`;
  linha.textContent = texto;
  historyBody.appendChild(linha);
  historyBody.scrollTop = historyBody.scrollHeight;
}

function clearAll() {
  messages.innerHTML = '';
  historyBody.innerHTML = '';
}

function setBusy(busy) {
  commandBar.classList.toggle('busy', busy);
  micBtn.classList.toggle('listening', busy && currentBaseState === 'ouvindo');
}

// ── funções expostas pro Python chamar via window.evaluate_js(...) ──
window.sofosSetState = setState;
window.sofosSetDetail = setDetail;
window.sofosAddMessage = addMessage;
window.sofosAddHistory = addHistory;
window.sofosClear = clearAll;
window.sofosSetBusy = setBusy;
window.sofosStartAmp = startAmp;
window.sofosStopAmp = stopAmp;

// ── entrada de texto -> Python ──
// Não ecoa a bolha "você" aqui — o Python já manda de volta via
// sofosAddMessage (ver widget.py _processar_texto/_mostrar), ecoar dos
// dois lados duplicava a mensagem na tela.
form.addEventListener('submit', (e) => {
  e.preventDefault();
  const text = input.value.trim();
  if (!text) return;
  input.value = '';
  window.pywebview.api.enviar_texto(text);
});

// ── microfone -> Python (Python controla o estado ouvindo/processando/
//    falando via sofosSetState — aqui só dispara a chamada) ──
micBtn.addEventListener('click', () => {
  window.pywebview.api.iniciar_voz();
});

document.getElementById('qa-tela').addEventListener('click', () => {
  window.pywebview.api.ver_tela();
});

document.getElementById('qa-limpar').addEventListener('click', () => {
  window.pywebview.api.limpar();
});

document.getElementById('qa-historico').addEventListener('click', () => {
  historyPanel.hidden = !historyPanel.hidden;
});

document.getElementById('history-close').addEventListener('click', () => {
  historyPanel.hidden = true;
});

document.getElementById('tb-close').addEventListener('click', () => {
  window.pywebview.api.fechar();
});

setState('idle');

// avisa o Python que a página terminou de carregar e já pode chamar as
// funções sofosSetState/sofosAddMessage/etc — evita uma corrida onde o
// Python tenta falar com a página antes do main.js rodar
if (window.pywebview && window.pywebview.api && window.pywebview.api.pronto) {
  window.pywebview.api.pronto();
} else {
  window.addEventListener('pywebviewready', () => {
    if (window.pywebview.api.pronto) window.pywebview.api.pronto();
  });
}
