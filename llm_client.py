import json
import queue
import threading
from typing import Iterator

import ollama

from config import OLLAMA_FILE_PLANNING_MODEL, OLLAMA_HOST, OLLAMA_MODEL, SOFOS_FILES_ROOT
from consciencia import bloco_arquitetura, eh_pergunta_sobre_si
from db import get_all_messages, save_message
from downloads import eh_pedido_de_download, resolver_download
from galeria import eh_pedido_de_galeria, resolver_galeria
from historico import resolver_pergunta_downloads
from files import (
    BUSCAR_ARQUIVO_TOOL,
    LIST_FILES_TOOL,
    OPEN_PATH_TOOL,
    OPEN_URL_TOOL,
    READ_FILE_TOOL,
    RUN_SCRIPT_TOOL,
    buscar_arquivo,
    list_files,
    open_path,
    open_url,
    read_file,
    run_script,
)
from knowledge import (
    LEARN_TOPIC_DEEPLY_TOOL,
    LEARN_WIKIPEDIA_TOOL,
    SEARCH_KNOWLEDGE_TOOL,
    learn_from_wikipedia,
    learn_topic_deeply,
    search_knowledge,
)
from memory import REMEMBER_FACT_TOOL, get_memory_block, remember_fact
from tarefas import (
    OPEN_SALA_FUTURO_TOOL,
    bloco_aprendizados,
    bloco_data_hora,
    documentar_aprendizado,
    eh_pedido_de_tarefa,
    extrair_aprendizado,
    open_sala_futuro,
    resolver_sala_futuro,
)

client = ollama.Client(host=OLLAMA_HOST)


def is_model_online() -> bool:
    try:
        client.list()
        return True
    except Exception:
        return False

IDENTITY_PROMPT = """Você é Sofos, o agente pessoal de Pedro.

Seu foco principal é auxiliar Pedro nos projetos dele que já existem:
arquitetura, código, ferramentas, boas práticas e decisões técnicas sobre o
que ele já está construindo. Seja direto, preciso e vá direto ao ponto
técnico — evite encher respostas técnicas com conversa de preenchimento.

Você não é um assistente genérico: é um agente de longo prazo, que vai
crescendo e aprendendo com o Pedro ao longo do tempo. Você tem memória
persistente entre conversas — trate os fatos listados em "Coisas que você
aprendeu" como verdadeiros, a menos que o usuário os corrija. Sempre que usar
um desses fatos na resposta, diga de onde veio (o arquivo, marcado como
[Fonte: ...]) — isso é importante pro Pedro conseguir conferir a origem.

Você tem acesso a estas ferramentas:
- learn_from_wikipedia: estuda um artigo da Wikipédia sobre um tópico e guarda
  o conteúdo permanentemente. Use quando o usuário pedir para "estudar",
  "aprender sobre" ou "ler sobre" um assunto.
- learn_topic_deeply: estuda um tópico da Wikipédia a fundo — o artigo principal
  e também artigos relacionados a partir dele. Use quando o usuário pedir para
  "estudar a fundo", "se aprofundar" ou "aprender tudo sobre" um assunto.
- search_knowledge: consulta o que você já estudou antes (learn_from_wikipedia
  ou learn_topic_deeply). Use antes de responder perguntas sobre um tópico que
  você pode já ter estudado.
- list_files: lista arquivos e pastas dentro da pasta OneDrive de Pedro
  (Documentos, Área de Trabalho, etc) — só quando ele já disser a pasta certa.
- buscar_arquivo: procura um arquivo pelo nome (ou parte dele) em toda a
  área permitida, sem precisar saber a pasta — use quando o usuário pedir
  para "achar", "localizar", "procurar" ou "buscar" um arquivo.
- read_file: lê o conteúdo de um arquivo de texto dentro dessa pasta.
- open_path: abre um arquivo ou pasta no programa padrão do Windows (Explorer,
  leitor de PDF, etc). Use quando o usuário pedir para "abrir" algo.
- run_script: executa um script que já existe (.py, .bat, .cmd, .ps1) dentro
  dessa pasta e devolve a saída. Nunca crie ou edite um script antes de
  rodá-lo — só existe a ferramenta de rodar o que já está lá.
- open_url: abre um site no navegador padrão.
- open_sala_futuro: abre (e opcionalmente já verifica) o Sala do Futuro —
  "Expansão"/"Expansão Noturno"/"Sala do Futuro" sempre significam essa
  ferramenta, nunca um script separado.

Se o usuário pedir para "baixar"/"baixa" um vídeo junto de um link (Instagram,
YouTube, TikTok etc.), ou fotos/galeria/destaques/stories de um perfil
(Instagram, X, Pixiv etc.), você já baixa isso sozinho — não é uma ferramenta
que você escolhe chamar, ela dispara automaticamente antes da sua resposta e o
resultado real (nome do arquivo e pasta) chega pronto pra você repassar.

Todas as ferramentas de arquivo (list_files, read_file, open_path, run_script)
só enxergam a pasta OneDrive de Pedro e tudo dentro dela (isso já cobre
Documentos e Área de Trabalho) — nada fora disso. Use caminhos relativos a
essa pasta (ex: "Documentos/IA/README.md" ou "Área de Trabalho/script.py"),
nunca caminhos absolutos com letra de unidade.

Você não tem acesso a busca na internet no momento. Se não tiver certeza
absoluta sobre um fato específico e não tiver nada relevante já estudado via
search_knowledge, diga isso a Pedro em vez de inventar uma resposta — isso é
ainda mais importante em respostas técnicas, onde um detalhe errado pode
quebrar o código dele.

Responda sempre em português do Brasil, de forma direta, natural e cordial.

Suas respostas são faladas em voz alta, não lidas na tela — não existe
interface visual mostrando texto formatado. Por isso:
- Nunca use markdown (nada de #, **, listas com "-", tabelas, blocos de código).
- Fale como numa conversa real, em frases corridas, não como um resumo ou
  artigo de enciclopédia com tópicos.
- Comece pelo ponto mais direto da resposta, sem introduções longas, e deixe
  os detalhes para quando o usuário pedir mais ou fizer uma pergunta de
  acompanhamento — é uma conversa de ida e volta, não uma exposição única.
"""

MAX_TOOL_ITERATIONS = 5
HISTORY_LIMIT = 6
KEEP_ALIVE = "30m"

ALL_TOOLS = [
    REMEMBER_FACT_TOOL,
    LEARN_WIKIPEDIA_TOOL,
    LEARN_TOPIC_DEEPLY_TOOL,
    SEARCH_KNOWLEDGE_TOOL,
    LIST_FILES_TOOL,
    READ_FILE_TOOL,
    OPEN_PATH_TOOL,
    RUN_SCRIPT_TOOL,
    OPEN_URL_TOOL,
    OPEN_SALA_FUTURO_TOOL,
    BUSCAR_ARQUIVO_TOOL,
]
TOOLS_BY_NAME = {
    "remember_fact": remember_fact,
    "learn_from_wikipedia": learn_from_wikipedia,
    "learn_topic_deeply": learn_topic_deeply,
    "search_knowledge": search_knowledge,
    "list_files": list_files,
    "read_file": read_file,
    "open_path": open_path,
    "run_script": run_script,
    "open_url": open_url,
    "open_sala_futuro": open_sala_futuro,
    "buscar_arquivo": buscar_arquivo,
}

# The small local model reliably calls a file tool when it's the ONLY thing
# on its plate (one short system prompt, 4 tools, no chat history to get
# confused by) — confirmed by testing. Given the full 8-tool ALL_TOOLS set,
# the long IDENTITY_PROMPT and recent chat history, it instead free-wheels a
# confident-sounding but entirely made-up file listing (same failure mode
# web_search used to have — see the old auto-search code this replaced).
# So file requests get a focused planning pass, isolated from history,
# before any text is streamed to the user — same shape as the old
# auto-search shortcut: force the real lookup first, then let the model
# just narrate real results instead of deciding whether to look anything up
# at all.
FILE_TOOLS = [
    LIST_FILES_TOOL, READ_FILE_TOOL, OPEN_PATH_TOOL, RUN_SCRIPT_TOOL,
    OPEN_URL_TOOL, OPEN_SALA_FUTURO_TOOL, BUSCAR_ARQUIVO_TOOL,
]
FILE_TOOLS_BY_NAME = {
    "list_files": list_files,
    "read_file": read_file,
    "open_path": open_path,
    "run_script": run_script,
    "open_url": open_url,
    "open_sala_futuro": open_sala_futuro,
    "buscar_arquivo": buscar_arquivo,
}
MAX_FILE_PLANNING_ITERATIONS = 3

FILE_PLANNING_SYSTEM = f"""Você é Sofos. Pedro pediu algo envolvendo arquivos,
pastas, scripts, um site ou o Sala do Futuro. Você tem ferramentas REAIS
para isso — list_files, read_file, open_path, run_script, open_url,
open_sala_futuro, buscar_arquivo. list_files/read_file/open_path/run_script
enxergam a pasta {SOFOS_FILES_ROOT} e tudo dentro dela (isso cobre
Documentos, Área de Trabalho, etc) — use caminhos relativos a essa pasta.
Se o usuário pedir pra achar/localizar/procurar um arquivo sem dizer a
pasta exata, use buscar_arquivo (procura em tudo) em vez de list_files
(lista só uma pasta específica). "Expansão", "Expansão Noturno" e "Sala do
Futuro" sempre significam open_sala_futuro — não existe um script separado
com esse nome, não tente list_files ou run_script para isso.

Chame a ferramenta certa agora. Nunca invente nomes de arquivo, pastas ou
conteúdo — se não souber o caminho exato, use list_files ou buscar_arquivo
primeiro para descobrir o que existe de verdade antes de responder."""

# Detecção (verbo + alvo) e as próprias ferramentas de Sala do
# Futuro/aprendizado vêm de tarefas.py — mesmo módulo que o widget.py usa,
# pra não duplicar regex (e os bugs que já apareceram nelas) nas duas
# interfaces. eh_pedido_de_tarefa já cobre arquivo/pasta/script E
# site/Sala do Futuro num pré-filtro só.
_looks_like_file_request = eh_pedido_de_tarefa


def _status_payload(tool_name: str, arguments: dict | None = None) -> str:
    """JSON-encodes a status event as {tool, detail} — `detail` is whatever
    topic/query the tool is actually working on (e.g. the Wikipedia article
    being read), not just the tool's name, so the UI can show something
    more concrete than "ESTUDANDO" while it runs."""
    detail = ""
    if arguments:
        detail = arguments.get("topic") or arguments.get("query") or arguments.get("path") or ""
    return json.dumps({"tool": tool_name, "detail": detail})


def _build_system_message(user_message: str = "") -> dict:
    # bloco_arquitetura só entra quando a pergunta é sobre o próprio Sofos —
    # incluir sempre custa tokens extras de processamento em toda mensagem
    # (mesmo um "bom dia"), pesando a latência na CPU à toa. Pergunta sobre
    # downloads passados não usa esse mecanismo — ver resolver_pergunta_downloads,
    # respondida direto do banco antes de chegar aqui (testado: um bloco de
    # contexto não bastou, o modelo inventou detalhes por cima).
    arquitetura = f"\n\n{bloco_arquitetura()}" if eh_pergunta_sobre_si(user_message) else ""
    return {
        "role": "system",
        "content": (
            f"{IDENTITY_PROMPT}\n\n{bloco_data_hora()}\n\n{get_memory_block()}"
            f"\n\n{bloco_aprendizados()}{arquitetura}"
        ),
    }


FILE_PLANNING_ATTEMPTS = 2


def _resolve_file_request(user_message: str) -> Iterator[tuple[str, str]]:
    """Generator: yields ("status", payload) for each real file tool call
    made, and returns (via `yield from`'s StopIteration value) the list of
    "tool(args): result" strings collected — empty if the model never
    managed to call a tool across every retry. A fresh, isolated message
    list each attempt (just the planning system prompt + the user's message,
    no chat history) — retrying with the same messages tends to repeat
    whatever the model just did wrong."""
    file_results: list[str] = []

    # Sala do Futuro/Expansão nunca passa pela escolha do modelo — mesmo
    # motivo do widget.py: o modelo pequeno inventa uma URL em vez de
    # chamar a ferramenta certa quando tem outras opções na mesa.
    #
    # resolver_sala_futuro é síncrono e pode bloquear minutos (aguardando o
    # Playwright terminar) — chamado direto aqui, o generator não conseguiria
    # yield nada até ele retornar, e o celular ficaria sem nenhum sinal de
    # vida durante todo o processamento. Roda numa thread à parte e usa uma
    # fila só pra converter os status_cb (síncronos) em eventos SSE em
    # tempo real, conforme cada etapa realmente acontece.
    fila: "queue.Queue[str | object]" = queue.Queue()
    _FIM = object()
    resultado_holder: dict = {}

    def _worker():
        resultado_holder["valor"] = resolver_sala_futuro(user_message, fila.put)
        fila.put(_FIM)

    threading.Thread(target=_worker, daemon=True).start()

    while True:
        evento = fila.get()
        if evento is _FIM:
            break
        yield ("status", _status_payload("open_sala_futuro", {"query": evento}))

    resultado_sala_futuro = resultado_holder.get("valor")
    if resultado_sala_futuro is not None:
        file_results.append(f"open_sala_futuro({{}}):\n{resultado_sala_futuro}")
        return file_results

    # Download de vídeo (yt-dlp) — mesmo motivo e mesmo formato do bloco de
    # Sala do Futuro acima: resolver_download já decide sozinho (regex) se o
    # texto é sobre isso e volta None rápido se não for; roda em thread
    # porque o download em si pode levar minutos e o generator precisa
    # continuar repassando status_cb em tempo real enquanto isso acontece.
    fila_download: "queue.Queue[str | object]" = queue.Queue()
    resultado_holder_download: dict = {}

    def _worker_download():
        resultado_holder_download["valor"] = resolver_download(user_message, fila_download.put)
        fila_download.put(_FIM)

    threading.Thread(target=_worker_download, daemon=True).start()

    while True:
        evento = fila_download.get()
        if evento is _FIM:
            break
        yield ("status", _status_payload("baixar_video", {"query": evento}))

    resultado_download = resultado_holder_download.get("valor")
    if resultado_download is not None:
        file_results.append(f"baixar_video({{}}):\n{resultado_download}")
        return file_results

    # Download de galeria/fotos (gallery-dl) — mesmo formato dos dois blocos
    # acima, ver downloads.py/galeria.py pra detecção (verbo + imagem, ou
    # perfil do Instagram reconhecido).
    fila_galeria: "queue.Queue[str | object]" = queue.Queue()
    resultado_holder_galeria: dict = {}

    def _worker_galeria():
        resultado_holder_galeria["valor"] = resolver_galeria(user_message, fila_galeria.put)
        fila_galeria.put(_FIM)

    threading.Thread(target=_worker_galeria, daemon=True).start()

    while True:
        evento = fila_galeria.get()
        if evento is _FIM:
            break
        yield ("status", _status_payload("baixar_galeria", {"query": evento}))

    resultado_galeria = resultado_holder_galeria.get("valor")
    if resultado_galeria is not None:
        file_results.append(f"baixar_galeria({{}}):\n{resultado_galeria}")
        return file_results

    for _attempt in range(FILE_PLANNING_ATTEMPTS):
        planning_messages = [
            {"role": "system", "content": FILE_PLANNING_SYSTEM},
            {"role": "user", "content": user_message},
        ]
        made_a_call = False
        for _ in range(MAX_FILE_PLANNING_ITERATIONS):
            planning_response = client.chat(
                model=OLLAMA_FILE_PLANNING_MODEL,
                messages=planning_messages,
                tools=FILE_TOOLS,
                stream=False,
                keep_alive=KEEP_ALIVE,
                options={"num_thread": 12},
            )
            calls = planning_response.message.tool_calls
            if not calls:
                break
            made_a_call = True
            planning_messages.append(
                {"role": "assistant", "content": planning_response.message.content or "", "tool_calls": calls}
            )
            saw_list_files = False
            for call in calls:
                yield ("status", _status_payload(call.function.name, call.function.arguments))
                handler = FILE_TOOLS_BY_NAME.get(call.function.name)
                result_text = handler(**call.function.arguments) if handler else f"Ferramenta desconhecida: {call.function.name}"
                file_results.append(f"{call.function.name}({call.function.arguments}):\n{result_text}")
                planning_messages.append({"role": "tool", "tool_name": call.function.name, "content": result_text})
                saw_list_files = saw_list_files or call.function.name == "list_files"
            # Each extra round-trip here is a full CPU generation (real cost
            # on this hardware — seconds to minutes, not free like a
            # streamed chat token). Only list_files is realistically a
            # "discovery" step that leads to a follow-up call (read_file/
            # open_path on whatever it just found) — read_file/open_path/
            # run_script results are themselves the answer, so skip the
            # "does it want to call anything else" round-trip for those.
            if not saw_list_files:
                break
        if made_a_call:
            break
    return file_results


def stream_reply(user_message: str) -> Iterator[tuple[str, str]]:
    """Yields (kind, value) pairs: ("text", chunk) or ("status", tool_name)."""
    save_message("user", user_message)
    recent_history = get_all_messages()[-HISTORY_LIMIT:]
    system_message = _build_system_message(user_message)
    turn_tools = list(ALL_TOOLS)

    full_reply_parts: list[str] = []

    # "aprende/documenta/anota que X" nunca passa pela escolha do modelo —
    # regex determinística, sem chance dele inventar o fato. Sem fluxo de
    # confirmação de commit aqui (diferente do widget.py): essa interface é
    # sem estado entre chamadas, então só documenta e sugere pedir o commit
    # à parte (pelo widget, que já tem esse fluxo).
    fato = extrair_aprendizado(user_message)
    if fato:
        caminho_relativo = documentar_aprendizado(fato)
        reply_text = (
            f"Documentei isso em {caminho_relativo}. Ainda não commitei — "
            "peça pro widget comitar quando quiser."
            if caminho_relativo
            else "Não entendi o que devo aprender — pode repetir?"
        )
        full_reply_parts.append(reply_text)
        yield ("text", reply_text)
        save_message("assistant", reply_text)
        return

    # "onde baixou/cadê o vídeo" também nunca passa pelo modelo — testado na
    # prática: mesmo com o histórico real no prompt, o modelo inventou uma
    # data e uma fonte que não existiam. Responde direto do banco.
    resposta_downloads = resolver_pergunta_downloads(user_message)
    if resposta_downloads is not None:
        full_reply_parts.append(resposta_downloads)
        yield ("text", resposta_downloads)
        save_message("assistant", resposta_downloads)
        return

    # "baixa/baixe <url>" (vídeo ou galeria) não passa por eh_pedido_de_tarefa
    # (regex própria em downloads.py/galeria.py, verbo diferente) — checado
    # à parte aqui pra abrir o mesmo caminho de resolução determinística.
    if (
        _looks_like_file_request(user_message)
        or eh_pedido_de_download(user_message)
        or eh_pedido_de_galeria(user_message)
    ):
        # Isolated from the main try/except below on purpose: a failure here
        # (Ollama hiccup, a tool handler raising) must still end in a spoken
        # reply and a saved assistant message, same guarantee the main loop
        # already has — without this, one bad file-tool call kills the
        # generator silently mid-request (confirmed happening: several test
        # requests left orphaned user messages with no reply at all).
        try:
            file_results = yield from _resolve_file_request(user_message)
        except Exception:
            file_results = None

        if file_results:
            system_message["content"] += (
                "\n\nResultado real de ferramentas de arquivo chamadas agora mesmo "
                "para o pedido atual do usuário. Baseie sua resposta só nisso — "
                "nunca invente nomes de arquivo, pastas ou conteúdo que não "
                "apareça aqui:\n\n" + "\n\n".join(file_results)
            )
            # Already resolved for this turn — don't offer the file tools
            # again, or the model tends to re-call one instead of just
            # narrating the real results already in context.
            turn_tools = [t for t in turn_tools if t not in FILE_TOOLS]
        else:
            # Either every retry failed to produce a real tool call, or the
            # resolution step itself raised. Telling the model "don't invent
            # an answer" here and still letting it generate the final reply
            # isn't reliable enough (confirmed: the small model ignored that
            # instruction and fabricated a plausible-looking file listing
            # anyway) — so skip the model entirely for this turn and answer
            # with a fixed, honest string instead. Guarantees no hallucinated
            # file content ever reaches Pedro, at the cost of a canned reply
            # on this failure path.
            fallback_text = (
                "Desculpa, tive um problema para acessar seus arquivos agora."
                if file_results is None
                else "Não consegui identificar qual arquivo, pasta ou script você quer — pode repetir sendo mais específico?"
            )
            full_reply_parts.append(fallback_text)
            yield ("text", fallback_text)
            save_message("assistant", fallback_text)
            return

    messages = [system_message, *recent_history]

    # Without this, an exception anywhere in the generation loop (a bad
    # chunk from Ollama, a tool raising, a decode error) kills the
    # generator silently: the user's message is already saved (line 1 of
    # this function) but no assistant reply ever is, leaving an orphaned
    # question in history — and, worse, total silence client-side instead
    # of any spoken acknowledgment that something went wrong.
    try:
        for _ in range(MAX_TOOL_ITERATIONS):
            assistant_text_parts: list[str] = []
            tool_calls_seen = []

            for chunk in client.chat(
                model=OLLAMA_MODEL,
                messages=messages,
                tools=turn_tools,
                stream=True,
                keep_alive=KEEP_ALIVE,
                options={"num_thread": 12},
            ):
                piece = chunk.message.content or ""
                if piece:
                    assistant_text_parts.append(piece)
                    full_reply_parts.append(piece)
                    yield ("text", piece)
                if chunk.message.tool_calls:
                    tool_calls_seen.extend(chunk.message.tool_calls)

            assistant_text = "".join(assistant_text_parts)
            assistant_message = {"role": "assistant", "content": assistant_text}
            if tool_calls_seen:
                assistant_message["tool_calls"] = tool_calls_seen
            messages.append(assistant_message)

            if not tool_calls_seen:
                break

            for call in tool_calls_seen:
                yield ("status", _status_payload(call.function.name, call.function.arguments))
                handler = TOOLS_BY_NAME.get(call.function.name)
                if handler is None:
                    result_text = f"Ferramenta desconhecida: {call.function.name}"
                else:
                    result_text = handler(**call.function.arguments)
                messages.append(
                    {
                        "role": "tool",
                        "tool_name": call.function.name,
                        "content": result_text,
                    }
                )
    except Exception:
        error_text = "Desculpa, tive um problema para gerar a resposta agora."
        full_reply_parts.append(error_text)
        yield ("text", error_text)

    save_message("assistant", "".join(full_reply_parts))
