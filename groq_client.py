# ============================================================
#  GROQ_CLIENT.PY — Modelo em nuvem (Groq) pro chat livre com ferramentas
# ============================================================
#
#  Sem GROQ_API_KEY configurada (config.py), ninguém chama nada daqui —
#  widget.py (_chamar_ollama_texto) e llm_client.py (_stream_reply_impl)
#  só usam isto quando a chave existe, senão seguem 100% locais (Ollama),
#  exatamente como antes.
#
#  Por que existe: o passo final de chat livre (quando nenhum regex do
#  projeto bateu) rodava sem tools= no Ollama local — testado ao vivo que
#  incluir as ferramentas em toda mensagem aumentava a latência de um
#  "bom dia" de ~25s pra ~45s (ver comentário em llm_client.py). Isso
#  significa que um pedido como "Sofos, conecta o Spotify" que não bate
#  em nenhum regex cai nesse passo e o modelo só CONVERSA sobre o pedido
#  em vez de executar — confirmado ao vivo a sessão inteira testando
#  Spotify. Groq roda em LPU (muito mais rápido que CPU local), então dá
#  pra ter ferramentas ativas nesse passo final sem repetir o problema de
#  latência que fez tools= ser removido de lá.
#
#  Mesmo princípio de sempre neste projeto — nunca confiar no LLM pra
#  narrar o que ele mesmo fez: quando o modelo chama uma ferramenta, a
#  resposta pro usuário é o RETORNO da própria ferramenta (que já vem
#  pronta pra mostrar/falar, ver tools_registry.py), nunca uma segunda
#  passada do modelo "explicando" o resultado. Só a primeira tool call é
#  executada (mesmo padrão do resto do projeto — ver IronTrack/route.ts,
#  widget.py's _resolver_tarefa).

import json
import re
import time

import requests

import codigo
import groq_chaves
import pesquisa_web
import tools_registry
from config import GROQ_API_KEY, GROQ_MODEL
from formatacao import sem_markdown

_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"


class GroqIndisponivelError(Exception):
    pass


# Testado ao vivo: sem isso, o modelo da Groq (bem maior que o local)
# respondia até uma pergunta comum ("queria saber mais sobre X") com
# título, bullet points e TABELA em markdown — nunca acontecia com o
# modelo local, que é simples demais pra formatar assim sozinho. Isso
# quebra tanto a voz (TTS lê a resposta em voz alta — uma tabela virada
# fala não faz sentido nenhum) quanto a UI (mostra texto cru, não
# renderiza markdown). Anexado no fim do system message de quem chama,
# nunca substitui a personalidade/regras que já vêm de lá.
#
# Mesmo assim o modelo às vezes ignora (visto ao vivo em 2026-10-04: uma
# pergunta sobre um comando virou um tutorial de 40 linhas com negrito e
# listas) — por isso a resposta também passa por formatacao.sem_markdown,
# e a instrução pede pra responder PRIMEIRO o que foi perguntado e
# pesquisar (pesquisa_web.py) em vez de chutar.
_INSTRUCAO_FORMATO = (
    "\n\nResponda sempre em texto corrido, como se estivesse falando em voz "
    "alta — nunca use markdown (sem #, sem **, sem tabelas, sem listas com "
    "- ou números). Comece pela resposta exata do que foi perguntado (o "
    "comando, o número, o nome) e seja curto: no máximo um parágrafo, não "
    "escreva um tutorial se ninguém pediu. Pergunta técnica — comando, "
    "configuração, instalação, erro de programa, passo a passo de como fazer "
    "algo no computador — SEMPRE use a ferramenta pesquisar_na_web antes de "
    "responder, mesmo achando que sabe (visto ao vivo: respondeu de memória um "
    "comando errado). Faça o mesmo pra qualquer coisa atual (preço, notícia, "
    "horário) ou quando pedirem pra pesquisar."
)


def _com_instrucao_formato(mensagens: list[dict]) -> list[dict]:
    mensagens = list(mensagens)
    if mensagens and mensagens[0].get("role") == "system":
        mensagens[0] = {**mensagens[0], "content": mensagens[0]["content"] + _INSTRUCAO_FORMATO}
    else:
        mensagens.insert(0, {"role": "system", "content": _INSTRUCAO_FORMATO.strip()})
    return mensagens


ESPERA_MAXIMA_LIMITE = 12.0  # s — acima disso, desiste e deixa cair pro Ollama local


def _postar(corpo: dict) -> requests.Response:
    try:
        return groq_chaves.post(
            _CHAT_URL,
            headers={"Content-Type": "application/json"},
            json=corpo,
            timeout=20,
        )
    except requests.RequestException as e:
        raise GroqIndisponivelError(f"falha de rede: {e}") from e


def _postar_esperando_limite(corpo: dict) -> requests.Response:
    resp = _postar(corpo)
    if resp.status_code == 429:
        espera = re.search(r"try again in ([\d.]+)s", resp.text)
        if espera and float(espera.group(1)) <= ESPERA_MAXIMA_LIMITE:
            print(f"[GROQ] limite por minuto, esperando {float(espera.group(1)):.0f}s pra tentar de novo")
            time.sleep(float(espera.group(1)) + 0.5)
            resp = _postar(corpo)
    if not resp.ok:
        raise GroqIndisponivelError(f"{resp.status_code}: {resp.text}")
    return resp


def escolher_ferramenta(mensagens: list[dict], schemas: list[dict], modelo: str | None = None) -> tuple[str, dict]:
    """Obriga o modelo a escolher UMA das `schemas` (tool_choice=required)
    e devolve (nome, args) sem executar — quem chama executa pelo
    tools_registry. Usado por tarefas_chat.py: lá o pedido já foi
    reconhecido como "mexer em tarefa", então conversa solta não serve."""
    if not GROQ_API_KEY:
        raise GroqIndisponivelError("GROQ_API_KEY não configurada.")
    resp = _postar_esperando_limite(
        {
            "model": modelo or GROQ_MODEL,
            "messages": mensagens,
            "tools": schemas,
            "tool_choice": "required",
            "temperature": 0.1,
        }
    )
    chamadas = resp.json()["choices"][0]["message"].get("tool_calls") or []
    if not chamadas:
        raise GroqIndisponivelError("o modelo não escolheu ferramenta nenhuma")
    chamada = chamadas[0]["function"]
    try:
        args = json.loads(chamada.get("arguments") or "{}")
    except json.JSONDecodeError:
        args = {}
    return chamada["name"], args


def responder_com_ferramentas(mensagens: list[dict]) -> str:
    """mensagens no formato Ollama/OpenAI ({"role": ..., "content": ...}).
    Levanta GroqIndisponivelError se a chave não estiver configurada ou a
    chamada falhar (rede, rate limit...) — quem chama decide se cai pro
    Ollama local nesse caso."""
    if not GROQ_API_KEY:
        raise GroqIndisponivelError("GROQ_API_KEY não configurada.")

    # A pesquisa (pesquisa_web.py) recebe do modelo só um resumo da
    # pergunta — guarda a frase original pra ela ver também.
    ultima_do_usuario = next((m["content"] for m in reversed(mensagens) if m.get("role") == "user"), "")
    pesquisa_web.definir_pergunta_original(ultima_do_usuario)
    if codigo.eh_pergunta_sobre_codigo(ultima_do_usuario):
        return tools_registry.executar_ferramenta("investigar_codigo", {"pergunta": ultima_do_usuario})

    corpo = {
        "model": GROQ_MODEL,
        "messages": _com_instrucao_formato(mensagens),
        "tools": tools_registry.SCHEMAS,
        "tool_choice": "auto",
        "temperature": 0.4,
    }
    resp = _postar(corpo)
    # Limite de tokens por minuto do plano gratuito: se a espera pedida é
    # curta, vale esperar e tentar de novo — cair pro Ollama local (quem
    # chama faz isso com o erro) daria uma resposta pior, sem ferramentas,
    # sem o Pedro saber por quê. Medido: ~3,5k tokens por pergunta só no
    # chat, de 8k por minuto.
    if resp.status_code == 429:
        espera = re.search(r"try again in ([\d.]+)s", resp.text)
        if espera and float(espera.group(1)) <= ESPERA_MAXIMA_LIMITE:
            print(f"[GROQ] limite por minuto, esperando {float(espera.group(1)):.0f}s pra tentar de novo")
            time.sleep(float(espera.group(1)) + 0.5)
            resp = _postar(corpo)

    if not resp.ok:
        raise GroqIndisponivelError(f"{resp.status_code}: {resp.text}")

    escolha = resp.json()["choices"][0]["message"]
    chamadas = escolha.get("tool_calls") or []

    if chamadas:
        chamada = chamadas[0]["function"]
        nome = chamada["name"]
        try:
            args = json.loads(chamada.get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {}
        return tools_registry.executar_ferramenta(nome, args)

    return sem_markdown(escolha.get("content") or "") or "Não consegui gerar uma resposta agora."
