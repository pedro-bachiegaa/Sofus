# ============================================================
#  CODIGO.PY — O Sofos lê o próprio código pra explicar e avaliar melhorias
# ============================================================
#
#  SÓ LEITURA: nada aqui escreve, apaga ou executa arquivo do projeto.
#
#  O plano grátis do Groq (8 mil tokens/min) não comporta o projeto numa
#  chamada, então o modelo investiga em passos: vê o esboço de um arquivo,
#  busca um nome, lê um trecho. Só os resultados mais recentes vão inteiros
#  na chamada seguinte, e quando bate o limite a gente espera.
#
#  Só entram arquivos de código e documentação: .env, secrets/, certs/,
#  data/, cookies, contatos.json e o banco ficam de fora por construção.
#
#  Uso direto no terminal:  python codigo.py "o que precisaria mudar pra..."

from __future__ import annotations

import ast
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

import groq_chaves
from config import GROQ_MODEL
from formatacao import sem_markdown

RAIZ = Path(__file__).resolve().parent

_EXTENSOES = {".py", ".js", ".html", ".css", ".ps1", ".md", ".bat", ".ino"}
_PASTAS_FORA = {
    ".git", ".claude", "venv", "node_modules", "__pycache__", "secrets", "certs",
    "data", "aprendizados", "vendor", "voices", "assets", "animacoes",
}

_URL = "https://api.groq.com/openai/v1/chat/completions"
_MAX_PASSOS = 7
_MAX_RESULTADO = 5000      # caracteres por resultado de ferramenta
_MAX_NO_HISTORICO = 12000  # soma dos resultados reenviados (~3,5k tokens)
_MAX_LINHAS = 120
_MAX_ESPERAS = 5


def listar_arquivos() -> list[str]:
    achados = []
    for pasta, subpastas, nomes in os.walk(RAIZ):
        # Corta as pastas de fora antes de entrar: o venv tem milhares de arquivos.
        subpastas[:] = [p for p in subpastas if p not in _PASTAS_FORA]
        relativa = Path(pasta).relative_to(RAIZ)
        achados += [(relativa / n).as_posix() for n in nomes if Path(n).suffix.lower() in _EXTENSOES]
    return sorted(achados)


def _linhas(arquivo: str) -> list[str]:
    return (RAIZ / arquivo).read_text(encoding="utf-8", errors="replace").splitlines()


def _ler(arquivo: str) -> list[str] | None:
    """Linhas do arquivo, só se ele está na lista permitida."""
    nome = str(arquivo).replace("\\", "/").removeprefix("./")
    return _linhas(nome) if nome in listar_arquivos() else None


def buscar(termo: str) -> str:
    try:
        padrao = re.compile(termo, re.IGNORECASE)
    except re.error:
        padrao = re.compile(re.escape(termo), re.IGNORECASE)
    achados = []
    for arquivo in listar_arquivos():
        for numero, linha in enumerate(_linhas(arquivo), 1):
            if padrao.search(linha):
                achados.append(f"{arquivo}:{numero}: {linha.strip()[:140]}")
                if len(achados) == 40:
                    return "\n".join(achados) + "\n(há mais; refine o termo)"
    return "\n".join(achados) or "Nada encontrado."


def esboco(arquivo: str) -> str:
    linhas = _ler(arquivo)
    if linhas is None:
        return "Arquivo não disponível."
    cabecalho = "\n".join(linhas[:15])
    if not arquivo.endswith(".py"):
        return f"{len(linhas)} linhas. Começo:\n{cabecalho}"
    try:
        arvore = ast.parse("\n".join(linhas))
    except SyntaxError:
        return f"{len(linhas)} linhas, com erro de sintaxe. Começo:\n{cabecalho}"
    itens = []
    for no in ast.walk(arvore):
        if isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            doc = (ast.get_docstring(no) or "").split("\n")[0][:80]
            itens.append((no.lineno, f"{no.lineno}-{no.end_lineno} {no.name}  {doc}".rstrip()))
    return f"{len(linhas)} linhas.\n{cabecalho}\n---\n" + "\n".join(t for _, t in sorted(itens))


def ler_trecho(arquivo: str, inicio: int = 1, fim: int = 0) -> str:
    linhas = _ler(arquivo)
    if linhas is None:
        return "Arquivo não disponível."
    inicio = max(1, int(inicio))
    fim = min(len(linhas), int(fim) or inicio + _MAX_LINHAS - 1, inicio + _MAX_LINHAS - 1)
    return "\n".join(f"{n}: {linhas[n - 1]}" for n in range(inicio, fim + 1)) or "Intervalo vazio."


_FERRAMENTAS = {"buscar": buscar, "esboco": esboco, "ler_trecho": ler_trecho}


def _schema(nome: str, descricao: str, propriedades: dict, obrigatorios: list[str]) -> dict:
    parametros = {"type": "object", "properties": propriedades, "required": obrigatorios}
    return {"type": "function", "function": {"name": nome, "description": descricao, "parameters": parametros}}


_TEXTO = {"type": "string"}
_NUMERO = {"type": "integer"}
_SCHEMAS = [
    _schema("buscar", "Busca um texto ou regex em todo o código.", {"termo": _TEXTO}, ["termo"]),
    _schema("esboco", "Cabeçalho e funções de um arquivo, com números de linha.", {"arquivo": _TEXTO}, ["arquivo"]),
    _schema(
        "ler_trecho", f"Lê até {_MAX_LINHAS} linhas de um arquivo.",
        {"arquivo": _TEXTO, "inicio": _NUMERO, "fim": _NUMERO}, ["arquivo", "inicio"],
    ),
]

_SISTEMA = (
    "Você é o Sofos analisando o seu próprio código-fonte para o Pedro. Investigue "
    "com as ferramentas antes de responder: nunca afirme nada sobre o código sem ter "
    "lido. Se ele propuser uma melhoria, diga o que já existe, quais arquivos e "
    "funções mudariam, os riscos e os passos. Se a ideia for ruim ou já estiver "
    "pronta, diga. Você só lê, nunca altera. Responda em português, em texto corrido "
    "sem markdown, direto, em no máximo três parágrafos curtos."
)


def _chamar(mensagens: list[dict], com_ferramentas: bool) -> dict:
    corpo = {"model": GROQ_MODEL, "messages": mensagens, "temperature": 0.2, "max_completion_tokens": 1500}
    if com_ferramentas:
        corpo |= {"tools": _SCHEMAS, "tool_choice": "auto"}
    for _ in range(_MAX_ESPERAS):
        resp = groq_chaves.post(_URL, headers={"Content-Type": "application/json"}, json=corpo, timeout=60)
        if resp.status_code != 429:
            break
        espera = min(groq_chaves._descanso(resp), 90)
        print(f"[CODIGO] limite do Groq, esperando {espera:.0f}s")
        time.sleep(espera + 0.5)
    if not resp.ok:
        raise RuntimeError(f"{resp.status_code}: {resp.text[:300]}")
    return resp.json()["choices"][0]["message"]


def _encurtar_antigos(mensagens: list[dict]) -> None:
    total = 0
    for m in reversed(mensagens):
        if m["role"] != "tool":
            continue
        total += len(m["content"])
        if total > _MAX_NO_HISTORICO and len(m["content"]) > 300:
            m["content"] = m["content"][:250] + "\n(resto removido pra caber; leia de novo se precisar)"


# Pergunta claramente sobre o próprio Sofos vai direto pra cá, sem deixar o
# modelo decidir: visto ao vivo (2026-12-17) ele inventar uma plataforma
# inteira em vez de olhar o vingadores.py. "os eu" é o "o seu" digitado torto.
_SEU = r"(?:seus?|suas?|teus?|tuas?|os eu)"
_SOBRE_O_CODIGO = re.compile(
    rf"\bcomo (?:é |e )?(?:que )?funcionam?(?: \w+){{0,2}} {_SEU}\b"
    r"|\bcomo (?:é |e )?(?:que )?(?:voc[eê]|vc) funciona\b"
    rf"|\b{_SEU} (?:pr[oó]prio )?(?:c[oó]digo|integra[cç][aã]o)\b"
    r"|\b(?:mudar|alterar|melhorar) (?:em voc[eê]|em vc|no sofos)\b",
    re.IGNORECASE,
)


def eh_pergunta_sobre_codigo(texto: str) -> bool:
    return bool(_SOBRE_O_CODIGO.search(texto))


def investigar_codigo(pergunta: str) -> str:
    nomes = " ".join(a for a in listar_arquivos() if not a.startswith("tests/"))
    mensagens = [
        {"role": "system", "content": f"{_SISTEMA}\n\nArquivos: {nomes}"},
        {"role": "user", "content": pergunta},
    ]
    try:
        for passo in range(_MAX_PASSOS):
            _encurtar_antigos(mensagens)
            resposta = _chamar(mensagens, com_ferramentas=True)
            chamadas = resposta.get("tool_calls") or []
            if not chamadas:
                return sem_markdown(resposta.get("content") or "") or "Não consegui concluir a análise."
            mensagens.append({"role": "assistant", "content": resposta.get("content") or "", "tool_calls": chamadas})
            for chamada in chamadas:
                nome = chamada["function"]["name"]
                try:
                    args = json.loads(chamada["function"].get("arguments") or "{}")
                    resultado = _FERRAMENTAS[nome](**args)
                except (KeyError, TypeError, ValueError) as e:
                    resultado = f"Chamada inválida: {e}"
                    args = {}
                print(f"[CODIGO] passo {passo + 1}: {nome} {args}")
                mensagens.append(
                    {"role": "tool", "tool_call_id": chamada["id"], "content": resultado[:_MAX_RESULTADO]}
                )
        # Acabaram os passos: responde com o que já leu, sem ferramentas.
        lido = "\n\n".join(m["content"] for m in mensagens if m["role"] == "tool")[-_MAX_NO_HISTORICO:]
        final = _chamar(
            [
                {"role": "system", "content": _SISTEMA},
                {"role": "user", "content": f"{pergunta}\n\nTrechos já lidos:\n{lido}\n\nResponda agora e diga o que ficou sem verificar."},
            ],
            com_ferramentas=False,
        )
        return sem_markdown(final.get("content") or "") or "Não consegui concluir a análise."
    except (requests.RequestException, RuntimeError) as e:
        print(f"[CODIGO] {e}")
        return "Não consegui analisar o código agora: o Groq não respondeu. Tente de novo em um minuto."


INVESTIGAR_CODIGO_TOOL = _schema(
    "investigar_codigo",
    "Lê o código-fonte do próprio Sofos. SEMPRE use quando Pedro perguntar como você "
    "funciona por dentro, relatar um bug seu ou propor uma melhoria ou função nova "
    "pra você ('quero que você...', 'o que precisaria mudar em você'): não responda "
    "de cabeça. Não altera nada.",
    {"pergunta": {"type": "string", "description": "A pergunta ou proposta completa de Pedro."}},
    ["pergunta"],
)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(investigar_codigo(" ".join(sys.argv[1:]) or "Como o aviso de WhatsApp chega até mim?"))
