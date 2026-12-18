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
  if (who !== 'you') {
    const copiar = document.createElement('button');
    copiar.type = 'button';
    copiar.className = 'copy-btn';
    copiar.textContent = 'copiar';
    copiar.title = 'Copiar resposta';
    copiar.addEventListener('click', () => copiarTexto(text, copiar));
    b.querySelector('.who').appendChild(copiar);
  }
  messages.appendChild(b);
  while (messages.children.length > MAX_MENSAGENS_VISIVEIS) {
    messages.removeChild(messages.firstElementChild);
  }
  messages.scrollTop = messages.scrollHeight;
}

// Selecionar com o mouse + Ctrl+C também funciona (text_select=True em
// widget.py); o botão é o atalho pra copiar a resposta inteira de uma vez.
async function copiarTexto(texto, botao) {
  try {
    await navigator.clipboard.writeText(texto);
  } catch {
    const area = document.createElement('textarea');
    area.value = texto;
    document.body.appendChild(area);
    area.select();
    document.execCommand('copy');
    area.remove();
  }
  botao.textContent = 'copiado';
  setTimeout(() => { botao.textContent = 'copiar'; }, 1500);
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

// Mic não é mais push-to-talk — o Sofos ouve sozinho o tempo todo (ver
// widget.py _loop_escuta_continua) e espera a palavra de ativação
// "Sofos"/"Sofus". O botão só liga/desliga essa escuta (mute).
function setMuted(mudo) {
  micBtn.classList.toggle('muted', mudo);
  micBtn.setAttribute('aria-pressed', mudo ? 'true' : 'false');
  micBtn.title = mudo ? 'Microfone mutado — clique pra reativar' : 'Sofos ouvindo — diga "Sofos" — clique pra mutar';
}

// Com a escuta contínua desligada o botão é push-to-talk (widget.py
// _ouvir_uma_vez): cada clique grava um pedido.
function setPushToTalk() {
  micBtn.title = 'Clique e fale o pedido';
}

// Volume do microfone ao vivo (0..1) — ver .icon-btn.mic no style.css.
function setNivelMic(nivel) {
  micBtn.style.setProperty('--nivel', nivel);
}

// ── funções expostas pro Python chamar via window.evaluate_js(...) ──
window.sofosSetState = setState;
window.sofosSetDetail = setDetail;
window.sofosAddMessage = addMessage;
window.sofosAddHistory = addHistory;
window.sofosClear = clearAll;
window.sofosSetBusy = setBusy;
window.sofosSetMuted = setMuted;
window.sofosSetPushToTalk = setPushToTalk;
// Transcrição ao vivo do push-to-talk: o texto aparece na própria caixa
// enquanto a pessoa fala (widget.py _ouvir_uma_vez); "" limpa no fim.
window.sofosSetParcial = (texto) => { input.value = texto; };
window.sofosSetNivelMic = setNivelMic;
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

// ── microfone -> Python (só liga/desliga a escuta contínua — o Python já
//    ouve sozinho o tempo todo, ver widget.py _loop_escuta_continua) ──
micBtn.addEventListener('click', () => {
  window.pywebview.api.alternar_mudo();
});

document.getElementById('qa-tela').addEventListener('click', () => {
  window.pywebview.api.ver_tela();
});

document.getElementById('qa-limpar').addEventListener('click', () => {
  window.pywebview.api.limpar();
});

document.getElementById('qa-historico').addEventListener('click', () => {
  historyPanel.hidden = !historyPanel.hidden;
  if (!historyPanel.hidden) {
    document.getElementById('config-panel').hidden = true;
    dominoPanel.hidden = true;
    stopDominoStream();
    cartasPanel.hidden = true;
    stopCartasPreview();
  }
});

document.getElementById('history-close').addEventListener('click', () => {
  historyPanel.hidden = true;
});

// ══════════════ contador de dominó ══════════════
// O widget roda no mesmo PC que o servidor (pywebview carrega o HTML de um
// arquivo local, não do FastAPI — ver widget.py), então usa a URL absoluta
// pro servidor local. Desde que o Web Push (push.py) exigiu HTTPS, o
// servidor só fala TLS — e o certificado (via `tailscale cert`) só é
// válido pro nome MagicDNS da máquina, não pra 127.0.0.1, então a chamada
// tem que sair por esse nome mesmo sendo local. auth.py já libera esse
// caso (o IP Tailscale da própria máquina entra na mesma lista de
// bypass que 127.0.0.1 — ver _tailscale_ip_proprio).
const SERVIDOR_LOCAL = 'https://desktop-skqgraa.tail370c7b.ts.net:8000';
const DOMINO_STREAM_URL = `${SERVIDOR_LOCAL}/api/webcam/domino-stream`;
const DOMINO_RESET_URL = `${SERVIDOR_LOCAL}/api/webcam/domino-reset`;

const dominoPanel = document.getElementById('domino-panel');
const dominoStream = document.getElementById('domino-stream');
const dominoStatus = document.getElementById('domino-status');

function startDominoStream() {
  dominoStatus.textContent = 'conectando...';
  dominoStream.hidden = true;
  dominoStream.src = `${DOMINO_STREAM_URL}?t=${Date.now()}`;
}

function stopDominoStream() {
  dominoStream.removeAttribute('src');
  dominoStream.hidden = true;
}

dominoStream.addEventListener('load', () => {
  dominoStatus.textContent = '';
  dominoStream.hidden = false;
});

dominoStream.addEventListener('error', () => {
  dominoStatus.textContent = 'Não consegui abrir a câmera pro contador de dominó agora.';
  dominoStream.hidden = true;
});

document.getElementById('qa-domino').addEventListener('click', () => {
  dominoPanel.hidden = !dominoPanel.hidden;
  if (dominoPanel.hidden) {
    stopDominoStream();
  } else {
    historyPanel.hidden = true;
    cartasPanel.hidden = true;
    stopCartasPreview();
    startDominoStream();
  }
});

document.getElementById('domino-close').addEventListener('click', () => {
  dominoPanel.hidden = true;
  stopDominoStream();
});

document.getElementById('domino-reset').addEventListener('click', () => {
  fetch(DOMINO_RESET_URL, { method: 'POST' }).catch(() => {
    dominoStatus.textContent = 'Não consegui zerar a contagem agora.';
  });
});

// ══════════════ leitor de cartas ══════════════
// Sem stream contínuo aqui (ao contrário do dominó) — "Ler carta" é uma
// leitura pontual (captura 1 frame, reconhece, fala o resultado), não uma
// contagem acumulada ao longo do tempo. Calibração é obrigatória antes de
// usar: sem molde de cada valor (tirado do SEU baralho), não tem com o
// que comparar — ver o aviso no topo de cartas.py.
const CARTAS_STATUS_URL = `${SERVIDOR_LOCAL}/api/cartas/status`;
const CARTAS_LER_URL = `${SERVIDOR_LOCAL}/api/cartas/ler`;
const CARTAS_CALIBRAR_PROXIMO_URL = `${SERVIDOR_LOCAL}/api/cartas/calibrar-proximo`;
const CARTAS_CALIBRAR_REINICIAR_URL = `${SERVIDOR_LOCAL}/api/cartas/calibrar-reiniciar`;
// Stream dedicado (não o mesmo da aba Câmera do celular) — com esqueleto
// da mão desenhado só pra visualização (inofensivo, você geralmente tá
// segurando a carta), mas o importante é que ele guarda o ÚLTIMO FRAME
// BRUTO no servidor a cada frame (ver webcam.py) — Ler/Capturar leem
// direto dali, então a câmera nunca precisa fechar/reabrir a cada clique.
const CARTAS_PREVIEW_URL = `${SERVIDOR_LOCAL}/api/webcam/cartas-preview-stream`;

const cartasPanel = document.getElementById('cartas-panel');
const cartasStream = document.getElementById('cartas-stream');
const cartasStatus = document.getElementById('cartas-status');
const cartasResultado = document.getElementById('cartas-resultado');
const cartasLerBtn = document.getElementById('cartas-ler');
const cartasCalibracao = document.getElementById('cartas-calibracao');
const cartasProxima = document.getElementById('cartas-proxima');
const cartasProgresso = document.getElementById('cartas-progresso');
const cartasCapturarBtn = document.getElementById('cartas-capturar');

function startCartasPreview() {
  cartasStream.hidden = true;
  cartasStream.src = `${CARTAS_PREVIEW_URL}?t=${Date.now()}`;
}

function stopCartasPreview() {
  cartasStream.removeAttribute('src');
  cartasStream.hidden = true;
}

cartasStream.addEventListener('load', () => {
  cartasStream.hidden = false;
});

// A câmera fica aberta o tempo todo enquanto o painel tá aberto — Ler e
// Capturar NÃO abrem uma captura nova no servidor (isso forçava fechar +
// reabrir + reaquecer a cada clique, uns 4-5s de espera toda vez). O
// servidor já guarda o último frame do preview sozinho (ver comentário em
// CARTAS_PREVIEW_URL), então aqui é só um POST simples.
//
// (Tentei antes tirar o snapshot no navegador — desenhar o <img> num
// <canvas> — mas descartei: precisava de crossorigin="anonymous" no <img>
// pra não "contaminar" o canvas, e testado ao vivo isso deixava o preview
// instável, mostrando frame corrompido/rasgado às vezes. Ler direto do
// servidor evita o problema inteiro.)
async function postarCartas(url) {
  const resposta = await fetch(url, { method: 'POST' });
  const dados = await resposta.json();
  if (!resposta.ok) {
    throw new Error(dados.detail || `erro ${resposta.status}`);
  }
  return dados;
}

function aplicarStatusCartas(status) {
  cartasProgresso.textContent = `${status.feitas}/${status.total}`;
  cartasProxima.textContent = status.proximo || '—';
  cartasCalibracao.hidden = status.completo;
  cartasLerBtn.hidden = !status.completo;
  cartasStatus.textContent = status.completo
    ? 'Aponte a câmera pra UMA carta e clique em Ler.'
    : 'Calibração pendente — mostra cada carta uma vez antes de usar o leitor.';
}

async function atualizarStatusCartas() {
  try {
    const resposta = await fetch(CARTAS_STATUS_URL);
    aplicarStatusCartas(await resposta.json());
  } catch {
    cartasStatus.textContent = 'Não consegui falar com o servidor.';
  }
}

document.getElementById('qa-cartas').addEventListener('click', () => {
  cartasPanel.hidden = !cartasPanel.hidden;
  if (cartasPanel.hidden) {
    stopCartasPreview();
    return;
  }
  historyPanel.hidden = true;
  dominoPanel.hidden = true;
  stopDominoStream();
  cartasResultado.textContent = '';
  atualizarStatusCartas();
  startCartasPreview();
});

document.getElementById('cartas-close').addEventListener('click', () => {
  cartasPanel.hidden = true;
  stopCartasPreview();
});

document.getElementById('cartas-recalibrar').addEventListener('click', async () => {
  cartasStatus.textContent = 'reiniciando calibração...';
  try {
    const resposta = await fetch(CARTAS_CALIBRAR_REINICIAR_URL, { method: 'POST' });
    aplicarStatusCartas(await resposta.json());
  } catch {
    cartasStatus.textContent = 'Não consegui reiniciar a calibração agora.';
  }
});

cartasCapturarBtn.addEventListener('click', async () => {
  cartasCapturarBtn.disabled = true;
  cartasStatus.textContent = 'capturando...';
  try {
    const dados = await postarCartas(CARTAS_CALIBRAR_PROXIMO_URL);
    // aplicarStatusCartas por último — ela também escreve em cartasStatus
    // com uma mensagem genérica, e a mensagem específica desta captura
    // (ex: "Salvei o A", ou o motivo de ter falhado) é mais útil aqui.
    aplicarStatusCartas(dados);
    cartasStatus.textContent = dados.mensagem;
  } catch (erro) {
    cartasStatus.textContent = `Não consegui capturar agora (${erro.message}).`;
  } finally {
    cartasCapturarBtn.disabled = false;
  }
});

cartasLerBtn.addEventListener('click', async () => {
  cartasLerBtn.disabled = true;
  cartasResultado.textContent = '';
  cartasStatus.textContent = 'lendo...';
  try {
    const dados = await postarCartas(CARTAS_LER_URL);
    cartasResultado.textContent = dados.valor || (dados.houve_carta ? '?' : '');
    // dados.motivo (quando existe) é o diagnóstico completo — ex: qual foi
    // o melhor palpite e a confiança — mais útil na tela do que só a fala
    // curta que o Sofos usa (dados.texto).
    cartasStatus.textContent = dados.motivo ? `${dados.texto} (${dados.motivo})` : dados.texto;
  } catch (erro) {
    cartasStatus.textContent = `Não consegui ler agora (${erro.message}).`;
  } finally {
    cartasLerBtn.disabled = false;
  }
});

document.getElementById('tb-close').addEventListener('click', () => {
  window.pywebview.api.fechar();
});

// ── minimizar (vira o mascote, ver mascote.py) e configurações ──
document.getElementById('tb-minimizar').addEventListener('click', () => {
  window.pywebview.api.minimizar();
});

const configPanel = document.getElementById('config-panel');
const cfgWidgetTopo = document.getElementById('cfg-widget-topo');
const cfgMascoteTopo = document.getElementById('cfg-mascote-topo');

async function abrirConfiguracoes() {
  const prefs = await window.pywebview.api.obter_preferencias();
  cfgWidgetTopo.checked = prefs.widget_sempre_no_topo;
  cfgMascoteTopo.checked = prefs.mascote_sempre_no_topo;
  historyPanel.hidden = true;
  configPanel.hidden = false;
}

document.getElementById('tb-config').addEventListener('click', () => {
  if (configPanel.hidden) abrirConfiguracoes();
  else configPanel.hidden = true;
});
document.getElementById('config-close').addEventListener('click', () => {
  configPanel.hidden = true;
});
cfgWidgetTopo.addEventListener('change', () => {
  window.pywebview.api.definir_widget_sempre_no_topo(cfgWidgetTopo.checked);
});
cfgMascoteTopo.addEventListener('change', () => {
  window.pywebview.api.definir_mascote_sempre_no_topo(cfgMascoteTopo.checked);
});

window.sofosAbrirConfiguracoes = abrirConfiguracoes;

document.getElementById('qa-servidor').addEventListener('click', () => {
  window.pywebview.api.reiniciar_servidor();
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
