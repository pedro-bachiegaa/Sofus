// Núcleo holográfico compartilhado com o widget desktop (static/shared/
// holo-core.js) — cada instância roda seu próprio requestAnimationFrame.
// O da aba Chat (chatCore) reage aos mesmos 5 estados do widget
// (idle/ouvindo/processando/falando/executando, ver setState mais
// abaixo); mark/hero são só decorativos, sempre idle.
createSofosCore(document.getElementById("mark-canvas"), 34);
createSofosCore(document.getElementById("hero-canvas"), 150);
const chatCore = createSofosCore(document.getElementById("chat-core-canvas"), 220);

const TOKEN_KEY = "sofos_mobile_token";

const STATUS_LABELS = {
  remember_fact: "guardando memória...",
  learn_from_wikipedia: "estudando...",
  learn_topic_deeply: "estudando a fundo...",
  search_knowledge: "consultando...",
  list_files: "explorando arquivos...",
  read_file: "lendo arquivo...",
  open_path: "abrindo...",
  run_script: "executando script...",
  open_url: "abrindo site...",
  open_sala_futuro: "mexendo no Sala do Futuro...",
};

const loginScreen = document.getElementById("login-screen");
const dashboard = document.getElementById("dashboard");
const loginForm = document.getElementById("login-form");
const pinInput = document.getElementById("pin-input");
const loginError = document.getElementById("login-error");
const dashboardStatus = document.getElementById("dashboard-status");
const logoutButton = document.getElementById("logout-button");
const coreStage = document.getElementById("core-stage");
const coreStateEl = document.getElementById("core-state");
const messagesPanel = document.getElementById("messages");
const chatForm = document.getElementById("chat-form");
const chatInput = document.getElementById("chat-input");
const micButton = document.getElementById("mic-button");

const tabChatButton = document.getElementById("tab-chat");
const tabFilesButton = document.getElementById("tab-files");
const tabCameraButton = document.getElementById("tab-camera");
const tabLembretesButton = document.getElementById("tab-lembretes");
const tabTarefasButton = document.getElementById("tab-tarefas");
const chatView = document.getElementById("chat-view");
const filesView = document.getElementById("files-view");
const cameraView = document.getElementById("camera-view");
const lembretesView = document.getElementById("lembretes-view");
const tarefasView = document.getElementById("tarefas-view");
const filesBreadcrumb = document.getElementById("files-breadcrumb");
const filesList = document.getElementById("files-list");
const cameraStatus = document.getElementById("camera-status");
const cameraStream = document.getElementById("camera-stream");
const lembretesLista = document.getElementById("lembretes-lista");
const tarefasLista = document.getElementById("tarefas-lista");
const tarefasPessoaisLista = document.getElementById("tarefas-pessoais-lista");
const pushCard = document.getElementById("push-card");
const pushEnableButton = document.getElementById("push-enable-button");
const pushStatus = document.getElementById("push-status");

function authHeaders(extra = {}) {
  const token = localStorage.getItem(TOKEN_KEY);
  return { ...extra, Authorization: `Bearer ${token}` };
}

function showDashboard() {
  loginScreen.hidden = true;
  dashboard.hidden = false;
}

function showLogin(message) {
  loginScreen.hidden = false;
  dashboard.hidden = true;
  if (message) {
    loginError.textContent = message;
    loginError.hidden = false;
  }
}

// --- Esfera: mesmos 5 estados do widget desktop -------------------------
const STATE_LABEL = {
  idle: "Online", ouvindo: "Ouvindo", processando: "Processando",
  falando: "Falando", executando: "Executando",
};
let currentBaseState = "idle";

function setState(name, detalhe) {
  currentBaseState = name;
  coreStage.dataset.state = name;
  coreStateEl.textContent = detalhe || STATE_LABEL[name] || name;
  chatCore.setStateMult(
    name === "idle" ? 1 : name === "processando" || name === "executando" ? 2.2 : name === "ouvindo" ? 1.6 : 1
  );
  chatCore.setHotShift(name === "executando" ? 1 : 0);
}

let ampT = 0, ampRaf = null;
function ampLoop() {
  ampT += 0.06;
  const v = Math.abs(Math.sin(ampT) * 0.6 + Math.sin(ampT * 2.3) * 0.4);
  document.documentElement.style.setProperty("--amp", v.toFixed(3));
  ampRaf = requestAnimationFrame(ampLoop);
}
function startAmp() { if (!ampRaf) ampLoop(); }
function stopAmp() {
  if (ampRaf) { cancelAnimationFrame(ampRaf); ampRaf = null; }
  document.documentElement.style.setProperty("--amp", "0");
}

// --- Últimas mensagens (bolhas, igual o widget — sem histórico rolável
//     aqui, só as últimas MAX_MENSAGENS_VISIVEIS) ------------------------
const MAX_MENSAGENS_VISIVEIS = 4;

function addMessage(role, text) {
  const who = role === "user" ? "you" : "sofos";
  const bubble = document.createElement("div");
  bubble.className = `bubble ${who}`;
  bubble.innerHTML = `<div class="who">${who === "you" ? "Você" : "Sofos"}</div><p></p>`;
  bubble.querySelector("p").textContent = text;
  messagesPanel.appendChild(bubble);
  while (messagesPanel.children.length > MAX_MENSAGENS_VISIVEIS) {
    messagesPanel.removeChild(messagesPanel.firstElementChild);
  }
  messagesPanel.scrollTop = messagesPanel.scrollHeight;
  return bubble;
}

async function loadHistory() {
  messagesPanel.innerHTML = "";
  try {
    const response = await fetch("/api/history", { headers: authHeaders() });
    if (!response.ok) return;
    const messages = await response.json();
    for (const msg of messages.slice(-MAX_MENSAGENS_VISIVEIS)) {
      addMessage(msg.role === "user" ? "user" : "assistant", msg.content);
    }
  } catch {
    // histórico é um extra — não impede o chat de funcionar sem ele
  }
}

async function checkSession() {
  const token = localStorage.getItem(TOKEN_KEY);
  if (!token) {
    showLogin();
    return;
  }

  const response = await fetch("/api/whoami", { headers: authHeaders() });

  if (!response.ok) {
    localStorage.removeItem(TOKEN_KEY);
    showLogin();
    return;
  }

  dashboardStatus.textContent = "Conectado ao Sofos remotamente.";
  showDashboard();
  await loadHistory();
  await loadLembretes();
  await loadTarefas();
  await verificarEstadoNotificacoes();
  const alarmeId = alarmeDaUrl(location.href);
  if (alarmeId !== null) abrirAlarme(alarmeId);
}

// --- Notificações push (Web Push de verdade) -----------------------------
// Diferente do polling de Lembretes/Tarefas acima (que só funciona com o
// app aberto), isso é o que faz o alarme de movimento (alarme.py) — e
// qualquer outra coisa que precise avisar com o app fechado/tela bloqueada
// — chegar de verdade. Fica escondido (.push-card[hidden] no HTML) até
// verificarEstadoNotificacoes() decidir que precisa aparecer.
function urlBase64ToUint8Array(base64String) {
  const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
  const rawData = atob(base64);
  const outputArray = new Uint8Array(rawData.length);
  for (let i = 0; i < rawData.length; i++) outputArray[i] = rawData.charCodeAt(i);
  return outputArray;
}

async function verificarEstadoNotificacoes() {
  // Sem suporte nenhum (navegador antigo, iOS < 16.4, ou Safari fora do
  // modo "Adicionar à Tela de Início") — mostra o card com o motivo em vez
  // de só sumir, porque debugar isso remotamente (sem devtools no
  // aparelho) é impossível se o card simplesmente não aparecer sem dizer
  // por quê. navigator.standalone é a flag específica do iOS Safari pra
  // "aberto pelo ícone da Tela de Início" (display-mode: standalone cobre
  // Android/desktop).
  const emStandalone =
    window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true;

  if (!("Notification" in window) || !("serviceWorker" in navigator) || !("PushManager" in window)) {
    pushCard.hidden = false;
    pushEnableButton.hidden = true;
    pushStatus.hidden = false;
    pushStatus.textContent = emStandalone
      ? "Esse aparelho/navegador não suporta notificações push (no iPhone, precisa do iOS 16.4 ou mais recente)."
      : "Pra notificações funcionarem, abra o Sofos pelo ícone salvo na Tela de Início — não pelo Safari/Chrome direto.";
    return;
  }

  if (Notification.permission === "denied") {
    pushCard.hidden = false;
    pushEnableButton.hidden = true;
    pushStatus.hidden = false;
    pushStatus.textContent =
      "Notificações bloqueadas nesse aparelho — ative em Ajustes > Notificações > Sofos (iOS) ou nas permissões do site (Android).";
    return;
  }

  try {
    const registration = await navigator.serviceWorker.register("/sw.js");
    const subscription = await registration.pushManager.getSubscription();
    pushEnableButton.hidden = false;
    pushStatus.hidden = true;
    pushCard.hidden = !!subscription; // já inscrito nesse navegador — não precisa mostrar de novo
  } catch {
    // Registro do service worker falhou (raro) — mostra o card mesmo
    // assim, ativarNotificacoes tenta de novo e reporta o erro certo.
    pushCard.hidden = false;
  }
}

async function ativarNotificacoes() {
  pushEnableButton.disabled = true;
  pushStatus.hidden = true;
  try {
    const permissao = await Notification.requestPermission();
    if (permissao !== "granted") {
      pushStatus.hidden = false;
      pushStatus.textContent = "Permissão negada — sem ela não dá pra mandar nenhum alerta.";
      return;
    }

    // /sw.js (rota na raiz, ver app.py) e não /static/mobile/sw.js: com o
    // escopo /static/mobile/ ele nunca controla /mobile, e o `ready` abaixo
    // ficava pendurado pra sempre (botão apagado, sem erro nenhum).
    const registration = await navigator.serviceWorker.register("/sw.js");
    await navigator.serviceWorker.ready;

    const keyResponse = await fetch("/api/push/vapid-public-key", { headers: authHeaders() });
    if (!keyResponse.ok) throw new Error("sem chave VAPID");
    const { key } = await keyResponse.json();
    if (!key) throw new Error("VAPID não configurado no servidor");

    const subscription = await registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: urlBase64ToUint8Array(key),
    });

    const subJson = subscription.toJSON();
    const subscribeResponse = await fetch("/api/push/subscribe", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        endpoint: subJson.endpoint,
        keys: { p256dh: subJson.keys.p256dh, auth: subJson.keys.auth },
      }),
    });
    if (!subscribeResponse.ok) throw new Error("servidor recusou a inscrição");

    pushCard.hidden = true;
  } catch {
    pushStatus.hidden = false;
    pushStatus.textContent = "Não consegui ativar agora — tenta de novo em alguns segundos.";
  } finally {
    pushEnableButton.disabled = false;
  }
}

pushEnableButton.addEventListener("click", ativarNotificacoes);

// --- Lembretes ------------------------------------------------------------
// Continua em polling de propósito (não push, ver bloco de notificações
// acima, que existe pra OUTRAS features como o alarme de movimento) — toda
// vez que o app abre (e a cada LEMBRETES_POLL_MS enquanto ficar aberto),
// busca TODOS os lembretes ainda não confirmados (futuros e vencidos) e
// mostra na aba "Lembretes", marcando os vencidos com destaque. Cada um
// fica na lista até você tocar "Ok".
const LEMBRETES_POLL_MS = 30000;

function formatarQuandoLembrete(iso) {
  const quando = new Date(iso);
  return quando.toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

async function loadLembretes() {
  try {
    const response = await fetch("/api/lembretes/pendentes", { headers: authHeaders() });
    if (!response.ok) return;
    const lembretes = await response.json();

    if (!lembretes.length) {
      lembretesLista.innerHTML = '<p class="hint">Nenhum lembrete pendente.</p>';
      return;
    }

    lembretesLista.innerHTML = "";
    const agora = new Date();
    for (const lembrete of lembretes) {
      const atrasado = new Date(lembrete.quando) <= agora;

      const item = document.createElement("div");
      item.className = atrasado ? "lembrete-item lembrete-atrasado" : "lembrete-item";

      const texto = document.createElement("div");
      texto.className = "lembrete-texto";
      const tag = atrasado ? '<span class="tag-atrasado">atrasado</span>' : "";
      texto.innerHTML = `<span class="quando">${formatarQuandoLembrete(lembrete.quando)}</span>${tag}<span class="conteudo"></span>`;
      texto.querySelector(".conteudo").textContent = lembrete.texto;

      const okButton = document.createElement("button");
      okButton.type = "button";
      okButton.className = "lembrete-ok";
      okButton.textContent = "Ok";
      okButton.addEventListener("click", async () => {
        okButton.disabled = true;
        try {
          await fetch(`/api/lembretes/${lembrete.id}/confirmar`, { method: "POST", headers: authHeaders() });
          item.remove();
          if (!lembretesLista.children.length) {
            lembretesLista.innerHTML = '<p class="hint">Nenhum lembrete pendente.</p>';
          }
        } catch {
          okButton.disabled = false;
        }
      });

      item.appendChild(texto);
      item.appendChild(okButton);
      lembretesLista.appendChild(item);
    }
  } catch {
    // lembretes são um extra — não impede o resto do app de funcionar sem eles
  }
}

setInterval(() => {
  if (!dashboard.hidden) loadLembretes();
}, LEMBRETES_POLL_MS);

// --- Tarefas (tasks.py — Task Manager, com prazo/recorrência/evento) ------
// Diferente de Lembretes (aviso simples com horário): aqui inclui tarefa
// ÚNICA com prazo, RECORRENTE (repete) e por EVENTO ("quando eu chegar em
// casa..." — ver tasks.py). O back-end devolve os campos crus (due_at,
// recurrence, trigger_type, trigger_data como JSON em string) e aqui
// formata pra exibição, mesmo padrão de loadLembretes/formatarQuandoLembrete
// acima. Cada item tem dois botões — Concluir e Cancelar — em vez do "Ok"
// único de lembrete, porque tarefa tem os dois conceitos separados
// (ver tasks.concluir_task_manualmente vs tasks.cancelar_task).
const TAREFAS_POLL_MS = 30000;
const DIAS_SEMANA_LABEL = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"];

function formatarQuandoTarefa(tarefa) {
  if (tarefa.trigger_type === "event") {
    let dados = {};
    try {
      dados = JSON.parse(tarefa.trigger_data || "{}");
    } catch {
      dados = {};
    }
    const local = dados.local || "casa";
    const gatilho = dados.evento === "saida" ? `quando você sair de ${local}` : `quando você chegar em ${local}`;
    return dados.recorrente ? `${gatilho} (sempre)` : gatilho;
  }

  const quando = new Date(tarefa.due_at);
  let texto = quando.toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  if (tarefa.recurrence) {
    try {
      const rec = JSON.parse(tarefa.recurrence);
      if (rec.tipo === "diaria") texto += " (todo dia)";
      else if (rec.tipo === "intervalo") texto += ` (a cada ${rec.dias} dias)`;
      else if (rec.tipo === "semanal") texto += ` (toda ${rec.dias_semana.map((d) => DIAS_SEMANA_LABEL[d]).join(", ")})`;
      else if (rec.tipo === "mensal") texto += ` (todo dia ${rec.dia_mes} do mês)`;
    } catch {
      // recorrência mal-formada não deve derrubar a exibição do resto da tarefa
    }
  }
  return texto;
}

function removerTarefaDaLista(item) {
  item.remove();
  if (!tarefasLista.children.length) {
    tarefasLista.innerHTML = '<p class="hint">Nenhuma tarefa agendada.</p>';
  }
}

// Lista sem prazo (tarefas_pessoais.py) — só texto + Concluir, sem
// horário nem Cancelar (nessa lista os dois seriam a mesma coisa).
function removerTarefaPessoalDaLista(item) {
  item.remove();
  if (!tarefasPessoaisLista.children.length) {
    tarefasPessoaisLista.innerHTML = '<p class="hint">Nenhuma tarefa na lista.</p>';
  }
}

async function loadTarefasPessoais() {
  try {
    const response = await fetch("/api/tarefas-pessoais", { headers: authHeaders() });
    if (!response.ok) return;
    const tarefas = await response.json();

    if (!tarefas.length) {
      tarefasPessoaisLista.innerHTML = '<p class="hint">Nenhuma tarefa na lista.</p>';
      return;
    }

    tarefasPessoaisLista.innerHTML = "";
    for (const tarefa of tarefas) {
      const item = document.createElement("div");
      item.className = "tarefa-item";

      const texto = document.createElement("div");
      texto.className = "tarefa-texto";
      texto.innerHTML = '<span class="conteudo"></span>';
      texto.querySelector(".conteudo").textContent = tarefa.texto;

      const acoes = document.createElement("div");
      acoes.className = "tarefa-acoes";

      const concluirButton = document.createElement("button");
      concluirButton.type = "button";
      concluirButton.className = "tarefa-concluir";
      concluirButton.textContent = "Concluir";
      concluirButton.addEventListener("click", async () => {
        concluirButton.disabled = true;
        try {
          await fetch(`/api/tarefas-pessoais/${tarefa.id}/concluir`, { method: "POST", headers: authHeaders() });
          removerTarefaPessoalDaLista(item);
        } catch {
          concluirButton.disabled = false;
        }
      });

      acoes.appendChild(concluirButton);
      item.appendChild(texto);
      item.appendChild(acoes);
      tarefasPessoaisLista.appendChild(item);
    }
  } catch {
    // mesma regra de loadTarefas: extra, não derruba o resto do app
  }
}

async function loadTarefas() {
  loadTarefasPessoais();
  try {
    const response = await fetch("/api/tasks/ativas", { headers: authHeaders() });
    if (!response.ok) return;
    const tarefas = await response.json();

    if (!tarefas.length) {
      tarefasLista.innerHTML = '<p class="hint">Nenhuma tarefa agendada.</p>';
      return;
    }

    tarefasLista.innerHTML = "";
    for (const tarefa of tarefas) {
      const item = document.createElement("div");
      item.className = "tarefa-item";

      const texto = document.createElement("div");
      texto.className = "tarefa-texto";
      texto.innerHTML = '<span class="quando"></span><span class="conteudo"></span>';
      texto.querySelector(".quando").textContent = formatarQuandoTarefa(tarefa);
      texto.querySelector(".conteudo").textContent = tarefa.title;

      const acoes = document.createElement("div");
      acoes.className = "tarefa-acoes";

      const concluirButton = document.createElement("button");
      concluirButton.type = "button";
      concluirButton.className = "tarefa-concluir";
      concluirButton.textContent = "Concluir";
      concluirButton.addEventListener("click", async () => {
        concluirButton.disabled = true;
        try {
          await fetch(`/api/tasks/${tarefa.id}/concluir`, { method: "POST", headers: authHeaders() });
          removerTarefaDaLista(item);
        } catch {
          concluirButton.disabled = false;
        }
      });

      const cancelarButton = document.createElement("button");
      cancelarButton.type = "button";
      cancelarButton.className = "tarefa-cancelar";
      cancelarButton.textContent = "Cancelar";
      cancelarButton.addEventListener("click", async () => {
        cancelarButton.disabled = true;
        try {
          await fetch(`/api/tasks/${tarefa.id}/cancelar`, { method: "POST", headers: authHeaders() });
          removerTarefaDaLista(item);
        } catch {
          cancelarButton.disabled = false;
        }
      });

      acoes.appendChild(concluirButton);
      acoes.appendChild(cancelarButton);
      item.appendChild(texto);
      item.appendChild(acoes);
      tarefasLista.appendChild(item);
    }
  } catch {
    // tarefas são um extra — não impede o resto do app de funcionar sem elas
  }
}

setInterval(() => {
  if (!dashboard.hidden) loadTarefas();
}, TAREFAS_POLL_MS);

loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  loginError.hidden = true;

  const response = await fetch("/api/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pin: pinInput.value }),
  });

  if (!response.ok) {
    loginError.textContent = "PIN incorreto.";
    loginError.hidden = false;
    pinInput.value = "";
    return;
  }

  const { token } = await response.json();
  localStorage.setItem(TOKEN_KEY, token);
  pinInput.value = "";
  await checkSession();
});

logoutButton.addEventListener("click", () => {
  localStorage.removeItem(TOKEN_KEY);
  stopCameraStream();
  showLogin();
});

// --- Chat -------------------------------------------------------------
// Mesmo protocolo SSE do /api/chat do HUD desktop, só que com o header
// Authorization em vez de confiar em ser loopback. Voz (microfone +
// resposta falada) é tudo em cima disso: grava, transcreve em
// /api/transcrever, manda o texto por aqui como se tivesse sido digitado,
// e se veio de voz também toca a resposta em áudio (ver falarResposta).
async function sendMessage(text, { falarResposta = false } = {}) {
  addMessage("user", text);
  chatInput.value = "";
  chatInput.disabled = true;
  setState("processando");

  const assistantBubble = addMessage("assistant", "");
  const assistantP = assistantBubble.querySelector("p");
  let accumulated = "";

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ message: text }),
    });

    if (response.status === 401) {
      localStorage.removeItem(TOKEN_KEY);
      showLogin("Sessão expirada — entra com o PIN de novo.");
      return;
    }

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
          try {
            const { tool, detail } = JSON.parse(raw);
            setState("executando", (STATUS_LABELS[tool] || tool) + (detail ? ` (${detail})` : ""));
          } catch {
            setState("executando", raw);
          }
          continue;
        }

        const line = event.split("\n").find((l) => l.startsWith("data: "));
        if (!line) continue;
        const chunk = line.slice("data: ".length).replaceAll("\\n", "\n");
        accumulated += chunk;
        assistantP.textContent = accumulated;
        messagesPanel.scrollTop = messagesPanel.scrollHeight;
      }
    }
  } catch {
    assistantP.textContent = accumulated || "Deu erro ao falar com o Sofos agora.";
  } finally {
    chatInput.disabled = false;
    chatInput.focus();
    if (!falarResposta) setState("idle");
  }

  if (falarResposta && accumulated.trim()) {
    falarTexto(accumulated.trim());
  }
}

chatForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = chatInput.value.trim();
  if (!text) return;
  sendMessage(text);
});

// --- Voz: falar a resposta (TTS) ----------------------------------------
// Safari do iPhone só deixa audio.play() funcionar sem interação do
// usuário se ALGUM play() já tiver sido disparado direto (síncrono, sem
// nenhum await no meio) dentro de um toque real antes — ver
// destravarAudio(), chamado bem no início de iniciarGravacao(). Sem isso,
// o play() aqui embaixo (que só acontece depois de gravar → transcrever →
// esperar a resposta do chat, várias etapas assíncronas depois do toque)
// falhava sempre, silenciosamente.
const ttsAudio = document.getElementById("tts-audio");
let audioDestravado = false;

function destravarAudio() {
  if (audioDestravado) return;
  ttsAudio.play()
    .then(() => {
      ttsAudio.pause();
      ttsAudio.currentTime = 0;
      audioDestravado = true;
    })
    .catch(() => {
      // se falhar aqui também vai falhar tocar a resposta depois — sem
      // problema, o texto continua aparecendo na tela normalmente
    });
}

ttsAudio.addEventListener("ended", () => {
  stopAmp();
  setState("idle");
});

async function falarTexto(texto) {
  try {
    const response = await fetch("/api/tts", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ text: texto, rate: 1.0 }),
    });
    if (!response.ok) {
      setState("idle");
      return;
    }
    const blob = await response.blob();
    ttsAudio.src = URL.createObjectURL(blob);
    setState("falando");
    startAmp();
    await ttsAudio.play();
  } catch {
    // TTS é um extra — nunca deve travar o chat se falhar
    stopAmp();
    setState("idle");
  }
}

// --- Voz: gravar e transcrever (STT) -------------------------------------
// MediaRecorder → /api/transcrever (faster-whisper, mesmo motor do
// desktop, ver voz.py) → o texto transcrito entra no chat normal como se
// tivesse sido digitado, e a resposta vem falada de volta.
let mediaRecorder = null;
let audioChunks = [];
let gravando = false;

function _mimeTypeSuportado() {
  if (window.MediaRecorder && MediaRecorder.isTypeSupported("audio/mp4")) return "audio/mp4";
  if (window.MediaRecorder && MediaRecorder.isTypeSupported("audio/webm")) return "audio/webm";
  return "";
}

async function iniciarGravacao() {
  if (!navigator.mediaDevices || !window.MediaRecorder) {
    setState("idle", "Sem suporte a gravação de áudio");
    return;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const mimeType = _mimeTypeSuportado();
    mediaRecorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
    audioChunks = [];

    mediaRecorder.addEventListener("dataavailable", (e) => {
      if (e.data.size > 0) audioChunks.push(e.data);
    });
    mediaRecorder.addEventListener("stop", () => {
      stream.getTracks().forEach((t) => t.stop());
      const blob = new Blob(audioChunks, { type: mediaRecorder.mimeType || "audio/webm" });
      enviarAudioParaTranscrever(blob);
    });

    mediaRecorder.start();
    gravando = true;
    micButton.classList.add("gravando");
    setState("ouvindo");
  } catch {
    setState("idle", "Não consegui acessar o microfone");
  }
}

function pararGravacao() {
  gravando = false;
  micButton.classList.remove("gravando");
  if (mediaRecorder && mediaRecorder.state !== "inactive") mediaRecorder.stop();
}

async function enviarAudioParaTranscrever(blob) {
  setState("processando", "Transcrevendo...");
  try {
    const extensao = blob.type.includes("mp4") ? "mp4" : "webm";
    const formData = new FormData();
    formData.append("audio", blob, `audio.${extensao}`);

    const response = await fetch("/api/transcrever", {
      method: "POST",
      headers: authHeaders(),
      body: formData,
    });
    if (!response.ok) {
      setState("idle", "Não consegui transcrever o áudio");
      return;
    }
    const { texto } = await response.json();
    if (texto && texto.trim()) {
      sendMessage(texto.trim(), { falarResposta: true });
    } else {
      setState("idle", "Não entendi nada no áudio");
    }
  } catch {
    setState("idle", "Não consegui transcrever o áudio");
  }
}

micButton.addEventListener("click", () => {
  destravarAudio(); // tem que ser a primeira coisa, síncrona, direto no toque
  if (gravando) {
    pararGravacao();
  } else {
    iniciarGravacao();
  }
});

// --- Arquivos -----------------------------------------------------------
// Navegador simples da área sandboxed do files.py (pasta OneDrive do
// Pedro + alias Downloads). Clicar numa pasta entra nela, clicar num
// arquivo baixa (link normal do navegador — o cookie de sessão do login
// já autentica o GET, não precisa reimplementar isso em JS).
let currentFilesPath = "";

function formatSize(bytes) {
  if (bytes === null || bytes === undefined) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function renderBreadcrumb(path) {
  filesBreadcrumb.innerHTML = "";
  const raiz = document.createElement("button");
  raiz.type = "button";
  raiz.className = "crumb";
  raiz.textContent = "Raiz";
  raiz.addEventListener("click", () => loadFiles(""));
  filesBreadcrumb.appendChild(raiz);

  if (!path) return;
  const partes = path.split("/").filter(Boolean);
  let acumulado = "";
  for (const parte of partes) {
    acumulado = acumulado ? `${acumulado}/${parte}` : parte;
    const separador = document.createTextNode(" / ");
    filesBreadcrumb.appendChild(separador);
    const alvo = acumulado;
    const crumb = document.createElement("button");
    crumb.type = "button";
    crumb.className = "crumb";
    crumb.textContent = parte;
    crumb.addEventListener("click", () => loadFiles(alvo));
    filesBreadcrumb.appendChild(crumb);
  }
}

async function loadFiles(path) {
  currentFilesPath = path;
  renderBreadcrumb(path);
  filesList.innerHTML = '<p class="hint">carregando...</p>';

  try {
    const response = await fetch(`/api/files/list?path=${encodeURIComponent(path)}`, {
      headers: authHeaders(),
    });
    if (response.status === 401) {
      localStorage.removeItem(TOKEN_KEY);
      showLogin("Sessão expirada — entra com o PIN de novo.");
      return;
    }
    if (!response.ok) {
      filesList.innerHTML = '<p class="hint">Não consegui abrir essa pasta.</p>';
      return;
    }
    const { entries } = await response.json();
    filesList.innerHTML = "";
    if (!entries.length) {
      filesList.innerHTML = '<p class="hint">Pasta vazia.</p>';
      return;
    }
    for (const entry of entries) {
      const row = document.createElement(entry.is_dir ? "button" : "a");
      row.className = `file-row ${entry.is_dir ? "file-row-dir" : "file-row-file"}`;
      const filePath = path ? `${path}/${entry.name}` : entry.name;
      if (entry.is_dir) {
        row.type = "button";
        row.addEventListener("click", () => loadFiles(filePath));
      } else {
        row.href = `/api/files/download?path=${encodeURIComponent(filePath)}`;
      }
      const icon = document.createElement("span");
      icon.className = "file-icon";
      icon.textContent = entry.is_dir ? "\u{1F4C1}" : "\u{1F4C4}";
      const name = document.createElement("span");
      name.className = "file-name";
      name.textContent = entry.name;
      row.appendChild(icon);
      row.appendChild(name);
      if (!entry.is_dir) {
        const size = document.createElement("span");
        size.className = "file-size";
        size.textContent = formatSize(entry.size);
        row.appendChild(size);

        const wrap = document.createElement("div");
        wrap.className = "file-row-wrap";
        const emailButton = document.createElement("button");
        emailButton.type = "button";
        emailButton.className = "file-email-button";
        emailButton.setAttribute("aria-label", "Enviar por e-mail");
        emailButton.textContent = "✉️";
        emailButton.addEventListener("click", () => enviarArquivoPorEmail(filePath, entry.name, emailButton));
        wrap.appendChild(row);
        wrap.appendChild(emailButton);
        filesList.appendChild(wrap);
      } else {
        filesList.appendChild(row);
      }
    }
  } catch {
    filesList.innerHTML = '<p class="hint">Deu erro ao listar os arquivos.</p>';
  }
}

// Manda o arquivo por e-mail direto da lista, sem precisar passar pelo
// chat — mesma enviar_arquivo_email (correio.py) que o chat já usava.
async function enviarArquivoPorEmail(filePath, nomeArquivo, button) {
  const textoOriginal = button.textContent;
  button.disabled = true;
  button.textContent = "…";
  try {
    const response = await fetch("/api/files/email", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ path: filePath }),
    });
    const { mensagem } = await response.json();
    button.textContent = response.ok ? "✅" : "⚠️";
    button.title = mensagem || (response.ok ? `${nomeArquivo} enviado por e-mail.` : "Não consegui enviar.");
  } catch {
    button.textContent = "⚠️";
    button.title = "Não consegui enviar — confira a conexão.";
  } finally {
    setTimeout(() => {
      button.textContent = textoOriginal;
      button.disabled = false;
    }, 3000);
  }
}

// --- Câmera do quarto ---------------------------------------------------
// Poll de frame único (JPEG comum, /api/webcam/frame) em vez de um <img>
// apontado direto pro stream MJPEG multipart (/api/webcam/stream) — visto
// ao vivo que o Safari/iOS não decodifica multipart/x-mixed-replace num
// <img>: a requisição chega normal no servidor (200 OK, câmera abre de
// verdade), mas o navegador nunca dispara "load" e acaba mostrando ícone
// de imagem quebrada. Um <img src> comum, recarregado a cada intervalo,
// funciona em qualquer navegador — não é vídeo fluido, mas dá pra
// posicionar algo na frente da câmera. Autenticação é via cookie de
// sessão (setado no login, ver /api/login em app.py), não pelo header
// Authorization, porque <img> não manda headers customizados.
//
// Cada frame agenda o próximo só depois de "load"/"error" resolver (em
// vez de um setInterval fixo), então nunca empilha pedidos. A câmera fica
// aberta no PC enquanto alguém pede frame (webcam._CameraCompartilhada),
// por isso o próximo já pode ir quase na hora; em erro espera mais.
const CAMERA_POLL_INTERVALO_MS = 30;
const CAMERA_ERRO_INTERVALO_MS = 1500;
let cameraPollAtivo = false;

// Ao vivo (preferido): /api/webcam/ao-vivo manda os quadros em sequência
// numa resposta só — 4 bytes de tamanho + JPEG, ver gerar_ao_vivo em
// webcam.py — sem pagar a ida e volta celular→notebook→PC a cada quadro.
// O polling acima fica de reserva se o navegador não ler fetch aos pedaços.
let cameraAoVivo = null;   // AbortController da transmissão em andamento
let cameraUrlAtual = null; // blob do quadro na tela (liberado ao trocar)

function mostrarQuadroCamera(jpeg) {
  const url = URL.createObjectURL(new Blob([jpeg], { type: "image/jpeg" }));
  const anterior = cameraUrlAtual;
  cameraUrlAtual = url;
  cameraStream.src = url;
  if (anterior) URL.revokeObjectURL(anterior);
  cameraStatus.textContent = "";
  cameraStream.hidden = false;
}

async function transmitirCamera(controle) {
  const response = await fetch("/api/webcam/ao-vivo", { headers: authHeaders(), signal: controle.signal });
  if (!response.ok || !response.body) throw new Error("sem transmissão");
  const reader = response.body.getReader();
  let buffer = new Uint8Array(0);
  let quadros = 0;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return quadros;
    const junto = new Uint8Array(buffer.length + value.length);
    junto.set(buffer);
    junto.set(value, buffer.length);
    buffer = junto;
    let inicio = 0;
    while (buffer.length - inicio >= 4) {
      const tamanho = new DataView(buffer.buffer, inicio, 4).getUint32(0);
      if (buffer.length - inicio < 4 + tamanho) break;
      mostrarQuadroCamera(buffer.subarray(inicio + 4, inicio + 4 + tamanho));
      quadros++;
      inicio += 4 + tamanho;
    }
    buffer = buffer.slice(inicio);
  }
}

async function cicloCameraAoVivo(controle) {
  let falhasSemQuadro = 0;
  while (!controle.signal.aborted) {
    let quadros = 0;
    try {
      quadros = await transmitirCamera(controle);
    } catch {
      if (controle.signal.aborted) return;
    }
    if (controle.signal.aborted) return;
    falhasSemQuadro = quadros > 0 ? 0 : falhasSemQuadro + 1;
    if (falhasSemQuadro >= 3) {
      // Transmissão não está passando (navegador/rede): volta pro polling.
      cameraAoVivo = null;
      cameraPollAtivo = true;
      proximoFrameCamera();
      return;
    }
    cameraStatus.textContent = falhasSemQuadro ? "Não consegui abrir a câmera do quarto agora — tentando de novo..." : "reconectando...";
    await new Promise((r) => setTimeout(r, CAMERA_ERRO_INTERVALO_MS));
  }
}

function startCameraStream() {
  cameraStatus.textContent = "conectando...";
  cameraStream.hidden = true;
  if (window.ReadableStream && "body" in Response.prototype) {
    cameraAoVivo = new AbortController();
    cicloCameraAoVivo(cameraAoVivo);
    return;
  }
  cameraPollAtivo = true;
  proximoFrameCamera();
}

function proximoFrameCamera() {
  if (!cameraPollAtivo) return;
  cameraStream.src = `/api/webcam/frame?t=${Date.now()}`;
}

function stopCameraStream() {
  cameraPollAtivo = false;
  if (cameraAoVivo) {
    cameraAoVivo.abort();
    cameraAoVivo = null;
  }
  cameraStream.removeAttribute("src");
  if (cameraUrlAtual) {
    URL.revokeObjectURL(cameraUrlAtual);
    cameraUrlAtual = null;
  }
  cameraStream.hidden = true;
}

cameraStream.addEventListener("load", () => {
  if (!cameraPollAtivo) return; // ao vivo cuida da própria tela
  cameraStatus.textContent = "";
  cameraStream.hidden = false;
  setTimeout(proximoFrameCamera, CAMERA_POLL_INTERVALO_MS);
});

cameraStream.addEventListener("error", () => {
  if (!cameraPollAtivo) return;
  cameraStatus.textContent = "Não consegui abrir a câmera do quarto agora.";
  cameraStream.hidden = true;
  // Tenta de novo depois (câmera pode ter ficado disponível de novo —
  // ex: outra coisa que tava usando ela terminou).
  setTimeout(proximoFrameCamera, CAMERA_ERRO_INTERVALO_MS);
});

// --- Vídeo do alarme (toque no push "Movimento detectado") ---------------
// O push leva /mobile?alarme=<id>. O clipe é gravado pelo PC depois do
// push, então pode ainda não existir: enquanto grava, capivara esperando e
// confere de novo; se não vier (PC desligado, câmera em uso), capivara de
// "sem vídeo".
const alarmeView = document.getElementById("alarme-view");
const alarmeQuando = document.getElementById("alarme-quando");
const alarmeVideo = document.getElementById("alarme-video");
const alarmeEspera = document.getElementById("alarme-espera");
const alarmeCapivara = document.getElementById("alarme-capivara");
const alarmeEsperaTexto = document.getElementById("alarme-espera-texto");
const alarmeTentar = document.getElementById("alarme-tentar");
const ALARME_POLL_MS = 3000;
const CAPIVARA_ALARME_VERSAO = 2;
let alarmeEventoId = null;
let alarmeTimer = null;

function mostrarEsperaAlarme(tipo, texto, podeTentar = false) {
  alarmeVideo.hidden = true;
  alarmeEspera.hidden = false;
  alarmeEspera.dataset.tipo = tipo;
  // ?v=: o iPhone guarda a imagem pelo endereço — sobe o número quando a arte mudar.
  alarmeCapivara.src = `/mascote/${tipo}.png?v=${CAPIVARA_ALARME_VERSAO}`;
  alarmeEsperaTexto.textContent = texto;
  alarmeTentar.hidden = !podeTentar;
}

async function carregarEventoAlarme() {
  clearTimeout(alarmeTimer);
  if (alarmeEventoId === null) return;
  let evento;
  try {
    const response = await fetch(`/api/alarme/eventos/${alarmeEventoId}`, { headers: authHeaders() });
    if (response.status === 404) {
      mostrarEsperaAlarme("sem-video", "Não achei esse alerta do alarme.");
      return;
    }
    if (!response.ok) throw new Error(String(response.status));
    evento = await response.json();
  } catch {
    mostrarEsperaAlarme("sem-video", "Não consegui falar com o Sofos agora.", true);
    return;
  }

  const quando = new Date(evento.detectado_em);
  alarmeQuando.textContent = quando.toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" });

  if (evento.situacao === "gravando") {
    mostrarEsperaAlarme("esperando", "Ainda estou gravando o vídeo… já já ele aparece aqui.");
    alarmeTimer = setTimeout(carregarEventoAlarme, ALARME_POLL_MS);
  } else if (evento.situacao === "indisponivel") {
    mostrarEsperaAlarme("sem-video", "Esse vídeo não ficou disponível — o PC pode estar desligado ou a câmera estava em uso.");
  } else {
    alarmeEspera.hidden = true;
    alarmeVideo.hidden = false;
    alarmeVideo.src = `/api/alarme/eventos/${alarmeEventoId}/video`;
  }
}

alarmeVideo.addEventListener("error", () => {
  if (!alarmeVideo.getAttribute("src")) return;
  alarmeVideo.removeAttribute("src");
  mostrarEsperaAlarme("sem-video", "O vídeo existe, mas não consegui buscar ele no PC agora.", true);
});

alarmeTentar.addEventListener("click", carregarEventoAlarme);
document.getElementById("alarme-voltar").addEventListener("click", () => showTab("chat"));

function abrirAlarme(eventoId) {
  alarmeEventoId = eventoId;
  showTab("alarme");
}

function alarmeDaUrl(url) {
  const id = new URL(url, location.href).searchParams.get("alarme");
  return id && /^\d+$/.test(id) ? Number(id) : null;
}

// App já aberto quando tocou no push: o sw.js manda a URL por mensagem.
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.addEventListener("message", (event) => {
    const id = event.data?.tipo === "abrir" ? alarmeDaUrl(event.data.url) : null;
    if (id !== null && !dashboard.hidden) abrirAlarme(id);
  });
}

function showTab(tab) {
  if (tab !== "alarme") {
    clearTimeout(alarmeTimer);
    alarmeVideo.pause();
    alarmeVideo.removeAttribute("src");
    alarmeVideo.load();
    alarmeEventoId = null;
    if (location.search) history.replaceState(null, "", "/mobile");
  }
  alarmeView.hidden = tab !== "alarme";
  chatView.hidden = tab !== "chat";
  filesView.hidden = tab !== "files";
  cameraView.hidden = tab !== "camera";
  lembretesView.hidden = tab !== "lembretes";
  tarefasView.hidden = tab !== "tarefas";
  tabChatButton.classList.toggle("tab-active", tab === "chat");
  tabFilesButton.classList.toggle("tab-active", tab === "files");
  tabCameraButton.classList.toggle("tab-active", tab === "camera");
  tabLembretesButton.classList.toggle("tab-active", tab === "lembretes");
  tabTarefasButton.classList.toggle("tab-active", tab === "tarefas");

  if (tab === "files" && filesList.innerHTML === "") {
    loadFiles(currentFilesPath);
  }

  if (tab === "lembretes") {
    loadLembretes();
  }

  if (tab === "tarefas") {
    loadTarefas();
  }

  if (tab === "alarme") {
    carregarEventoAlarme();
  }

  if (tab === "camera") {
    startCameraStream();
  } else {
    stopCameraStream();
  }
}

tabChatButton.addEventListener("click", () => showTab("chat"));
tabFilesButton.addEventListener("click", () => showTab("files"));
tabCameraButton.addEventListener("click", () => showTab("camera"));
tabLembretesButton.addEventListener("click", () => showTab("lembretes"));
tabTarefasButton.addEventListener("click", () => showTab("tarefas"));

checkSession();
