"""Rotas do gerenciador de tarefas (tarefas_store.py) — a aba Tarefas do
/mobile. Separadas do app.py pra não inchar mais ele; incluídas lá com
app.include_router. Toda regra (validação, timeline, cancelar lembretes
ao concluir) fica no tarefas_store — aqui só traduz erro em status HTTP."""

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

import tarefas_ia
import tarefas_store
import tasks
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


class Quando(BaseModel):
    quando: str


class Link(BaseModel):
    url: str
    nome: str | None = None
    comentario_id: int | None = None


class Dependencia(BaseModel):
    depende_de: int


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
    comentario_id = _executar(tarefas_store.adicionar_comentario, tarefa_id, corpo.texto)
    # comentario_id: a tela anexa o arquivo do comentário logo em seguida.
    return {**tarefas_store.detalhe_tarefa(tarefa_id), "comentario_id": comentario_id}


@router.patch("/comentarios/{comentario_id}")
def editar_comentario(comentario_id: int, corpo: Texto) -> dict:
    return _executar(tarefas_store.editar_comentario, comentario_id, corpo.texto)


@router.delete("/comentarios/{comentario_id}")
def apagar_comentario(comentario_id: int) -> dict:
    _executar(tarefas_store.apagar_comentario, comentario_id)
    return {"status": "ok"}


# ── Lembretes da tarefa (linhas de `tasks`, ver tasks.py) ───────────────
@router.post("/tarefas/{tarefa_id}/lembretes")
def novo_lembrete(tarefa_id: int, corpo: Quando) -> dict:
    _executar(tasks.criar_lembrete_da_tarefa, tarefa_id, corpo.quando)
    return tarefas_store.detalhe_tarefa(tarefa_id)


@router.patch("/tarefa-lembretes/{task_id}")
def reagendar_lembrete(task_id: int, corpo: Quando) -> dict:
    tarefa_id = _executar(tasks.reagendar_lembrete, task_id, corpo.quando)
    return tarefas_store.detalhe_tarefa(tarefa_id)


@router.delete("/tarefa-lembretes/{task_id}")
def cancelar_lembrete(task_id: int) -> dict:
    tarefa_id = _executar(tasks.cancelar_lembrete_da_tarefa, task_id)
    return tarefas_store.detalhe_tarefa(tarefa_id)


# ── Anexos ──────────────────────────────────────────────────────────────
@router.post("/tarefas/{tarefa_id}/anexos")
async def novo_anexo(
    tarefa_id: int, arquivo: UploadFile = File(...), comentario_id: int | None = Form(None)
) -> dict:
    # Lê um byte a mais que o limite só pra saber se passou, sem carregar
    # um arquivo gigante inteiro na memória.
    conteudo = await arquivo.read(tarefas_store.TAMANHO_MAXIMO_ANEXO + 1)
    _executar(
        tarefas_store.adicionar_anexo_arquivo, tarefa_id, arquivo.filename or "arquivo", conteudo,
        arquivo.content_type, comentario_id,
    )
    return tarefas_store.detalhe_tarefa(tarefa_id)


@router.post("/tarefas/{tarefa_id}/links")
def novo_link(tarefa_id: int, corpo: Link) -> dict:
    _executar(tarefas_store.adicionar_anexo_link, tarefa_id, corpo.url, corpo.nome, corpo.comentario_id)
    return tarefas_store.detalhe_tarefa(tarefa_id)


@router.get("/anexos/{anexo_id}/arquivo")
def baixar_anexo(anexo_id: int) -> FileResponse:
    anexo = _executar(tarefas_store.obter_anexo, anexo_id)
    if anexo["arquivo"] is None or not anexo["arquivo"].is_file():
        raise HTTPException(status_code=404, detail="O arquivo desse anexo não está mais na pasta.")
    return FileResponse(
        anexo["arquivo"], filename=anexo["nome"], media_type=anexo["mime"] or None, content_disposition_type="inline"
    )


@router.delete("/anexos/{anexo_id}")
def remover_anexo(anexo_id: int) -> dict:
    tarefa_id = _executar(tarefas_store.remover_anexo, anexo_id)
    return tarefas_store.detalhe_tarefa(tarefa_id)


# ── Dependências ────────────────────────────────────────────────────────
@router.post("/tarefas/{tarefa_id}/dependencias")
def nova_dependencia(tarefa_id: int, corpo: Dependencia) -> dict:
    _executar(tarefas_store.adicionar_dependencia, tarefa_id, corpo.depende_de)
    return tarefas_store.detalhe_tarefa(tarefa_id)


@router.delete("/tarefas/{tarefa_id}/dependencias/{depende_de}")
def remover_dependencia(tarefa_id: int, depende_de: int) -> dict:
    _executar(tarefas_store.remover_dependencia, tarefa_id, depende_de)
    return tarefas_store.detalhe_tarefa(tarefa_id)


# ── Próxima ação (tarefas_ia.py) ────────────────────────────────────────
# Rota separada do detalhe de propósito: a IA leva ~1 s e a tela da tarefa
# não pode esperar por ela pra abrir.
class Aceite(BaseModel):
    texto: str | None = None


@router.get("/tarefas/{tarefa_id}/proxima-acao")
def proxima_acao(tarefa_id: int) -> dict:
    return {"proxima_acao": _executar(tarefas_ia.proxima_acao, tarefa_id)}


@router.post("/tarefas/{tarefa_id}/proxima-acao/aceitar")
def aceitar_proxima_acao(tarefa_id: int, corpo: Aceite) -> dict:
    _executar(tarefas_ia.aceitar, tarefa_id, corpo.texto)
    return tarefas_store.detalhe_tarefa(tarefa_id)


@router.post("/tarefas/{tarefa_id}/proxima-acao/ignorar")
def ignorar_proxima_acao(tarefa_id: int) -> dict:
    _executar(tarefas_ia.ignorar, tarefa_id)
    return {"status": "ok"}
