const TOKEN_KEY = "sofos_mobile_token";

const loginScreen = document.getElementById("login-screen");
const dashboard = document.getElementById("dashboard");
const loginForm = document.getElementById("login-form");
const pinInput = document.getElementById("pin-input");
const loginError = document.getElementById("login-error");
const dashboardStatus = document.getElementById("dashboard-status");
const logoutButton = document.getElementById("logout-button");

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

async function checkSession() {
  const token = localStorage.getItem(TOKEN_KEY);
  if (!token) {
    showLogin();
    return;
  }

  const response = await fetch("/api/whoami", {
    headers: { Authorization: `Bearer ${token}` },
  });

  if (!response.ok) {
    localStorage.removeItem(TOKEN_KEY);
    showLogin();
    return;
  }

  dashboardStatus.textContent = "Conectado ao Sofos remotamente.";
  showDashboard();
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

checkSession();
