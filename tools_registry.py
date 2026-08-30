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

import permissions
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
from tarefas import OPEN_SALA_FUTURO_TOOL, open_sala_futuro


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


REGISTRO: dict[str, Tool] = {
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
}

SCHEMAS = [tool.schema for tool in REGISTRO.values()]


def _detalhe_confirmacao(nome: str, args: dict) -> str:
    """Frase legível encaixada em "⚠️ O Sofos quer {detalhe}." (ver
    permissions.pedir_confirmacao) — minúscula de propósito. Cai num
    genérico se a ferramenta ainda não tem uma frase própria. Roda
    DEPOIS do resolver, então `args` aqui já é o caminho validado/
    corrigido, nunca o que o modelo chutou originalmente."""
    if nome == "enviar_arquivo_email":
        return f"mandar '{args.get('path', '?')}' por e-mail"
    return f"rodar {nome}({args})"


def executar_ferramenta(nome: str, args: dict) -> str:
    """Ponto único de dispatch pras ferramentas de tool-calling —
    widget.py e llm_client.py chamam isso em vez de manter cada um seu
    próprio dicionário nome->handler e seu próprio gate de permissão.

    Ordem: schema → resolver de recurso (se tiver) → Permission Manager
    → execução. Args inválidos nunca chegam a virar confirmação."""
    tool = REGISTRO.get(nome)
    if tool is None:
        return f"Ferramenta desconhecida: {nome}"

    erro_schema = _validar_schema(tool.schema, args)
    if erro_schema:
        return f"Não executei {nome} — {erro_schema}."

    if tool.resolver is not None:
        resultado = tool.resolver(args)
        if isinstance(resultado, ArgsInvalidos):
            return resultado.motivo
        args = resultado.args

    if tool.acao_permissao is None:
        return tool.handler(**args)
    return permissions.executar(
        tool.acao_permissao,
        _detalhe_confirmacao(nome, args),
        lambda: tool.handler(**args),
    )
