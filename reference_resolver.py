# ============================================================
#  REFERENCE_RESOLVER.PY — transforma "ele"/"isso"/"o último" num recurso
#  real do Context Manager, sem depender do modelo local pra isso.
#
#  Por quê determinístico: o Ollama roda na CPU nesta máquina e já erra
#  tarefas que exigem precisão (ver README) — inventar um caminho de
#  arquivo pra "abra ele" é exatamente esse tipo de erro. Regex + ordem de
#  prioridade fixa por tipo esperado, nunca um "chute" do modelo.
#
#  Distinção obrigatória (seção 17 do pedido): uma referência EXPLÍCITA
#  ("abra o certificado") usa o mecanismo normal do Tool Registry (o LLM
#  chama buscar_arquivo/list_files normalmente) — só uma referência
#  CONTEXTUAL ("abra ele") passa por aqui, curto-circuitando o LLM (mesmo
#  padrão que resolver_sala_futuro/resolver_download já usam em
#  widget.py/llm_client.py pra casos determinísticos conhecidos).
#
#  Responsabilidade única: resolver e validar. Este módulo NUNCA executa
#  ferramenta nenhuma — quem chama (widget.py/llm_client.py) que decide o
#  que fazer com o ContextItem devolvido.
# ============================================================

from __future__ import annotations

import re

import context_manager
import db
from files import resolve_path

# Primeira versão das referências suportadas (seção 15 do pedido) — não
# tentamos resolver linguagem mais complexa que isso agora.
_PRONOMES = [
    r"o\s+último",
    r"a\s+última",
    r"o\s+anterior",
    r"a\s+anterior",
    r"ele",
    r"ela",
    r"isso",
    r"esse",
    r"essa",
    r"aquele",
    r"aquela",
]

# \b antes do grupo evita casar o RABO de uma palavra maior (ex: "panela"
# terminando em "ela", "impressa" terminando em "essa") — só conta como
# referência contextual se a frase de fato TERMINAR num desses pronomes
# (com pontuação/espaço opcional depois). É essa âncora no fim da frase
# que distingue "abra ele" (contextual) de "abra essa pasta" (explícito —
# "essa" aqui aponta pra um nome que vem em seguida, não pro contexto).
_PADRAO_REFERENCIA_FINAL = re.compile(
    r"\b(?:" + "|".join(_PRONOMES) + r")\s*[.!?]*\s*$", re.IGNORECASE
)

# Verbo "abrir" em qualquer conjugação comum (abra/abre/abrir/abriu) — é o
# único verbo com uma ferramenta REAL de "abrir" no Tool Registry hoje
# (open_path). Não existe "fechar aplicativo" nem "abrir aplicativo
# genérico" no projeto (ver tools_registry.py) — por isso não há um verbo
# equivalente pra "application" nesta primeira versão.
_VERBO_ABRIR = re.compile(r"\babr[aei]\w*\b", re.IGNORECASE)


def extrair_referencia_contextual(texto: str) -> str | None:
    """Devolve o trecho do pronome encontrado no FIM da frase, ou None se
    a frase não termina numa referência contextual reconhecida."""
    match = _PADRAO_REFERENCIA_FINAL.search((texto or "").strip())
    return match.group(0).strip(" .!?") if match else None


def eh_referencia_contextual(texto: str) -> bool:
    return extrair_referencia_contextual(texto) is not None


def detectar_pedido_abrir_referencia(texto: str) -> bool:
    """True só quando a frase tem o verbo abrir E termina numa referência
    contextual — ex: "abre ele", "abra isso", "abre o último". "Abra o
    certificado" não bate (sem pronome no fim) e continua indo pro fluxo
    normal (buscar_arquivo/LLM), como deve ser pra uma referência
    explícita."""
    texto = texto or ""
    return bool(_VERBO_ABRIR.search(texto)) and eh_referencia_contextual(texto)


def _validar_recurso(item: context_manager.ContextItem) -> bool:
    """Contexto guardado não significa que o recurso ainda existe (seção
    18 do pedido) — o arquivo pode ter sido movido/apagado, a tarefa pode
    ter sido cancelada. Tipo sem validação própria conhecida (ex: search/
    result) passa direto — não inventamos checagem que a spec não pediu."""
    if item.resource_type in ("file", "folder"):
        caminho = item.data.get("path") or item.resource_id
        try:
            alvo = resolve_path(caminho)
        except ValueError:
            print(f"[REFERENCE] recurso inválido: '{caminho}' fora da área permitida")
            return False
        if not alvo.exists():
            print(f"[REFERENCE] recurso inválido: '{caminho}' não existe mais")
            return False
        return True

    if item.resource_type == "task":
        try:
            task_id = int(item.resource_id)
        except (TypeError, ValueError):
            return False
        if db.obter_task(task_id) is None:
            print(f"[REFERENCE] recurso inválido: tarefa #{task_id} não existe mais")
            return False
        return True

    return True


def resolver_referencia(
    tipos_esperados: list[str],
    session_id: str = context_manager.DEFAULT_SESSION_ID,
) -> context_manager.ContextItem | None:
    """resolve(reference, expected_type) da spec: dado os tipos que a
    ação em questão sabe tratar, EM ORDEM DE PRIORIDADE, procura primeiro
    o slot nomeado de cada tipo (context.file antes de context.primary,
    por exemplo — seção 16 do pedido) e só cai pro `primary` se nenhum
    slot nomeado bateu E o tipo do `primary` também estiver entre os
    esperados.

    Sem tipo compatível ou sem contexto nenhum: None — nunca inventa um
    recurso de um tipo que não foi pedido (seção 29: ambiguidade não vira
    execução arbitrária)."""
    for tipo in tipos_esperados:
        item = context_manager.get_context(tipo, session_id=session_id)
        if item is not None:
            if not _validar_recurso(item):
                return None
            print(f"[REFERENCE] referência resolvida como {tipo}: {item.resource_id}")
            return item

    primary = context_manager.get_primary(session_id=session_id)
    if primary is not None and primary.resource_type in tipos_esperados:
        if not _validar_recurso(primary):
            return None
        print(f"[REFERENCE] referência resolvida via primary ({primary.resource_type}): {primary.resource_id}")
        return primary

    print(f"[REFERENCE] sem contexto compatível com {tipos_esperados}")
    return None
