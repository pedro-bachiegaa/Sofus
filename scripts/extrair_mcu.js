// Extrai a lista MCU (filmes/séries/curtas em ordem cronológica e de
// lançamento) direto do index.html do repo clonado do Doomsday, e imprime
// como JSON no stdout — vingadores.py chama isso via subprocess em vez de
// duplicar a lista em Python, então ela nunca desatualiza sozinha: se
// Pedro editar a lista no repo e der `git pull`, o próximo `git pull`
// nesse clone (feito por vingadores.py) já reflete direto.
//
// Uso: node extrair_mcu.js <caminho para o index.html do Doomsday>

const fs = require("fs");

const caminho = process.argv[2];
if (!caminho) {
  console.error("uso: node extrair_mcu.js <index.html>");
  process.exit(1);
}

const conteudo = fs.readFileSync(caminho, "utf-8");

const inicioMarcador = "function eps(list)";
const fimMarcador = "\n];";

const inicio = conteudo.indexOf(inicioMarcador);
if (inicio === -1) {
  console.error("não achei 'function eps(list)' no arquivo — mudou a estrutura?");
  process.exit(1);
}

const fimBusca = conteudo.indexOf(fimMarcador, inicio);
if (fimBusca === -1) {
  console.error("não achei o fechamento do array MCU (']')");
  process.exit(1);
}

const trecho = conteudo.slice(inicio, fimBusca + fimMarcador.length);

// eval isolado: só o trecho que declara eps/epsN/MCU, nada do resto da
// página (sem DOM, sem firebase) — não é código de terceiros não
// confiável, é o próprio repo que o Pedro pediu pra integrar.
const contexto = {};
// eslint-disable-next-line no-new-func
const executar = new Function("exports", trecho + "\nexports.MCU = MCU;");
executar(contexto);

process.stdout.write(JSON.stringify(contexto.MCU));
