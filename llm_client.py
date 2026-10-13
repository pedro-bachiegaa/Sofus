import json
import queue
import threading
from typing import Iterator

import ollama

import groq_client
import permissions
import reference_resolver
import rotina
import tools_registry
from agenda import (
    eh_pedido_de_agenda_hoje,
    eh_pedido_de_compromisso_em_dia,
    eh_pedido_de_proximo_compromisso,
    resolver_agenda_hoje,
    resolver_compromisso_em_dia,
    resolver_proximo_compromisso,
)
from alarme import (
    desarmar as desarmar_alarme_saida,
    resolver_armar_alarme,
    resolver_desarmar_alarme,
    resolver_historico_alarme,
)
from arduino import resolver_pergunta_sensor
from matematica import resolver_pedido_matematica
from banco import resolver_pergunta_dados
from config import GROQ_API_KEY, OLLAMA_FILE_PLANNING_MODEL, OLLAMA_HOST, OLLAMA_MODEL, SOFOS_FILES_ROOT
from consciencia import bloco_arquitetura, eh_pergunta_sobre_si
from db import get_all_messages, save_message
from downloads import eh_pedido_de_download, resolver_download
from financas import (
    eh_pedido_de_registrar_gasto,
    eh_pedido_de_resumo_financeiro,
    resolver_registrar_gasto,
    resolver_resumo_financeiro,
)
from galeria import eh_pedido_de_galeria, resolver_galeria
from historico import resolver_pergunta_downloads
from knowledge import buscar_conhecimento_relevante, ensinar_conhecimento, extrair_ensinamento
from lembretes import (
    eh_pedido_de_lembrete,
    eh_pedido_de_listar_lembretes,
    resolver_lembrete,
    resolver_listar_lembretes,
)
from memory import get_memory_block
from personality import talvez_saudacao_de_retorno
from tarefas import (
    bloco_aprendizados,
    bloco_data_hora,
    criar_login,
    documentar_aprendizado,
    eh_pedido_de_sala_futuro,
    eh_pedido_de_tarefa,
    extrair_aprendizado,
    extrair_criacao_login,
    resolver_sala_futuro,
)
from transporte import (
    eh_pedido_de_estacao_casa,
    resolver_pedido_de_estacao_casa,
    resolver_pedido_de_rota,
)
from vingadores import (
    eh_pedido_de_marcar_assistido,
    eh_pedido_de_proximo_assistir,
    eh_pedido_de_quantos_faltam,
    eh_pedido_de_ultimo_assistido,
    extrair_numero_episodio,
    extrair_titulo_para_marcar,
    marcar_assistido,
    marcar_episodio_assistido,
    proximo_a_assistir,
    quantos_faltam,
    ultimo_assistido,
)
from clima import eh_pedido_de_previsao_tempo, resolver_previsao_tempo
import onibus
import onibus_aviso
from tasks import (
    eh_pedido_de_cancelar_task,
    eh_pedido_de_criar_task,
    eh_pedido_de_criar_task_evento,
    eh_pedido_de_evento_usuario,
    eh_pedido_de_lembrete_diario,
    eh_pedido_de_listar_tasks,
    interpretar_evento_usuario,
    resolver_cancelar_task,
    resolver_criar_task,
    resolver_criar_task_evento,
    resolver_evento_usuario,
    resolver_lembrete_diario,
    resolver_listar_tasks,
)
import tarefas_chat
from tarefas_pessoais import (
    eh_pedido_de_adicionar_tarefa,
    eh_pedido_de_concluir_tarefa,
    eh_pedido_de_listar_tarefas,
    resolver_adicionar_tarefa,
    resolver_concluir_tarefa,
    resolver_listar_tarefas,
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
aprendeu" como verdadeiros, a menos que o usuário os corrija.

Regra estrita sobre citação de fonte: SÓ escreva "[Fonte: ...]" quando for
copiar EXATAMENTE o texto entre colchetes que já apareceu no seu contexto
(ex: "[Fonte: aprendizados/algum-arquivo.md, no disco local do Pedro]") —
nunca invente um nome de arquivo, nunca copie esse formato pra um assunto
que não veio de um bloco "[Fonte: ...]" real que você recebeu. Se a
pergunta não tem nenhum fato marcado com "[Fonte: ...]" no seu contexto
que responda ela, NÃO cite fonte nenhuma — e se você não tem certeza
absoluta da resposta (ex: perguntas sobre o mundo em geral, lançamentos
recentes, notícias), diga que não sabe ou que não tem essa informação, em
vez de responder algo plausível sem embasamento real.

Você tem acesso a estas ferramentas:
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
absoluta sobre um fato específico, diga isso a Pedro em vez de inventar uma
resposta — isso é ainda mais importante em respostas técnicas, onde um
detalhe errado pode quebrar o código dele.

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

HISTORY_LIMIT = 6
KEEP_ALIVE = "30m"

# The small local model reliably calls a file tool when it's the ONLY thing
# on its plate (one short system prompt, 4 tools, no chat history to get
# confused by) — confirmed by testing. Given the long IDENTITY_PROMPT and
# recent chat history of the main conversational call, it instead
# free-wheels a confident-sounding but entirely made-up file listing (same
# failure mode web_search used to have — see the old auto-search code this
# replaced).
# So file requests get a focused planning pass, isolated from history,
# before any text is streamed to the user — same shape as the old
# auto-search shortcut: force the real lookup first, then let the model
# just narrate real results instead of deciding whether to look anything up
# at all.
MAX_FILE_PLANNING_ITERATIONS = 3

FILE_PLANNING_SYSTEM = f"""Você é Sofos. Pedro pediu algo envolvendo arquivos,
pastas, scripts, um site, e-mail, um jogo (Steam/Epic) ou o Sala do Futuro.
Você tem ferramentas REAIS para isso — list_files, read_file, open_path,
run_script, open_url, open_sala_futuro, buscar_arquivo, enviar_arquivo_email,
abrir_jogo_steam, abrir_jogo_epic. list_files/read_file/open_path/run_script
enxergam a pasta {SOFOS_FILES_ROOT} e tudo dentro dela (isso cobre
Documentos, Área de Trabalho, etc) — use caminhos relativos a essa pasta.
Se o usuário pedir pra achar/localizar/procurar um arquivo sem dizer a
pasta exata, use buscar_arquivo (procura em tudo) em vez de list_files
(lista só uma pasta específica). Se pedir pra mandar/enviar um arquivo por
e-mail, use enviar_arquivo_email — se não souber o caminho exato, chame
buscar_arquivo primeiro pra achar, e só depois enviar_arquivo_email com o
caminho encontrado. Se pedir pra baixar/instalar/abrir um jogo "na Steam"
ou "na Epic", use abrir_jogo_steam ou abrir_jogo_epic com o nome do jogo —
essas ferramentas só abrem a página certa, nunca compram nada sozinhas.
"Expansão", "Expansão Noturno" e "Sala do Futuro" sempre significam
open_sala_futuro — não existe um script separado com esse nome, não tente
list_files ou run_script para isso.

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

    # Referência contextual determinística ("abre ele", "abra isso", "abra
    # o último") — mesmo curto-circuito do widget.py, resolvida pelo
    # Context Manager ANTES do modelo de planejamento tentar adivinhar um
    # caminho. "Abra o certificado" (nome explícito) segue pro fluxo
    # normal abaixo; sem contexto compatível/válido também cai pro fluxo
    # normal, nunca executa em cima de um chute (ver reference_resolver.py).
    if reference_resolver.detectar_pedido_abrir_referencia(user_message):
        item = reference_resolver.resolver_referencia(["file", "folder"])
        if item is not None:
            caminho = item.data.get("path") or item.resource_id
            yield ("status", _status_payload("open_path", {"path": caminho}))
            resultado = tools_registry.executar_ferramenta("open_path", {"path": caminho})
            file_results.append(f"open_path({{'path': '{caminho}'}}):\n{resultado}")
            return file_results

    for _attempt in range(FILE_PLANNING_ATTEMPTS):
        planning_messages = [
            {"role": "system", "content": FILE_PLANNING_SYSTEM},
            {"role": "user", "content": user_message},
        ]
        made_a_call = False
        # dict, não lista: se a MESMA ferramenta for chamada de novo nessa
        # tentativa (ex: buscar_arquivo com um termo mais específico
        # primeiro, sem achar nada, e um termo mais genérico logo depois,
        # achando) só a última sobrescreve — visto ao vivo mostrando as
        # duas juntas, parecendo uma resposta contraditória ("não
        # encontrei" bem antes de "encontrei 1 arquivo(s)") quando só a
        # mais recente importa pro usuário. dict preserva a posição da
        # primeira aparição, só troca o valor (mesma ideia em widget.py
        # _resolver_tarefa).
        resultados_por_ferramenta: dict[str, str] = {}
        for _ in range(MAX_FILE_PLANNING_ITERATIONS):
            planning_response = client.chat(
                model=OLLAMA_FILE_PLANNING_MODEL,
                messages=planning_messages,
                tools=tools_registry.SCHEMAS_PLANEJADOR_LOCAL,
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
            saw_discovery_call = False
            for call in calls:
                nome = call.function.name
                args = call.function.arguments
                yield ("status", _status_payload(nome, args))
                # tools_registry decide sozinho se a ferramenta passa pelo
                # Permission Manager antes de rodar (ver tools_registry.py) —
                # mesmo despachante que o widget.py usa.
                result_text = tools_registry.executar_ferramenta(nome, args)
                resultados_por_ferramenta[nome] = f"{nome}({args}):\n{result_text}"
                planning_messages.append({"role": "tool", "tool_name": nome, "content": result_text})
                saw_discovery_call = saw_discovery_call or nome in ("list_files", "buscar_arquivo")
            # Each extra round-trip here is a full CPU generation (real cost
            # on this hardware — seconds to minutes, not free like a
            # streamed chat token). list_files/buscar_arquivo are the only
            # realistic "discovery" steps that lead to a follow-up call
            # (read_file/open_path/enviar_arquivo_email on whatever they
            # just found) — read_file/open_path/run_script/enviar_arquivo_email
            # results are themselves the answer, so skip the "does it want
            # to call anything else" round-trip for those.
            if not saw_discovery_call:
                break
        if made_a_call:
            file_results.extend(resultados_por_ferramenta.values())
            break
    return file_results


def _notificar_onibus(titulo: str, texto: str) -> None:
    """Aviso de ônibus pedido pelo celular (onibus_aviso.py): vai pro chat
    e como push, igual aos outros avisos do servidor."""
    save_message("assistant", texto)
    try:
        from push import enviar_push  # import tardio: pywebpush só existe onde o servidor roda
        enviar_push(titulo, texto[:180])
    except Exception as e:
        print(f"[onibus] push falhou: {e}")


def stream_reply(
    user_message: str, localizacao: tuple[float, float] | None = None
) -> Iterator[tuple[str, str]]:
    """Yields (kind, value) pairs: ("text", chunk) or ("status", tool_name).
    `localizacao` (lat, lon) vem do celular só quando a pergunta parece ser
    de ônibus (ver static/mobile/main.js)."""
    yield from _stream_reply_impl(user_message, localizacao)
    # Menção de pendência de rotina (rotina.py) — só DEPOIS da resposta
    # real estar completa, nunca antes (diferente da saudação acima):
    # "responde minha pergunta primeiro, pendência depois" é pedido
    # explícito do Pedro. Ponto único, funciona igual não importa qual
    # branch abaixo respondeu de verdade — sem precisar tocar em cada
    # um dos ~30 returns internos de _stream_reply_impl.
    try:
        mencao = rotina.talvez_mencao_pendencia()
    except Exception:
        mencao = None
    if mencao:
        yield ("text", "\n\n" + mencao)
        save_message("assistant", mencao)


def _stream_reply_impl(
    user_message: str, localizacao: tuple[float, float] | None = None
) -> Iterator[tuple[str, str]]:
    save_message("user", user_message)
    recent_history = get_all_messages()[-HISTORY_LIMIT:]
    system_message = _build_system_message(user_message)

    full_reply_parts: list[str] = []

    # Saudação de "voltei depois de um tempo" (personality.py) — antes de
    # qualquer branch abaixo, pra valer independente de qual delas acaba
    # respondendo de verdade. talvez_saudacao_de_retorno() já decide
    # sozinho se o intervalo justifica (None na maior parte das mensagens,
    # numa conversa contínua) — não dispara em toda conexão HTTP, só
    # quando o gap desde a última interação (qualquer interface) realmente
    # justifica.
    saudacao = talvez_saudacao_de_retorno()
    if saudacao:
        full_reply_parts.append(saudacao)
        yield ("text", saudacao + "\n\n")
        save_message("assistant", saudacao)

    # Confirmação de ação pendente do Permission Manager (ver permissions.py)
    # — ex: o modelo pediu pra mandar um arquivo por e-mail, ficou esperando
    # "sim"/"não". Diferente do commit pendente (que só existe no widget.py),
    # esse estado é seguro de manter aqui: fica só em memória, um pedido por
    # vez, no processo do servidor mobile — não sobrevive a um restart, e
    # como é sempre o mesmo Pedro na única sessão, não tem risco de misturar
    # confirmação de uma pessoa com o pedido de outra.
    if permissions.tem_pendente():
        texto_lower = user_message.lower().strip()
        if texto_lower in ("sim", "s", "yes", "y", "confirma", "ok"):
            resultado = permissions.confirmar_pendente()
        elif texto_lower in ("não", "nao", "n", "no", "cancela", "cancelar"):
            resultado = permissions.cancelar_pendente()
        else:
            resultado = None
        if resultado is not None:
            full_reply_parts.append(resultado)
            yield ("text", resultado)
            save_message("assistant", resultado)
            return

    # Resposta a uma pendência de rotina em aberto (rotina.py) — "não fui",
    # "meu pai me buscou", "sim"... Checado logo depois do Permission
    # Manager (mesma prioridade: os dois são "isso é resposta a uma
    # pergunta minha?") e antes de qualquer outro despacho. Só consome a
    # mensagem se realmente bater num padrão reconhecido — texto não
    # reconhecido segue pro fluxo normal abaixo, intocado.
    try:
        if rotina.eh_resposta_a_pendencia(user_message):
            resultado_rotina = rotina.processar_resposta_pendencia(user_message)
            if resultado_rotina:
                full_reply_parts.append(resultado_rotina)
                yield ("text", resultado_rotina)
                save_message("assistant", resultado_rotina)
                return
    except Exception:
        pass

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

    # "aprende/ensina sobre X que Y" — conhecimento geral (ex: video game),
    # diferente do fato pessoal acima. Guarda na mesma base de
    # learn_from_wikipedia, sem passar pelo modelo pra não arriscar
    # distorcer o que o Pedro ensinou.
    ensinamento = extrair_ensinamento(user_message)
    if ensinamento:
        topico, conteudo = ensinamento
        reply_text = ensinar_conhecimento(topico, conteudo)
        full_reply_parts.append(reply_text)
        yield ("text", reply_text)
        save_message("assistant", reply_text)
        return

    # "cria o login de X: <conteúdo>" — cadastra pessoa nova pro Sala do
    # Futuro (RA/Dígito/Senha) direto no arquivo, sem passar pelo modelo:
    # dado sensível, não pode sair parafraseado/distorcido.
    criacao_login = extrair_criacao_login(user_message)
    if criacao_login:
        nome, conteudo = criacao_login
        reply_text = criar_login(nome, conteudo)
        full_reply_parts.append(reply_text)
        yield ("text", reply_text)
        save_message("assistant", reply_text)
        return

    # "minha(s) estação(ões) de casa é/são X (e Y)" — guarda a origem
    # padrão usada quando o Pedro pede rota sem dizer de onde está saindo.
    if eh_pedido_de_estacao_casa(user_message):
        resposta_casa = resolver_pedido_de_estacao_casa(user_message)
        if resposta_casa is not None:
            full_reply_parts.append(resposta_casa)
            yield ("text", resposta_casa)
            save_message("assistant", resposta_casa)
            return

    # "me avisa quando o Circular 4 estiver a 5 minutos" / "cancela o aviso
    # do ônibus" — antes da pergunta comum, que também bateria na frase.
    lat, lon = localizacao or (None, None)
    resposta_aviso = onibus_aviso.cancelar(user_message) or onibus_aviso.criar(
        user_message, lat, lon, notificar=_notificar_onibus
    )
    if resposta_aviso is not None:
        full_reply_parts.append(resposta_aviso)
        yield ("text", resposta_aviso)
        save_message("assistant", resposta_aviso)
        return

    # "quanto tempo pro Circular 4?" — previsão do Moovit perto de onde o
    # Pedro está (onibus.py); minutos e distância calculados em código.
    if onibus.linha_pedida(user_message) is not None:
        yield ("status", _status_payload("onibus"))
        resposta_onibus = onibus.responder_pergunta(user_message, lat, lon)
        full_reply_parts.append(resposta_onibus)
        yield ("text", resposta_onibus)
        save_message("assistant", resposta_onibus)
        return

    # "qual o caminho/rota de X para Y" — cálculo de rota de metrô/CPTM é
    # 100% em código (grafo real, transporte.py), nunca narrado pelo
    # modelo: caminho errado aqui faz o Pedro chegar atrasado de verdade.
    resposta_rota = resolver_pedido_de_rota(user_message)
    if resposta_rota is not None:
        full_reply_parts.append(resposta_rota)
        yield ("text", resposta_rota)
        save_message("assistant", resposta_rota)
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

    # Sensor de movimento (Arduino) — mesmo motivo do bloco de downloads
    # acima: estado de sensor em tempo real nunca passa pelo modelo.
    resposta_sensor = resolver_pergunta_sensor(user_message)
    if resposta_sensor is not None:
        full_reply_parts.append(resposta_sensor)
        yield ("text", resposta_sensor)
        save_message("assistant", resposta_sensor)
        return

    # Armar/desarmar o alarme de saída (alarme.py) — determinístico, mesmo
    # motivo dos blocos acima.
    resposta_armar_alarme = resolver_armar_alarme(user_message)
    if resposta_armar_alarme is not None:
        full_reply_parts.append(resposta_armar_alarme)
        yield ("text", resposta_armar_alarme)
        save_message("assistant", resposta_armar_alarme)
        return
    resposta_desarmar_alarme = resolver_desarmar_alarme(user_message)
    if resposta_desarmar_alarme is not None:
        full_reply_parts.append(resposta_desarmar_alarme)
        yield ("text", resposta_desarmar_alarme)
        save_message("assistant", resposta_desarmar_alarme)
        return

    # Histórico de disparos do alarme (alarme.py) — mesmo motivo dos
    # blocos acima, sem passar pelo modelo.
    resposta_historico_alarme = resolver_historico_alarme(user_message)
    if resposta_historico_alarme is not None:
        full_reply_parts.append(resposta_historico_alarme)
        yield ("text", resposta_historico_alarme)
        save_message("assistant", resposta_historico_alarme)
        return

    # Resolver problema de matemática pela câmera (matematica.py) —
    # operação lenta (foto + modelo de visão), mas stream_reply já roda
    # inteira fora da UI (rota /api/chat), então não trava nada bloquear
    # aqui até o resultado sair.
    resposta_matematica = resolver_pedido_matematica(user_message)
    if resposta_matematica is not None:
        full_reply_parts.append(resposta_matematica)
        yield ("text", resposta_matematica)
        save_message("assistant", resposta_matematica)
        return

    # Lembretes, finanças (Nexo) e Doomsday (MCU) — mesmos detectores/
    # resolvers determinísticos do widget.py (lembretes.py/financas.py/
    # vingadores.py), replicados aqui porque essa função é o caminho
    # separado que atende o /api/chat do celular. Sem isso, um pedido
    # feito pelo mobile caía direto no Ollama, que INVENTAVA ter marcado
    # um episódio/criado um lembrete/registrado um gasto sem fazer nada de
    # verdade (visto ao vivo: "Marca o episódio 11..." pelo celular
    # respondeu que tinha marcado "no Sala do Futuro", um recurso nem
    # relacionado, e nada foi gravado).
    # Gerenciador de tarefas pelo chat (tarefas_chat.py) — antes do
    # lembrete comum ("me lembra dessa tarefa amanhã às 9h" é lembrete DA
    # tarefa) e antes da lista antiga, que pegaria "coloca essa tarefa como
    # prioridade alta" como "adicionar". Criar com data/cancelar por número
    # continuam no tasks.py (o próprio eh_pedido_ deixa passar).
    if tarefas_chat.eh_pedido_de_gerenciar_tarefa(user_message):
        try:
            resposta_tarefa = tarefas_chat.resolver_pedido(user_message)
        except permissions.PrecisaConfirmacao as exc:
            resposta_tarefa = exc.mensagem
        full_reply_parts.append(resposta_tarefa)
        yield ("text", resposta_tarefa)
        save_message("assistant", resposta_tarefa)
        return

    # Tarefa por EVENTO (tasks.py) checada ANTES do lembrete comum: "amanhã
    # quando eu chegar em casa, me lembre de X" também tem "amanhã" +
    # "lembre" e seria engolida pelo lembrete comum (interpretaria "amanhã
    # às 9h" e perderia o gatilho de evento) se checado depois dele.
    if eh_pedido_de_criar_task_evento(user_message):
        resposta_task = resolver_criar_task_evento(user_message, source="mobile")
        full_reply_parts.append(resposta_task)
        yield ("text", resposta_task)
        save_message("assistant", resposta_task)
        return

    # "Me lembre DE X" sem nenhuma data/hora vira tarefa recorrente diária
    # (ver tasks.py) — "lembra QUE X" (fato pra memória) continua de fora
    # de propósito, o próprio parser já se protege pra isso.
    if eh_pedido_de_lembrete_diario(user_message):
        resposta_diario = resolver_lembrete_diario(user_message, source="mobile")
        full_reply_parts.append(resposta_diario)
        yield ("text", resposta_diario)
        save_message("assistant", resposta_diario)
        return

    if eh_pedido_de_lembrete(user_message):
        resposta_lembrete = resolver_lembrete(user_message)
        full_reply_parts.append(resposta_lembrete)
        yield ("text", resposta_lembrete)
        save_message("assistant", resposta_lembrete)
        return

    if eh_pedido_de_listar_lembretes(user_message):
        resposta_listar_lembretes = resolver_listar_lembretes()
        full_reply_parts.append(resposta_listar_lembretes)
        yield ("text", resposta_listar_lembretes)
        save_message("assistant", resposta_listar_lembretes)
        return

    if eh_pedido_de_registrar_gasto(user_message):
        resposta_gasto = resolver_registrar_gasto(user_message)
        full_reply_parts.append(resposta_gasto)
        yield ("text", resposta_gasto)
        save_message("assistant", resposta_gasto)
        return

    if eh_pedido_de_resumo_financeiro(user_message):
        resposta_financeiro = resolver_resumo_financeiro(user_message)
        full_reply_parts.append(resposta_financeiro)
        yield ("text", resposta_financeiro)
        save_message("assistant", resposta_financeiro)
        return

    if eh_pedido_de_marcar_assistido(user_message):
        titulo_mcu = extrair_titulo_para_marcar(user_message)
        numero_ep_mcu = extrair_numero_episodio(user_message)
        resposta_mcu = (
            marcar_episodio_assistido(titulo_mcu, numero_ep_mcu)
            if numero_ep_mcu is not None
            else marcar_assistido(titulo_mcu)
        )
        full_reply_parts.append(resposta_mcu)
        yield ("text", resposta_mcu)
        save_message("assistant", resposta_mcu)
        return

    if eh_pedido_de_ultimo_assistido(user_message):
        resposta_mcu = ultimo_assistido()
        full_reply_parts.append(resposta_mcu)
        yield ("text", resposta_mcu)
        save_message("assistant", resposta_mcu)
        return

    if eh_pedido_de_proximo_assistir(user_message):
        resposta_mcu = proximo_a_assistir()
        full_reply_parts.append(resposta_mcu)
        yield ("text", resposta_mcu)
        save_message("assistant", resposta_mcu)
        return

    if eh_pedido_de_quantos_faltam(user_message):
        resposta_mcu = quantos_faltam()
        full_reply_parts.append(resposta_mcu)
        yield ("text", resposta_mcu)
        save_message("assistant", resposta_mcu)
        return

    if eh_pedido_de_proximo_compromisso(user_message):
        resposta_agenda = resolver_proximo_compromisso()
        full_reply_parts.append(resposta_agenda)
        yield ("text", resposta_agenda)
        save_message("assistant", resposta_agenda)
        return

    if eh_pedido_de_compromisso_em_dia(user_message):
        resposta_agenda = resolver_compromisso_em_dia(user_message)
        full_reply_parts.append(resposta_agenda)
        yield ("text", resposta_agenda)
        save_message("assistant", resposta_agenda)
        return

    if eh_pedido_de_agenda_hoje(user_message):
        resposta_agenda = resolver_agenda_hoje()
        full_reply_parts.append(resposta_agenda)
        yield ("text", resposta_agenda)
        save_message("assistant", resposta_agenda)
        return

    # Task Manager (tasks.py) — tarefa COM prazo/recorrência, checado
    # ANTES de tarefas_pessoais (lista sem prazo): "adiciona uma tarefa de
    # X amanhã às 19h" bate no verbo+substantivo das duas, mas só aqui a
    # data é entendida — se tarefas_pessoais checasse primeiro, o prazo
    # seria descartado silenciosamente. (Tarefa por EVENTO já foi checada
    # mais acima, antes do lembrete comum.)
    if eh_pedido_de_criar_task(user_message):
        resposta_task = resolver_criar_task(user_message, source="mobile")
        full_reply_parts.append(resposta_task)
        yield ("text", resposta_task)
        save_message("assistant", resposta_task)
        return

    if eh_pedido_de_listar_tasks(user_message):
        resposta_task = resolver_listar_tasks()
        full_reply_parts.append(resposta_task)
        yield ("text", resposta_task)
        save_message("assistant", resposta_task)
        return

    if eh_pedido_de_cancelar_task(user_message):
        resposta_task = resolver_cancelar_task(user_message)
        full_reply_parts.append(resposta_task)
        yield ("text", resposta_task)
        save_message("assistant", resposta_task)
        return

    # "Cheguei"/"saí de X" — dispara tarefa(s) por evento esperando esse
    # gatilho (ver tasks.resolver_evento_usuario). Sempre devolve alguma
    # frase quando o gatilho bate (mesmo sem tarefa pendente), então pode
    # interceptar e retornar sem medo de deixar o mobile mudo.
    if eh_pedido_de_evento_usuario(user_message):
        # "Cheguei" também desarma o alarme de saída (alarme.py) como
        # efeito colateral silencioso — mesmo motivo do comentário
        # equivalente em widget.py's _executar_evento_usuario.
        evento = interpretar_evento_usuario(user_message)
        if evento is not None and evento[0] == "chegada":
            desarmar_alarme_saida()
        resposta_evento = resolver_evento_usuario(user_message)
        full_reply_parts.append(resposta_evento)
        yield ("text", resposta_evento)
        save_message("assistant", resposta_evento)
        return

    if eh_pedido_de_adicionar_tarefa(user_message):
        resposta_tarefa = resolver_adicionar_tarefa(user_message)
        full_reply_parts.append(resposta_tarefa)
        yield ("text", resposta_tarefa)
        save_message("assistant", resposta_tarefa)
        return

    if eh_pedido_de_concluir_tarefa(user_message):
        resposta_tarefa = resolver_concluir_tarefa(user_message)
        full_reply_parts.append(resposta_tarefa)
        yield ("text", resposta_tarefa)
        save_message("assistant", resposta_tarefa)
        return

    if eh_pedido_de_listar_tarefas(user_message):
        resposta_tarefa = resolver_listar_tarefas()
        full_reply_parts.append(resposta_tarefa)
        yield ("text", resposta_tarefa)
        save_message("assistant", resposta_tarefa)
        return

    if eh_pedido_de_previsao_tempo(user_message):
        resposta_clima = resolver_previsao_tempo()
        full_reply_parts.append(resposta_clima)
        yield ("text", resposta_clima)
        save_message("assistant", resposta_clima)
        return

    # Pergunta analítica sobre os próprios dados do Sofos ("quantas
    # mensagens eu mandei", "quantas vezes o login falhou") — banco.py
    # traduz pra SQL e roda, resultado formatado por código (mesma lição
    # dos blocos acima: nunca deixa o modelo "narrar" um número real).
    resposta_dados = resolver_pergunta_dados(user_message)
    if resposta_dados is not None:
        full_reply_parts.append(resposta_dados)
        yield ("text", resposta_dados)
        save_message("assistant", resposta_dados)
        return

    # "baixa/baixe <url>" (vídeo ou galeria) não passa por eh_pedido_de_tarefa
    # (regex própria em downloads.py/galeria.py, verbo diferente) — checado
    # à parte aqui pra abrir o mesmo caminho de resolução determinística.
    #
    # "or detectar_pedido_abrir_referencia"/"or eh_pedido_de_sala_futuro" —
    # mesmo achado do widget.py, os dois: _looks_like_file_request (=
    # eh_pedido_de_tarefa) exige um alvo concreto (arquivo/pasta/
    # extensão), então "abre ele" sozinho e "verifica <módulo> <pessoa>"
    # (sem "expansão"/"atividades" nem palavra-categoria nenhuma) nunca
    # batiam aqui — os dois caíam no chat genérico do celular sem nunca
    # serem resolvidos de verdade.
    if (
        _looks_like_file_request(user_message)
        or eh_pedido_de_download(user_message)
        or eh_pedido_de_galeria(user_message)
        or reference_resolver.detectar_pedido_abrir_referencia(user_message)
        or eh_pedido_de_sala_futuro(user_message)
    ):
        # Isolated from the main try/except below on purpose: a failure here
        # (Ollama hiccup, a tool handler raising) must still end in a spoken
        # reply and a saved assistant message, same guarantee the main loop
        # already has — without this, one bad file-tool call kills the
        # generator silently mid-request (confirmed happening: several test
        # requests left orphaned user messages with no reply at all).
        try:
            file_results = yield from _resolve_file_request(user_message)
        except permissions.PrecisaConfirmacao as exc:
            # Confirmation UX determinístico: devolve a mensagem exata que
            # ficou pendente no Permission Manager, SEM deixar o modelo
            # narrar por cima (visto ao vivo o modelo ignorar essa
            # pergunta e inventar outra coisa pro usuário responder) —
            # mesma ideia do bypass de abrir_jogo_steam/epic logo abaixo.
            full_reply_parts.append(exc.mensagem)
            yield ("text", exc.mensagem)
            save_message("assistant", exc.mensagem)
            return
        except Exception:
            file_results = None

        # abrir_jogo_steam/abrir_jogo_epic só abrem uma página/diálogo — o
        # Pedro ainda precisa clicar em "Instalar"/"Obter" manualmente
        # (Steam nem tem um jeito de pular essa confirmação via URI).
        # Testado na prática: deixar o modelo grande narrar por cima do
        # resultado dessas ferramentas inventou que o download "já estava
        # sendo baixado" quando na verdade só abriu o diálogo de confirmação
        # — mesmo risco de invenção já visto em banco.py/historico.py, então
        # aqui também pula o modelo e devolve o resultado real, sem narração.
        if file_results and all(
            r.startswith(("abrir_jogo_steam(", "abrir_jogo_epic(")) for r in file_results
        ):
            resposta_jogo = "\n\n".join(r.split(":\n", 1)[1] if ":\n" in r else r for r in file_results)
            full_reply_parts.append(resposta_jogo)
            yield ("text", resposta_jogo)
            save_message("assistant", resposta_jogo)
            return

        if file_results:
            system_message["content"] += (
                "\n\nResultado real de ferramentas de arquivo chamadas agora mesmo "
                "para o pedido atual do usuário. Baseie sua resposta só nisso — "
                "nunca invente nomes de arquivo, pastas ou conteúdo que não "
                "apareça aqui:\n\n" + "\n\n".join(file_results)
            )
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

    # Busca leve (sem chamar modelo, só FTS local) por conhecimento que o
    # Pedro já ensinou (ensinar_conhecimento) e seja relevante pra pergunta
    # atual. Ao contrário dos blocos acima, aqui o modelo GRANDE narra o
    # resultado de propósito — o objetivo é conversar sobre o assunto com
    # naturalidade, não repetir um número exato, então deixar o modelo
    # compor a resposta é o comportamento certo (diferente do "nunca deixa
    # o modelo narrar" usado pra dados/downloads).
    # Usa também as últimas mensagens da conversa, não só a pergunta
    # isolada: "por quem foi fundada" sozinho não tem palavra-chave
    # nenhuma (nem "Nintendo") — só funciona porque herda o assunto do
    # turno anterior. recent_history já inclui a mensagem atual (foi salva
    # no início da função), então não precisa somar user_message de novo.
    texto_p_busca = " ".join(m["content"] for m in recent_history[-3:])
    try:
        conhecimento = buscar_conhecimento_relevante(texto_p_busca)
    except Exception:
        conhecimento = None
    if conhecimento:
        system_message["content"] += (
            "\n\nVocê já estudou/aprendeu isso antes — use com naturalidade "
            "na resposta, como conhecimento seu, sem citar que veio de uma "
            "busca:\n\n" + conhecimento
        )

    messages = [system_message, *recent_history]

    # Without this, an exception anywhere in the generation loop (a bad
    # chunk from Ollama, a tool raising, a decode error) kills the
    # generator silently: the user's message is already saved (line 1 of
    # this function) but no assistant reply ever is, leaving an orphaned
    # question in history — and, worse, total silence client-side instead
    # of any spoken acknowledgment that something went wrong.
    # Sem tools= no Ollama local: anexar as ferramentas em toda mensagem
    # dobrava o prompt e isso é avaliado do zero a cada request — sem
    # ganho de cache do Ollama entre mensagens diferentes (testado). Um
    # "bom dia" caía de ~45s pra só ~25-30s cortando isso daqui, então as
    # ferramentas que dependiam da escolha do modelo (remember_fact,
    # learn_from_wikipedia, learn_topic_deeply, search_knowledge, e
    # qualquer pedido — ex: Spotify — que não bata em nenhum regex acima)
    # saíam do caminho padrão. Com GROQ_API_KEY configurada (config.py),
    # groq_client.py resolve isso: modelo maior, rápido o bastante (LPU)
    # pra ter as ferramentas ativas sem repetir esse custo de latência —
    # ver comentário lá. Sem a chave, ou se a chamada à Groq falhar por
    # qualquer motivo (rede, rate limit...), cai pro Ollama local de
    # sempre, sem ferramentas, exatamente como já era.
    if GROQ_API_KEY:
        try:
            texto = groq_client.responder_com_ferramentas(messages)
            full_reply_parts.append(texto)
            yield ("text", texto)
            save_message("assistant", "".join(full_reply_parts))
            return
        except permissions.PrecisaConfirmacao as exc:
            # Ferramenta que pede "sim/não" (e-mail, excluir tarefa): a
            # pergunta é a resposta. Antes caía no except genérico abaixo e
            # o Ollama respondia por cima, com a confirmação pendurada.
            full_reply_parts.append(exc.mensagem)
            yield ("text", exc.mensagem)
            save_message("assistant", exc.mensagem)
            return
        except Exception as e:
            print(f"[GROQ] falhou, caindo pro Ollama local: {e}")

    try:
        for chunk in client.chat(
            model=OLLAMA_MODEL,
            messages=messages,
            stream=True,
            keep_alive=KEEP_ALIVE,
            options={"num_thread": 12},
        ):
            piece = chunk.message.content or ""
            if piece:
                full_reply_parts.append(piece)
                yield ("text", piece)
    except Exception:
        error_text = "Desculpa, tive um problema para gerar a resposta agora."
        full_reply_parts.append(error_text)
        yield ("text", error_text)

    save_message("assistant", "".join(full_reply_parts))
