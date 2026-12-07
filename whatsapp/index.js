// Avisa o Sofos quando um contato de contatos.json manda mensagem.
//
// Entra como "aparelho conectado" do WhatsApp (QR code no primeiro uso). Só
// avisa QUEM mandou: o texto da mensagem não é lido, guardado nem enviado a
// lugar nenhum, e este programa nunca manda mensagem.
//
// contatos.json: "nome salvo no WhatsApp": "como o Sofos deve chamar".

const fs = require("fs");
const https = require("https");
const http = require("http");
const path = require("path");
const qrcode = require("qrcode-terminal");
const { Client, LocalAuth } = require("whatsapp-web.js");

const SOFOS_URL = process.env.SOFOS_NOTIFICAR_URL || "https://127.0.0.1:8000/api/notificar";
const SILENCIO_MS = 2 * 60 * 1000; // várias mensagens seguidas = um aviso só
const INICIO = Date.now() / 1000;
// Sessão fora do OneDrive: quem tem essa pasta entra na conta.
const PASTA_SESSAO = path.join(process.env.LOCALAPPDATA || __dirname, "Sofos", "whatsapp");
const NAVEGADORES = [
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
];

const normalizar = (nome) => (nome || "").normalize("NFC").trim().toLowerCase();
const contatos = new Map(
  Object.entries(JSON.parse(fs.readFileSync(path.join(__dirname, "contatos.json"), "utf8")))
    .map(([salvo, apelido]) => [normalizar(salvo), apelido]),
);
const ultimoAviso = new Map();

function avisar(apelido) {
  const url = new URL(SOFOS_URL);
  const corpo = JSON.stringify({ titulo: "💬 WhatsApp", texto: `${apelido} mandou mensagem.` });
  const local = ["127.0.0.1", "localhost"].includes(url.hostname);
  const pedido = (url.protocol === "https:" ? https : http).request(
    url,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(corpo) },
      // O certificado do servidor não vale pra 127.0.0.1; a chamada não sai da máquina.
      rejectUnauthorized: !local,
    },
    (resposta) => {
      resposta.resume();
      console.log(`aviso de ${apelido}: ${resposta.statusCode}`);
    },
  );
  pedido.on("error", (erro) => console.error(`não consegui avisar o Sofos: ${erro.message}`));
  pedido.end(corpo);
}

const navegador = NAVEGADORES.find((caminho) => fs.existsSync(caminho));
const cliente = new Client({
  authStrategy: new LocalAuth({ dataPath: PASTA_SESSAO }),
  puppeteer: { headless: true, executablePath: navegador },
});

cliente.on("qr", (qr) => {
  // Limpa antes: o código novo precisa caber inteiro na tela do notebook.
  console.clear();
  console.log("No celular: WhatsApp > Aparelhos conectados > Conectar um aparelho");
  qrcode.generate(qr, { small: true }, (desenho) => process.stdout.write(`${desenho.trimEnd()}\n`));
});
cliente.on("ready", () => console.log(`Conectado. De olho em ${contatos.size} contatos.`));
cliente.on("disconnected", (motivo) => {
  console.error(`Desconectado: ${motivo}`);
  process.exit(1);
});

cliente.on("message", async (mensagem) => {
  try {
    // Grupos, status e o que chegou antes de ligar ficam de fora.
    if (mensagem.fromMe || mensagem.isStatus || mensagem.from.endsWith("@g.us")) return;
    if (mensagem.timestamp < INICIO - 60) return;
    const contato = await mensagem.getContact();
    const apelido = contatos.get(normalizar(contato.name));
    if (!apelido) return;
    if (Date.now() - (ultimoAviso.get(apelido) || 0) < SILENCIO_MS) return;
    ultimoAviso.set(apelido, Date.now());
    avisar(apelido);
  } catch (erro) {
    console.error(`erro ao tratar mensagem: ${erro.message}`);
  }
});

cliente.initialize();
