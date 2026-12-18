# ============================================================
#  TOOLS_REGISTRY.PY — Registro central de ferramentas (item 8 do roadmap)
#
#  Antes deste módulo: widget.py e llm_client.py cada um mantinha sua
#  PRÓPRIA cópia de TASK_TOOLS/TASK_TOOLS_BY_NAME (mesma lista de
#  ferramentas, dois lugares) e cada um reimplementava o mesmo loop de
#  dispatch com o Permission Manager na mão. Risco real: uma ferramenta
#  nova (ou uma mudança de nível de permissão) precisava ser lembrada
#  duas vezes — e já foi esquecida uma vez nesta sessão (o botão de
#  e-mail direto do mobile não passa por aqui de propósito, mas quase
#  saiu sem gate nenhum no chat por falta de um lugar único pra checar).
#
#  Agora: widget.py e llm_client.py importam SCHEMAS (pra passar como
#  `tools=` pro Ollama) e chamam executar_ferramenta(nome, args) — um
#  dispatcher só, que decide sozinho se a ferramenta precisa passar pelo
#  Permission Manager (permissions.py) antes de rodar.
#
#  Isso NÃO reescreve as ferramentas em si (list_files, enviar_arquivo_
#  email...) — elas continuam morando em files.py/correio.py/jogos.py/
#  tarefas.py, cada uma no seu domínio. Este módulo só as REGISTRA.
#
#  VALIDAÇÃO (etapa de endurecimento pós-Tool Registry): visto ao vivo
#  que o modelo local pode inventar um argumento plausível mas errado
#  (chamou enviar_arquivo_email com path="Documentos/relatorio.pdf" —
#  coincidência: era literalmente o EXEMPLO do schema, mas o problema de
#  fundo continua mesmo corrigindo o exemplo). A confirmação do
#  Permission Manager impediu o envio, mas confirmação não é validação:
#  o Pedro estaria confirmando em cima de um resumo já errado. Por isso
#  a ordem agora é LLM → schema (tipo/obrigatório/sem args extra) →
#  resolver do recurso (se a ferramenta tiver um) → Permission Manager
#  → execução. Um caminho de arquivo inventado é rejeitado ANTES de
#  virar pedido de confirmação — nunca depois.
# ============================================================

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import context_manager
import permissions
from alarme import (
    ARMAR_ALARME_TOOL,
    DESARMAR_ALARME_TOOL,
    HISTORICO_ALARME_TOOL,
    armar_alarme_saida,
    consultar_historico_alarme,
    desarmar_alarme_saida,
)
from arduino import CONSULTAR_SENSOR_MOVIMENTO_TOOL, consultar_sensor_movimento
from matematica import RESOLVER_MATEMATICA_TOOL, resolver_problema_matematica_camera
from codigo import INVESTIGAR_CODIGO_TOOL, investigar_codigo
from correio import ENVIAR_ARQUIVO_EMAIL_TOOL, enviar_arquivo_email
from files import (
    BUSCAR_ARQUIVO_TOOL,
    LIST_FILES_TOOL,
    OPEN_PATH_TOOL,
    OPEN_URL_TOOL,
    READ_FILE_TOOL,
    RUN_SCRIPT_TOOL,
    buscar_arquivo,
    buscar_candidatos_arquivo,
    list_files,
    open_path,
    open_url,
    read_file,
    resolve_path,
    run_script,
)
from jogos import ABRIR_JOGO_EPIC_TOOL, ABRIR_JOGO_STEAM_TOOL, abrir_jogo_epic, abrir_jogo_steam
from knowledge import (
    LEARN_TOPIC_DEEPLY_TOOL,
    LEARN_WIKIPEDIA_TOOL,
    SEARCH_KNOWLEDGE_TOOL,
    learn_from_wikipedia,
    learn_topic_deeply,
    search_knowledge,
)
from lembretes import (
    ALTERAR_LEMBRETE_TOOL,
    APAGAR_LEMBRETE_TOOL,
    CRIAR_LEMBRETE_TOOL,
    LISTAR_LEMBRETES_TOOL,
    alterar_lembrete_por_pedido,
    apagar_lembrete_por_pedido,
    criar_lembrete_por_pedido,
    resolver_listar_lembretes,
)
from pesquisa_web import PESQUISAR_WEB_TOOL, pesquisar_na_web
from spotify import (
    SPOTIFY_ADICIONAR_ATUAL_PLAYLIST_TOOL,
    SPOTIFY_ADICIONAR_FILA_TOOL,
    SPOTIFY_ADICIONAR_MUSICA_PLAYLIST_TOOL,
    SPOTIFY_CONECTAR_TOOL,
    SPOTIFY_DESCONECTAR_TOOL,
    SPOTIFY_HISTORICO_RECENTE_TOOL,
    SPOTIFY_LISTAR_DISPOSITIVOS_TOOL,
    SPOTIFY_LISTAR_PLAYLISTS_TOOL,
    SPOTIFY_MAIS_OUVIDAS_TOOL,
    SPOTIFY_MUSICA_ATUAL_TOOL,
    SPOTIFY_PAUSAR_TOOL,
    SPOTIFY_REMOVER_MUSICA_PLAYLIST_TOOL,
    SPOTIFY_REPETIR_TOOL,
    SPOTIFY_RETOMAR_TOOL,
    SPOTIFY_FAIXA_ANTERIOR_TOOL,
    SPOTIFY_PROXIMA_FAIXA_TOOL,
    SPOTIFY_TOCAR_MUSICA_DISPOSITIVO_TOOL,
    SPOTIFY_TOCAR_MUSICA_TOOL,
    SPOTIFY_TOCAR_PLAYLIST_TOOL,
    spotify_adicionar_atual_playlist,
    spotify_adicionar_fila,
    spotify_adicionar_musica_playlist,
    spotify_conectar,
    spotify_desconectar,
    spotify_historico_recente,
    spotify_listar_dispositivos,
    spotify_listar_playlists,
    spotify_mais_ouvidas,
    spotify_musica_atual,
    spotify_pausar,
    spotify_remover_musica_playlist,
    spotify_repetir,
    spotify_retomar,
    spotify_faixa_anterior,
    spotify_proxima_faixa,
    spotify_tocar_musica,
    spotify_tocar_musica_dispositivo,
    spotify_tocar_playlist,
)
from tarefas import OPEN_SALA_FUTURO_TOOL, open_sala_futuro
import tarefas_chat


@dataclass(frozen=True)
class ArgsValidos:
    args: dict


@dataclass(frozen=True)
class ArgsInvalidos:
    motivo: str


ResultadoResolver = "ArgsValidos | ArgsInvalidos"


@dataclass(frozen=True)
class Tool:
    schema: dict
    handler: Callable[..., str]
    # None = chama direto, sem passar pelo Permission Manager (mesmo
    # comportamento de antes deste registro existir). Só ganha uma ação
    # aqui quando alguém decide de propósito que ela precisa de
    # confirmação/registro — ver permissions.py pra taxonomia completa.
    acao_permissao: str | None = None
    # None = os args vão direto pro handler depois de passar no schema.
    # Ferramentas que apontam pra um recurso real (arquivo, hoje) usam
    # isso pra validar/corrigir ANTES do Permission Manager entrar em
    # jogo — ver _resolver_caminho_email abaixo.
    resolver: Callable[[dict], "ArgsValidos | ArgsInvalidos"] | None = None


# ── Validação de schema (genérica, roda pra TODA ferramenta) ──────────────
_TIPO_PYTHON = {"string": str, "integer": int, "number": (int, float), "boolean": bool}


def _validar_schema(schema: dict, args: dict) -> str | None:
    """Confere args contra o próprio schema que o Ollama recebeu — mesma
    fonte, sem duplicar uma segunda definição que poderia dessincronizar.
    Devolve None se está tudo certo, ou uma frase explicando o problema."""
    parametros = schema.get("function", {}).get("parameters", {})
    propriedades = parametros.get("properties", {})
    obrigatorios = parametros.get("required", [])

    desconhecidos = sorted(set(args) - set(propriedades))
    if desconhecidos:
        return f"argumento(s) inesperado(s): {', '.join(desconhecidos)}"

    faltando = [campo for campo in obrigatorios if not args.get(campo)]
    if faltando:
        return f"faltando argumento(s) obrigatório(s): {', '.join(faltando)}"

    for nome_arg, valor in args.items():
        tipo_esperado = propriedades.get(nome_arg, {}).get("type")
        tipo_python = _TIPO_PYTHON.get(tipo_esperado)
        if tipo_python and not isinstance(valor, tipo_python):
            return f"'{nome_arg}' deveria ser {tipo_esperado}, veio {type(valor).__name__}"
    return None


# ── Resolução determinística de recurso (arquivo) ──────────────────────────
def _resolver_caminho_email(args: dict) -> "ArgsValidos | ArgsInvalidos":
    """enviar_arquivo_email é a única ferramenta hoje que aponta pra um
    recurso real no disco a partir de um argumento que o modelo escreveu
    de memória — por isso é a única com resolver por enquanto. Nunca deixa
    passar um caminho que não existe: se o caminho dado bate com um
    arquivo de verdade, segue; senão tenta achar pelo NOME (mesma busca
    de buscar_arquivo) e só corrige sozinho quando há exatamente UM
    candidato — ambíguo ou não encontrado vira recusa, nunca um
    pedido de confirmação em cima de algo inventado."""
    caminho = (args.get("path") or "").strip()
    if not caminho:
        return ArgsInvalidos("Não veio nenhum caminho de arquivo pra mandar por e-mail.")

    try:
        alvo = resolve_path(caminho)
    except ValueError:
        alvo = None

    if alvo is not None and alvo.exists() and alvo.is_file():
        return ArgsValidos({"path": caminho})

    nome_busca = Path(caminho).name
    candidatos = buscar_candidatos_arquivo(nome_busca)
    if len(candidatos) == 1:
        return ArgsValidos({"path": candidatos[0]})
    if len(candidatos) > 1:
        linhas = "\n".join(f"- {c}" for c in candidatos)
        return ArgsInvalidos(
            f"'{caminho}' não existe, e achei mais de um arquivo parecido com "
            f"'{nome_busca}' — qual desses?\n{linhas}"
        )
    return ArgsInvalidos(
        f"'{caminho}' não existe, e não achei nenhum arquivo com '{nome_busca}' no "
        "nome — não vou pedir confirmação em cima de um caminho inventado."
    )


def _resolver_tarefa_excluir(args: dict) -> "ArgsValidos | ArgsInvalidos":
    """Fixa a tarefa ANTES da confirmação: "essa tarefa" vira "#7". Sem
    isso, se o contexto mudasse entre o "Confirma?" e o "sim", seria
    excluída outra tarefa que não a confirmada."""
    tarefa, erro = tarefas_chat.achar_tarefa(args.get("tarefa"))
    if erro:
        return ArgsInvalidos(erro)
    return ArgsValidos({"tarefa": f"#{tarefa['id']}"})


REGISTRO: dict[str, Tool] = {
    # Só leitura (a pesquisa) ou só grava na base de conhecimento do
    # próprio Sofos (o estudo) — sem Permission Manager, como as outras de
    # leitura. As três de conhecimento existiam em knowledge.py mas tinham
    # ficado fora daqui: o chat livre (groq_client) só oferece ao modelo o
    # que está neste registro, então o Sofos não conseguia mais estudar.
    "pesquisar_na_web": Tool(PESQUISAR_WEB_TOOL, pesquisar_na_web),
    # Gerenciador de tarefas (tarefas_chat.py). Mexer na tarefa é
    # reversível pela própria tela — sem confirmação; excluir confirma.
    **{
        nome: Tool(schema, handler)
        for nome, (schema, handler) in tarefas_chat.FERRAMENTAS.items()
        if nome != "excluir_tarefa"
    },
    "excluir_tarefa": Tool(
        tarefas_chat.EXCLUIR_TAREFA_TOOL, tarefas_chat.excluir_tarefa, "tarefas.excluir", _resolver_tarefa_excluir
    ),
    # Lembretes pelo chat livre: antes o Groq não tinha como criar/mudar
    # lembrete e ensinava a usar o Calendário do Windows (ver lembretes.py).
    "criar_lembrete": Tool(CRIAR_LEMBRETE_TOOL, criar_lembrete_por_pedido),
    "listar_lembretes": Tool(LISTAR_LEMBRETES_TOOL, resolver_listar_lembretes),
    "alterar_lembrete": Tool(ALTERAR_LEMBRETE_TOOL, alterar_lembrete_por_pedido),
    "apagar_lembrete": Tool(APAGAR_LEMBRETE_TOOL, apagar_lembrete_por_pedido),
    "learn_from_wikipedia": Tool(LEARN_WIKIPEDIA_TOOL, learn_from_wikipedia),
    "learn_topic_deeply": Tool(LEARN_TOPIC_DEEPLY_TOOL, learn_topic_deeply),
    "search_knowledge": Tool(SEARCH_KNOWLEDGE_TOOL, search_knowledge),
    "investigar_codigo": Tool(INVESTIGAR_CODIGO_TOOL, investigar_codigo),
    "list_files": Tool(LIST_FILES_TOOL, list_files),
    "read_file": Tool(READ_FILE_TOOL, read_file),
    "open_path": Tool(OPEN_PATH_TOOL, open_path),
    "run_script": Tool(RUN_SCRIPT_TOOL, run_script),
    "open_url": Tool(OPEN_URL_TOOL, open_url),
    "open_sala_futuro": Tool(OPEN_SALA_FUTURO_TOOL, open_sala_futuro),
    "buscar_arquivo": Tool(BUSCAR_ARQUIVO_TOOL, buscar_arquivo),
    "enviar_arquivo_email": Tool(
        ENVIAR_ARQUIVO_EMAIL_TOOL, enviar_arquivo_email, "external.email", _resolver_caminho_email
    ),
    "abrir_jogo_steam": Tool(ABRIR_JOGO_STEAM_TOOL, abrir_jogo_steam),
    "abrir_jogo_epic": Tool(ABRIR_JOGO_EPIC_TOOL, abrir_jogo_epic),
    "consultar_sensor_movimento": Tool(CONSULTAR_SENSOR_MOVIMENTO_TOOL, consultar_sensor_movimento),
    "armar_alarme_saida": Tool(ARMAR_ALARME_TOOL, armar_alarme_saida, "security.alarm"),
    "desarmar_alarme_saida": Tool(DESARMAR_ALARME_TOOL, desarmar_alarme_saida, "security.alarm"),
    "consultar_historico_alarme": Tool(HISTORICO_ALARME_TOOL, consultar_historico_alarme),
    "resolver_problema_matematica_camera": Tool(RESOLVER_MATEMATICA_TOOL, resolver_problema_matematica_camera),
    "spotify_conectar": Tool(SPOTIFY_CONECTAR_TOOL, spotify_conectar, "media.spotify"),
    "spotify_desconectar": Tool(SPOTIFY_DESCONECTAR_TOOL, spotify_desconectar, "media.spotify"),
    "spotify_adicionar_musica_playlist": Tool(
        SPOTIFY_ADICIONAR_MUSICA_PLAYLIST_TOOL, spotify_adicionar_musica_playlist, "media.spotify"
    ),
    "spotify_remover_musica_playlist": Tool(
        SPOTIFY_REMOVER_MUSICA_PLAYLIST_TOOL, spotify_remover_musica_playlist, "media.spotify"
    ),
    "spotify_musica_atual": Tool(SPOTIFY_MUSICA_ATUAL_TOOL, spotify_musica_atual),
    "spotify_adicionar_atual_playlist": Tool(
        SPOTIFY_ADICIONAR_ATUAL_PLAYLIST_TOOL, spotify_adicionar_atual_playlist, "media.spotify"
    ),
    "spotify_listar_dispositivos": Tool(SPOTIFY_LISTAR_DISPOSITIVOS_TOOL, spotify_listar_dispositivos),
    "spotify_tocar_musica_dispositivo": Tool(
        SPOTIFY_TOCAR_MUSICA_DISPOSITIVO_TOOL, spotify_tocar_musica_dispositivo, "media.spotify"
    ),
    "spotify_tocar_musica": Tool(SPOTIFY_TOCAR_MUSICA_TOOL, spotify_tocar_musica, "media.spotify"),
    "spotify_tocar_playlist": Tool(SPOTIFY_TOCAR_PLAYLIST_TOOL, spotify_tocar_playlist, "media.spotify"),
    "spotify_proxima_faixa": Tool(SPOTIFY_PROXIMA_FAIXA_TOOL, spotify_proxima_faixa, "media.spotify"),
    "spotify_faixa_anterior": Tool(SPOTIFY_FAIXA_ANTERIOR_TOOL, spotify_faixa_anterior, "media.spotify"),
    "spotify_pausar": Tool(SPOTIFY_PAUSAR_TOOL, spotify_pausar, "media.spotify"),
    "spotify_retomar": Tool(SPOTIFY_RETOMAR_TOOL, spotify_retomar, "media.spotify"),
    "spotify_repetir": Tool(SPOTIFY_REPETIR_TOOL, spotify_repetir, "media.spotify"),
    "spotify_adicionar_fila": Tool(SPOTIFY_ADICIONAR_FILA_TOOL, spotify_adicionar_fila, "media.spotify"),
    "spotify_listar_playlists": Tool(SPOTIFY_LISTAR_PLAYLISTS_TOOL, spotify_listar_playlists),
    "spotify_historico_recente": Tool(SPOTIFY_HISTORICO_RECENTE_TOOL, spotify_historico_recente),
    "spotify_mais_ouvidas": Tool(SPOTIFY_MAIS_OUVIDAS_TOOL, spotify_mais_ouvidas),
}

# As de tarefa ficam FORA do chat livre: somariam ~1,2k tokens em toda
# pergunta (o plano grátis da Groq é 8k/min por modelo e uma pergunta já
# gasta ~3,5k). Pedido de tarefa é reconhecido antes, por regex, e vai
# pra tarefas_chat.resolver_pedido, que manda só elas pro modelo.
SCHEMAS = [tool.schema for nome, tool in REGISTRO.items() if nome not in tarefas_chat.FERRAMENTAS]

# Só o que a rota de arquivo/site (tarefas.eh_pedido_de_tarefa) resolve —
# é o que o planejador LOCAL recebe (widget._resolver_tarefa e o mesmo
# fluxo em llm_client.py). Testado ao vivo (2026-10-04): com as 38
# ferramentas, o llama3.2:3b se perdia e não chamava nenhuma ("abre a pasta
# downloads" -> "Não consegui identificar o que fazer"); com estas, acerta.
# O chat livre (groq_client.py, modelo bem maior) continua com SCHEMAS.
_FERRAMENTAS_DO_PLANEJADOR_LOCAL = (
    "list_files", "read_file", "open_path", "run_script", "open_url", "open_sala_futuro",
    "buscar_arquivo", "enviar_arquivo_email", "abrir_jogo_steam", "abrir_jogo_epic",
)
SCHEMAS_PLANEJADOR_LOCAL = [REGISTRO[nome].schema for nome in _FERRAMENTAS_DO_PLANEJADOR_LOCAL]


def _detalhe_confirmacao(nome: str, args: dict) -> str:
    """Frase legível encaixada em "⚠️ O Sofos quer {detalhe}." (ver
    permissions.pedir_confirmacao) — minúscula de propósito. Cai num
    genérico se a ferramenta ainda não tem uma frase própria. Roda
    DEPOIS do resolver, então `args` aqui já é o caminho validado/
    corrigido, nunca o que o modelo chutou originalmente."""
    if nome == "enviar_arquivo_email":
        return f"mandar '{args.get('path', '?')}' por e-mail"
    if nome == "excluir_tarefa":
        return tarefas_chat.detalhe_confirmacao_excluir(args)
    return f"rodar {nome}({args})"


# ── Context Manager: atualização baseada em resultado REAL ────────────────
# Só as ferramentas de arquivo já registradas (buscar_arquivo/list_files/
# open_path — as únicas equivalentes reais a "buscar/listar/abrir" que
# existem no Tool Registry hoje, ver seção 12 do pedido) alimentam o
# Context Manager por enquanto. Nenhuma ferramenta nova foi criada pra
# isso — "abrir/fechar aplicativo genérico" não existe no projeto (só
# abrir_jogo_steam/abrir_jogo_epic, que são jogos, não apps), então o slot
# "application" fica de fora desta integração.
#
# Sucesso/falha é classificado pelos prefixos FIXOS que os próprios
# handlers de files.py devolvem — isso é código nosso, determinístico, não
# é o LLM narrando (a regra de "não confiar na resposta do LLM" é sobre
# texto do modelo, não sobre o retorno real da própria ferramenta).
_FALHAS_OPEN_PATH = ("Caminho não encontrado:", "Não consegui abrir:", "Caminho fora da pasta permitida:")
_FALHAS_LIST_FILES = ("Caminho não encontrado:", "Caminho fora da pasta permitida:")


def _atualizar_contexto_apos_execucao(nome: str, args: dict, resultado: str) -> None:
    """Chamado depois de toda execução bem-sucedida de ferramenta — decide
    sozinho se a ferramenta é uma das integradas ao Context Manager e, se
    for, extrai o recurso real (nunca texto do LLM) pra atualizar o
    contexto. Uma busca sem resultado ou uma falha simplesmente não chama
    context_manager.update_from_result — o contexto anterior fica intacto
    (seção 11 do pedido). Qualquer erro aqui é só logado: contexto é
    conveniência, não pode derrubar o dispatch de ferramenta de verdade."""
    try:
        if nome == "buscar_arquivo":
            if not resultado.startswith("Encontrei"):
                return
            candidatos = [linha[2:] for linha in resultado.splitlines() if linha.startswith("- ")]
            if not candidatos:
                return
            primeiro = candidatos[0]
            context_manager.update_from_result(
                "file", "file", primeiro, {"path": primeiro, "name": Path(primeiro).name}
            )
            termo = args.get("nome", "")
            context_manager.set_context("search", "search", termo, {"termo": termo})
            context_manager.set_context("result", "search_result", primeiro, {"paths": candidatos})

        elif nome == "open_path":
            if resultado.startswith(_FALHAS_OPEN_PATH):
                return
            caminho = args.get("path", "")
            try:
                alvo = resolve_path(caminho)
            except ValueError:
                return
            tipo = "folder" if alvo.is_dir() else "file"
            context_manager.update_from_result(tipo, tipo, caminho, {"path": caminho, "name": alvo.name})

        elif nome == "list_files":
            if resultado.startswith(_FALHAS_LIST_FILES) or resultado.endswith("não é uma pasta."):
                return
            caminho = args.get("path", "") or "."
            context_manager.update_from_result("folder", "folder", caminho, {"path": caminho})
    except Exception as exc:
        print(f"[CONTEXT] falha ao atualizar contexto pra {nome}: {exc}")


_observadores = []


def ao_executar(callback) -> None:
    """callback(nome) antes de cada ferramenta rodar — o widget usa pra
    mostrar o que o Sofos está fazendo (ex: estudando, no mascote). Só
    observa: não muda nem bloqueia nada."""
    _observadores.append(callback)


def executar_ferramenta(nome: str, args: dict) -> str:
    """Ponto único de dispatch pras ferramentas de tool-calling —
    widget.py e llm_client.py chamam isso em vez de manter cada um seu
    próprio dicionário nome->handler e seu próprio gate de permissão.

    Ordem: schema → resolver de recurso (se tiver) → Permission Manager
    → execução → Context Manager. Args inválidos nunca chegam a virar
    confirmação, e uma confirmação pendente (PrecisaConfirmacao) nunca
    chega a atualizar o contexto até realmente executar."""
    tool = REGISTRO.get(nome)
    if tool is None:
        return f"Ferramenta desconhecida: {nome}"
    for callback in _observadores:
        try:
            callback(nome)
        except Exception as exc:
            print(f"[tools] observador falhou: {exc}")

    erro_schema = _validar_schema(tool.schema, args)
    if erro_schema:
        return f"Não executei {nome} — {erro_schema}."

    if tool.resolver is not None:
        resultado = tool.resolver(args)
        if isinstance(resultado, ArgsInvalidos):
            return resultado.motivo
        args = resultado.args

    if tool.acao_permissao is None:
        resultado = tool.handler(**args)
    else:
        resultado = permissions.executar(
            tool.acao_permissao,
            _detalhe_confirmacao(nome, args),
            lambda: tool.handler(**args),
        )
    _atualizar_contexto_apos_execucao(nome, args, resultado)
    return resultado
