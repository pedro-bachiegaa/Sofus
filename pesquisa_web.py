"""Pesquisa na internet — a ferramenta "pesquisar_na_web".

Antes o Sofos só sabia o que o modelo já trazia de memória (e a Wikipédia
quando pedido): "pode pesquisar pra mim?" não tinha como ser atendido.

Usa a pesquisa embutida do Groq (`browser_search`, disponível nos modelos
gpt-oss — o mesmo do chat livre, ver groq_client.py): o próprio modelo
navega em sites e responde com o que achou. É uma chamada SEPARADA, só pra
pesquisar — a documentação do Groq não garante misturar essa pesquisa com
as ferramentas do Sofos na mesma chamada. Quem decide pesquisar é o
modelo do chat livre, chamando esta ferramenta (tools_registry.py); e como
sempre no projeto, o que ela devolve é a resposta que vai pro usuário.
"""

import os
import re

import requests

from config import GROQ_API_KEY
from formatacao import sem_markdown

_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
# browser_search só existe nos gpt-oss (20b, 120b). O 20b por padrão, e não
# o 120b do chat: no plano gratuito o limite de tokens por minuto é POR
# MODELO (8000), e uma pergunta com pesquisa gastou ~3,5k no chat + ~5k na
# pesquisa (medido) — no mesmo modelo, uma só já estourava o minuto.
# Testado: o 20b acertou a mesma pergunta que o 120b.
MODELO_PESQUISA = os.getenv("GROQ_MODELO_PESQUISA", "openai/gpt-oss-20b")
TIMEOUT_SEGUNDOS = 60  # a pesquisa navega em sites — bem mais lenta que um chat

_INSTRUCOES = (
    "Você é o Sofos, assistente pessoal do Pedro. Pesquise na internet pra "
    "responder a pergunta dele, em português do Brasil. A pergunta pode ter "
    "vindo da voz, com palavras transcritas erradas — entenda pelo contexto "
    "o que ele quis dizer. Comece pela resposta EXATA do que foi perguntado "
    "— o comando, o número, o nome, o passo — e só depois, se ajudar, no "
    "máximo duas ou três frases de contexto. Se houver um jeito antigo e um "
    "atual (ex: algo que mudou numa versão nova), diga os dois. Não ensine a "
    "burlar licença ou ativação de software (KMS, chaves genéricas, crack): "
    "se for isso, diga que precisa de uma licença válida. Texto corrido, como "
    "se estivesse falando: nada de markdown, títulos, listas ou negrito. "
    "Termine com uma linha 'Fonte: ' e o nome do site principal que você usou."
)

# Frase original do Pedro no pedido em andamento (groq_client grava antes
# de chamar o modelo). O argumento "pergunta" da ferramenta é um RESUMO
# feito pelo modelo do chat — visto ao vivo que o resumo perdeu a pista
# principal ("um comando que começa com O, O, B") e a pesquisa respondeu
# outra coisa. Com a frase original junto, quem pesquisa vê tudo.
_pergunta_original = ""


def definir_pergunta_original(texto: str) -> None:
    global _pergunta_original
    _pergunta_original = (texto or "").strip()

PESQUISAR_WEB_TOOL = {
    "type": "function",
    "function": {
        "name": "pesquisar_na_web",
        "description": (
            "Pesquisa na internet e devolve a resposta pronta. Use quando o "
            "usuário pedir pra pesquisar/procurar/ver na internet, ou quando a "
            "pergunta depender de informação atual, específica ou técnica que "
            "você não tem certeza — comandos, configurações, passo a passo de "
            "como fazer algo, preços, notícias, horários, lançamentos. Passe a "
            "pergunta completa, com o contexto que o usuário deu."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "pergunta": {
                    "type": "string",
                    "description": "A pergunta completa a pesquisar, ex: 'comando pra instalar o Windows 11 sem internet na tela de configuração'.",
                },
            },
            "required": ["pergunta"],
        },
    },
}


_OUTRO_MODELO = {"openai/gpt-oss-20b": "openai/gpt-oss-120b", "openai/gpt-oss-120b": "openai/gpt-oss-20b"}


def _pesquisar(modelo: str, pedido: str) -> requests.Response:
    return requests.post(
        _CHAT_URL,
        headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
        json={
            "model": modelo,
            "messages": [
                {"role": "system", "content": _INSTRUCOES},
                {"role": "user", "content": pedido},
            ],
            "tools": [{"type": "browser_search"}],
            "tool_choice": "required",
            # Recomendação do Groq: esforço alto deixa a navegação longa e
            # gasta muito mais tokens.
            "reasoning_effort": "low",
            "temperature": 0.3,
        },
        timeout=TIMEOUT_SEGUNDOS,
    )


def pesquisar_na_web(pergunta: str) -> str:
    if not GROQ_API_KEY:
        return "Não consigo pesquisar na internet: a chave do Groq não está configurada."
    pedido = pergunta
    if _pergunta_original and _pergunta_original != pergunta.strip():
        pedido = (
            f"O que o Pedro falou (transcrito da voz, pode ter palavras erradas): {_pergunta_original}\n\n"
            f"Resumo do que pesquisar: {pergunta}"
        )
    try:
        resp = _pesquisar(MODELO_PESQUISA, pedido)
        # Falha passageira da pesquisa do Groq (visto ao vivo: um 400 que,
        # repetido logo depois, deu certo nos dois modelos) — tenta de novo
        # uma vez no outro modelo gpt-oss, que tem limite por minuto próprio.
        if not resp.ok and resp.status_code != 429:
            print(f"[pesquisa] {MODELO_PESQUISA} respondeu {resp.status_code}: {resp.text[:300]}")
            resp = _pesquisar(_OUTRO_MODELO.get(MODELO_PESQUISA, MODELO_PESQUISA), pedido)
    except requests.RequestException as e:
        return f"Não consegui pesquisar agora (falha de rede: {e})."
    if resp.status_code == 429:
        # Plano gratuito do Groq: limite de tokens por minuto.
        espera = re.search(r"try again in ([\d.]+)s", resp.text)
        quando = f" Tenta de novo em uns {round(float(espera.group(1)))} segundos." if espera else ""
        return f"Bati no limite de uso do Groq por minuto, não deu pra pesquisar agora.{quando}"
    if not resp.ok:
        return f"Não consegui pesquisar agora (o Groq respondeu {resp.status_code})."

    texto = (resp.json()["choices"][0]["message"].get("content") or "").strip()
    if not texto:
        return "Pesquisei, mas não achei uma resposta clara pra isso."
    # Marcas de citação que o modelo às vezes deixa ("【1†L3-L5】") e o
    # markdown que ele usa mesmo instruído a não usar (visto no 1º teste).
    texto = re.sub(r"\s*【[^】]*】", "", texto).replace("\\\\", "\\")  # "OOBE\\BYPASSNRO" -> "OOBE\BYPASSNRO"
    return sem_markdown(texto)
