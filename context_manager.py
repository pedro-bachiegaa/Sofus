# ============================================================
#  CONTEXT_MANAGER.PY — memória operacional temporária, compartilhada
#
#  Guarda o que está relevante AGORA na interação — último arquivo/pasta/
#  tarefa/busca/resultado relevante — pra resolver referências naturais
#  ("abre ele") sem o modelo local precisar adivinhar um recurso. NÃO é
#  memória permanente do usuário (isso é memory.py — fatos duráveis tipo
#  "lembra que eu trabalho tal lugar") e não deve virar histórico de
#  conversa: cada slot guarda só o valor mais recente, nunca um log.
#
#  Compartilhado de verdade entre processos: widget.py (desktop) e o
#  servidor mobile (app.py/llm_client.py) rodam em processos SEPARADOS
#  (ver db.py), então o contexto vive na tabela `session_context` do
#  mesmo sofos.db que os dois já compartilham — nunca em variável de
#  processo, senão widget e mobile veriam contextos diferentes.
#
#  session_id: fixo em "default" por enquanto (Sofos é single-user,
#  single-machine hoje — mesma premissa usada em todo o resto do banco).
#  Os parâmetros já aceitam session_id explícito pra não travar uma
#  eventual expansão futura (mobile_session/desktop_session) — não
#  implementado agora de propósito, fora do escopo pedido.
#
#  REGRA DE OURO: só update_from_result() deve ser chamado a partir de um
#  RESULTADO REAL de ferramenta (tools_registry.executar_ferramenta,
#  tasks.resolver_criar_task — os dois pontos de chamada reais hoje).
#  Nunca a partir do texto que o LLM narra depois — ver reference_
#  resolver.py e tools_registry.py pro porquê disso importar.
# ============================================================

from __future__ import annotations

import json
from dataclasses import dataclass

import db

DEFAULT_SESSION_ID = "default"

# Slots suportados nesta primeira versão (seção 8 do pedido) — não é uma
# lista travada em código (set_context aceita qualquer context_key), só
# documenta o vocabulário esperado por reference_resolver.py e pelos
# pontos de integração hoje.
SLOTS_CONHECIDOS = {"primary", "file", "folder", "application", "task", "search", "result"}


@dataclass(frozen=True)
class ContextItem:
    resource_type: str
    resource_id: str
    data: dict
    updated_at: str


def set_context(
    context_key: str,
    resource_type: str,
    resource_id: str,
    data: dict | None = None,
    session_id: str = DEFAULT_SESSION_ID,
) -> None:
    """Grava/substitui o slot `context_key` dessa sessão. Não mexe em
    nenhum outro slot — setar `file` nunca apaga `folder`/`task`/etc
    (seção 3/27 do pedido: contexto é por slot, não um blob único)."""
    db.set_session_context(session_id, context_key, resource_type, resource_id, json.dumps(data or {}))
    print(f"[CONTEXT] {context_key} atualizado: {resource_type} / {resource_id}")


def get_context(context_key: str, session_id: str = DEFAULT_SESSION_ID) -> ContextItem | None:
    row = db.get_session_context(session_id, context_key)
    if row is None:
        return None
    return ContextItem(
        resource_type=row["resource_type"],
        resource_id=row["resource_id"],
        data=json.loads(row["data"]),
        updated_at=row["updated_at"],
    )


def get_primary(session_id: str = DEFAULT_SESSION_ID) -> ContextItem | None:
    return get_context("primary", session_id=session_id)


def clear_type(context_key: str, session_id: str = DEFAULT_SESSION_ID) -> None:
    db.clear_session_context(session_id, context_key)


def clear_context(session_id: str = DEFAULT_SESSION_ID) -> None:
    """Limpa TODOS os slots dessa sessão — usado no boot de cada processo
    (ver comentário em widget.py/app.py) pra não carregar contexto de uma
    execução anterior indefinidamente."""
    db.clear_session_context(session_id, None)


def update_from_result(
    context_key: str,
    resource_type: str,
    resource_id: str,
    data: dict | None = None,
    session_id: str = DEFAULT_SESSION_ID,
    make_primary: bool = True,
) -> None:
    """Único ponto que ferramentas devem chamar após um resultado REAL e
    bem-sucedido de uma operação — nunca a partir de uma resposta narrada
    pelo LLM (ver tools_registry.executar_ferramenta e
    tasks.resolver_criar_task, os dois pontos de chamada reais hoje).

    Uma busca sem resultado, ou uma ferramenta que falhou, simplesmente
    não chama isso — o contexto anterior fica intacto (seção 11 do
    pedido)."""
    set_context(context_key, resource_type, resource_id, data, session_id=session_id)
    if make_primary:
        set_context("primary", resource_type, resource_id, data, session_id=session_id)
