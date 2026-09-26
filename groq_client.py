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

import requests

import tools_registry
from config import GROQ_API_KEY, GROQ_MODEL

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
_INSTRUCAO_FORMATO = (
    "\n\nResponda sempre em texto corrido, como se estivesse falando em voz "
    "alta — nunca use markdown (sem #, sem **, sem tabelas, sem listas com "
    "- ou números). Seja direto e conciso, não escreva um artigo."
)


def _com_instrucao_formato(mensagens: list[dict]) -> list[dict]:
    mensagens = list(mensagens)
    if mensagens and mensagens[0].get("role") == "system":
        mensagens[0] = {**mensagens[0], "content": mensagens[0]["content"] + _INSTRUCAO_FORMATO}
    else:
        mensagens.insert(0, {"role": "system", "content": _INSTRUCAO_FORMATO.strip()})
    return mensagens


def responder_com_ferramentas(mensagens: list[dict]) -> str:
    """mensagens no formato Ollama/OpenAI ({"role": ..., "content": ...}).
    Levanta GroqIndisponivelError se a chave não estiver configurada ou a
    chamada falhar (rede, rate limit...) — quem chama decide se cai pro
    Ollama local nesse caso."""
    if not GROQ_API_KEY:
        raise GroqIndisponivelError("GROQ_API_KEY não configurada.")

    try:
        resp = requests.post(
            _CHAT_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={
                "model": GROQ_MODEL,
                "messages": _com_instrucao_formato(mensagens),
                "tools": tools_registry.SCHEMAS,
                "tool_choice": "auto",
                "temperature": 0.4,
            },
            timeout=20,
        )
    except requests.RequestException as e:
        raise GroqIndisponivelError(f"falha de rede: {e}") from e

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

    return escolha.get("content") or "Não consegui gerar uma resposta agora."
