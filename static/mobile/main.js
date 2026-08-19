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
const chatLog = document.getElementById("chat-log");
const chatStatus = document.getElementById("chat-status");
const chatForm = document.getElementById("chat-form");
const chatInput = document.getElementById("chat-input");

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

function addMessage(role, text) {
  const bubble = document.createElement("div");
  bubble.className = `msg msg-${role}`;
  bubble.textContent = text;
  chatLog.appendChild(bubble);
  chatLog.scrollTop = chatLog.scrollHeight;
  return bubble;
}

async function loadHistory() {
  chatLog.innerHTML = "";
  try {
    const response = await fetch("/api/history", { headers: authHeaders() });
    if (!response.ok) return;
    const messages = await response.json();
    for (const msg of messages) {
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
}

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
  showLogin();
});

// --- Chat -------------------------------------------------------------
// Sem TTS/microfone contínuo aqui (diferente do HUD desktop) — celular é
// pra digitar rápido na rua. Mesmo protocolo SSE do /api/chat, só que com
// o header Authorization em vez de confiar em ser loopback.
async function sendMessage(text) {
  addMessage("user", text);
  chatInput.value = "";
  chatInput.disabled = true;
  chatStatus.textContent = "pensando...";

  const assistantBubble = addMessage("assistant", "");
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
            chatStatus.textContent = (STATUS_LABELS[tool] || tool) + (detail ? ` (${detail})` : "");
          } catch {
            chatStatus.textContent = raw;
          }
          continue;
        }

        const line = event.split("\n").find((l) => l.startsWith("data: "));
        if (!line) continue;
        const chunk = line.slice("data: ".length).replaceAll("\\n", "\n");
        accumulated += chunk;
        assistantBubble.textContent = accumulated;
        chatLog.scrollTop = chatLog.scrollHeight;
      }
    }
  } catch {
    assistantBubble.textContent = accumulated || "Deu erro ao falar com o Sofos agora.";
  } finally {
    chatStatus.textContent = "";
    chatInput.disabled = false;
    chatInput.focus();
  }
}

chatForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = chatInput.value.trim();
  if (!text) return;
  sendMessage(text);
});

checkSession();
