"""Rotas do gerenciador de tarefas (tarefas_store.py) — a aba Tarefas do
/mobile. Separadas do app.py pra não inchar mais ele; incluídas lá com
app.include_router. Toda regra (validação, timeline, cancelar lembretes
ao concluir) fica no tarefas_store — aqui só traduz erro em status HTTP."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

import tarefas_store
from auth import require_auth

router = APIRouter(prefix="/api", dependencies=[Depends(require_auth)])


class TarefaNova(BaseModel):
    titulo: str
    descricao: str = ""
    prioridade: str = "media"
    categoria: str | None = None
    prazo: str | None = None


class TarefaEdicao(BaseModel):
    titulo: str | None = None
    descricao: str | None = None
    status: str | None = None
    prioridade: str | None = None
    categoria: str | None = None
    prazo: str | None = None


class Texto(BaseModel):
    texto: str


class SubtarefaEdicao(BaseModel):
    texto: str | None = None
    concluida: bool | None = None


def _executar(funcao, *args, **kwargs):
    try:
        return funcao(*args, **kwargs)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/tarefas")
def listar(concluidas: bool = False) -> list[dict]:
    return tarefas_store.listar_tarefas(incluir_concluidas=concluidas)


@router.get("/tarefas/categorias")
def categorias() -> list[str]:
    return tarefas_store.categorias_em_uso()


@router.post("/tarefas")
def criar(nova: TarefaNova) -> dict:
    tarefa_id = _executar(tarefas_store.criar_tarefa, **nova.model_dump())
    return tarefas_store.detalhe_tarefa(tarefa_id)


@router.get("/tarefas/{tarefa_id}")
def detalhe(tarefa_id: int) -> dict:
    tarefa = tarefas_store.detalhe_tarefa(tarefa_id)
    if tarefa is None:
        raise HTTPException(status_code=404, detail=f"Tarefa #{tarefa_id} não existe.")
    return tarefa


@router.patch("/tarefas/{tarefa_id}")
def editar(tarefa_id: int, edicao: TarefaEdicao) -> dict:
    # exclude_unset: campo ausente = não mexe; campo enviado como null
    # (ex: prazo/categoria) = limpar.
    _executar(tarefas_store.atualizar_tarefa, tarefa_id, **edicao.model_dump(exclude_unset=True))
    return tarefas_store.detalhe_tarefa(tarefa_id)


@router.delete("/tarefas/{tarefa_id}")
def excluir(tarefa_id: int) -> dict:
    _executar(tarefas_store.excluir_tarefa, tarefa_id)
    return {"status": "ok"}


@router.post("/tarefas/{tarefa_id}/subtarefas")
def nova_subtarefa(tarefa_id: int, corpo: Texto) -> dict:
    _executar(tarefas_store.adicionar_subtarefa, tarefa_id, corpo.texto)
    return tarefas_store.detalhe_tarefa(tarefa_id)


@router.patch("/subtarefas/{subtarefa_id}")
def editar_subtarefa(subtarefa_id: int, edicao: SubtarefaEdicao) -> dict:
    sub = _executar(tarefas_store.atualizar_subtarefa, subtarefa_id, **edicao.model_dump(exclude_unset=True))
    return tarefas_store.detalhe_tarefa(sub["tarefa_id"])


@router.delete("/subtarefas/{subtarefa_id}")
def remover_subtarefa(subtarefa_id: int) -> dict:
    _executar(tarefas_store.remover_subtarefa, subtarefa_id)
    return {"status": "ok"}


@router.post("/tarefas/{tarefa_id}/comentarios")
def novo_comentario(tarefa_id: int, corpo: Texto) -> dict:
    _executar(tarefas_store.adicionar_comentario, tarefa_id, corpo.texto)
    return tarefas_store.detalhe_tarefa(tarefa_id)


@router.patch("/comentarios/{comentario_id}")
def editar_comentario(comentario_id: int, corpo: Texto) -> dict:
    return _executar(tarefas_store.editar_comentario, comentario_id, corpo.texto)


@router.delete("/comentarios/{comentario_id}")
def apagar_comentario(comentario_id: int) -> dict:
    _executar(tarefas_store.apagar_comentario, comentario_id)
    return {"status": "ok"}
