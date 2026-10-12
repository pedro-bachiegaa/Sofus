"""Gerenciador de tarefas do Sofos — a lista única (o que antes eram a
"Lista" sem prazo e as "Agendadas" do tasks.py, juntas desde 2026-10-11).

A tarefa em si mora na mesma tabela de sempre, `tarefas_pessoais` (só
ganhou colunas — nenhuma linha antiga é apagada ou reescrita), e cada uma
tem:
  - subtarefas      → `tarefa_subtarefas`
  - atualizações    → `tarefa_atualizacoes`: comentários do Pedro
    (tipo='comentario') e eventos automáticos (tipo='evento') na MESMA
    tabela, que é o que vira a timeline em ordem cronológica sem juntar
    duas fontes na hora de mostrar.
  - lembretes       → linhas em `tasks` (tasks.py) com `tarefa_id`
    apontando pra cá. Não existe um sistema de lembrete novo: o
    scheduler, a recorrência e o aviso por evento ("quando eu chegar em
    casa") continuam sendo os do tasks.py, só passam a pertencer a uma
    tarefa.

Toda alteração passa por aqui (tela, rota da API e chat), e é aqui que o
evento da timeline é registrado — assim nenhum caminho altera a tarefa
sem deixar rastro.
"""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

import db
from db import _now, get_connection, init_tasks_db

STATUS = {"a_fazer": "A fazer", "em_andamento": "Em andamento", "bloqueada": "Bloqueada", "concluida": "Concluída"}
PRIORIDADES = {"baixa": "Baixa", "media": "Média", "alta": "Alta"}
CATEGORIAS_PADRAO = ["Pessoal", "Trabalho", "Escola", "Compras", "Saúde"]

# tasks.py usa os nomes em inglês (high/normal/low) — tradução usada na
# migração das agendadas e quando o chat cria tarefa com prazo.
PRIORIDADE_DE_TASK = {"high": "alta", "normal": "media", "low": "baixa"}

# Ao lado do sofos.db: no notebook-servidor é C:\SofosData\anexos, disco
# local de quem recebe o upload. Função (não constante) pra seguir o
# db.DB_PATH que os testes trocam.
TAMANHO_MAXIMO_ANEXO = 25 * 1024 * 1024


def pasta_anexos() -> Path:
    return Path(db.DB_PATH).parent / "anexos"

_COLUNAS_NOVAS = [
    ("descricao", "TEXT NOT NULL DEFAULT ''"),
    ("status", "TEXT NOT NULL DEFAULT 'a_fazer'"),
    ("prioridade", "TEXT NOT NULL DEFAULT 'media'"),
    ("categoria", "TEXT"),
    ("prazo", "TEXT"),
    ("concluida_em", "TEXT"),
    ("atualizada_em", "TEXT"),
    ("excluida_em", "TEXT"),
]

_schema_pronto = False


def _agora_local() -> datetime:
    return datetime.now()


def init_tarefas_db() -> None:
    """Idempotente. ADD COLUMN em cima de CREATE TABLE IF NOT EXISTS, mesmo
    padrão do resto do db.py: o banco do Pedro já tem `tarefas_pessoais`
    com só texto/criado_em/concluida."""
    global _schema_pronto
    if _schema_pronto:
        return
    init_tasks_db()  # também cria tasks.tarefa_id
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tarefas_pessoais (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            texto TEXT NOT NULL,
            criado_em TEXT NOT NULL,
            concluida INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    primeira_migracao = False
    for coluna, tipo in _COLUNAS_NOVAS:
        try:
            conn.execute(f"ALTER TABLE tarefas_pessoais ADD COLUMN {coluna} {tipo}")
            if coluna == "status":
                primeira_migracao = True
        except sqlite3.OperationalError:
            pass  # coluna já existe
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tarefa_subtarefas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tarefa_id INTEGER NOT NULL,
            texto TEXT NOT NULL,
            concluida INTEGER NOT NULL DEFAULT 0,
            criado_em TEXT NOT NULL,
            concluida_em TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tarefa_atualizacoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tarefa_id INTEGER NOT NULL,
            tipo TEXT NOT NULL,
            texto TEXT NOT NULL,
            dados TEXT,
            criado_em TEXT NOT NULL,
            editado_em TEXT
        )
        """
    )
    # Anexo da tarefa (atualizacao_id NULL) ou de um comentário. O arquivo
    # fica numa pasta ao lado do sofos.db (ANEXOS_DIR), nunca dentro do
    # banco; link guarda só a URL.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tarefa_anexos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tarefa_id INTEGER NOT NULL,
            atualizacao_id INTEGER,
            tipo TEXT NOT NULL,
            nome TEXT NOT NULL,
            caminho TEXT,
            url TEXT,
            tamanho INTEGER,
            mime TEXT,
            criado_em TEXT NOT NULL,
            removido_em TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tarefa_dependencias (
            tarefa_id INTEGER NOT NULL,
            depende_de INTEGER NOT NULL,
            criado_em TEXT NOT NULL,
            PRIMARY KEY (tarefa_id, depende_de)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_anexos_tarefa ON tarefa_anexos (tarefa_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_subtarefas_tarefa ON tarefa_subtarefas (tarefa_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_atualizacoes_tarefa ON tarefa_atualizacoes (tarefa_id)")
    if primeira_migracao:
        # Tarefas que já existiam ganham o evento "criada" com a data real
        # de criação delas, pra timeline não começar vazia.
        conn.execute(
            "INSERT INTO tarefa_atualizacoes (tarefa_id, tipo, texto, dados, criado_em) "
            "SELECT id, 'evento', 'Tarefa criada', '{\"tipo\": \"criada\"}', criado_em FROM tarefas_pessoais"
        )
    # `concluida` (coluna antiga) continua sendo escrita junto com status —
    # mas um processo ainda rodando o código antigo (widget aberto antes da
    # atualização) só mexe nela, então reconcilia aqui sempre.
    conn.execute(
        "UPDATE tarefas_pessoais SET status = 'concluida' WHERE concluida = 1 AND status != 'concluida'"
    )
    conn.commit()
    conn.close()
    _schema_pronto = True


# ── Agendadas → lista única ─────────────────────────────────────────────
def vincular_agendadas_soltas() -> int:
    """Toda linha ativa de `tasks` sem tarefa vira uma tarefa da lista,
    com aquela linha como lembrete dela. Roda na inicialização (migração
    das "Agendadas" antigas) e a cada listagem — pega também agendada
    criada por um processo ainda com o código antigo. BEGIN IMMEDIATE
    porque servidor e widget podem chamar ao mesmo tempo (mesmo banco via
    SMB), e sem a trava os dois criariam a mesma tarefa em dobro."""
    init_tarefas_db()
    conn = get_connection()
    conn.isolation_level = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        soltas = conn.execute(
            "SELECT * FROM tasks WHERE tarefa_id IS NULL AND status IN ('pending', 'scheduled') ORDER BY id"
        ).fetchall()
        for t in soltas:
            # Prazo só pra tarefa única por horário — recorrente ou por
            # evento não tem uma data em que "vence", só avisos.
            prazo = t["due_at"][:16] if not t["recurrence"] and t["trigger_type"] == "time" else None
            cur = conn.execute(
                "INSERT INTO tarefas_pessoais (texto, criado_em, descricao, prioridade, prazo, atualizada_em) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    t["title"],
                    t["created_at"],
                    t["description"] or "",
                    PRIORIDADE_DE_TASK.get(t["priority"], "media"),
                    prazo,
                    t["created_at"],
                ),
            )
            tarefa_id = cur.lastrowid
            conn.execute(
                "INSERT INTO tarefa_atualizacoes (tarefa_id, tipo, texto, dados, criado_em) VALUES (?, 'evento', ?, ?, ?)",
                (tarefa_id, "Tarefa criada", json.dumps({"tipo": "criada", "task_id": t["id"]}), t["created_at"]),
            )
            conn.execute("UPDATE tasks SET tarefa_id = ? WHERE id = ?", (tarefa_id, t["id"]))
        conn.execute("COMMIT")
        return len(soltas)
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


# ── Validação ───────────────────────────────────────────────────────────
def normalizar_prazo(valor: str | None) -> str | None:
    """Aceita "AAAA-MM-DD" (só data) ou "AAAA-MM-DDTHH:MM[:SS]" (com
    horário) — o horário é opcional de propósito. Devolve sem segundos."""
    if valor is None or str(valor).strip() == "":
        return None
    valor = str(valor).strip()
    if len(valor) == 10:
        return date.fromisoformat(valor).isoformat()
    return datetime.fromisoformat(valor).isoformat(timespec="minutes")


def prazo_como_datetime(prazo: str | None) -> datetime | None:
    """Prazo só com data vence no FIM do dia, não à meia-noite do começo."""
    if not prazo:
        return None
    if len(prazo) == 10:
        return datetime.fromisoformat(prazo).replace(hour=23, minute=59)
    return datetime.fromisoformat(prazo)


def formatar_prazo(prazo: str | None) -> str:
    if not prazo:
        return "sem prazo"
    if len(prazo) == 10:
        return date.fromisoformat(prazo).strftime("%d/%m")
    return datetime.fromisoformat(prazo).strftime("%d/%m %H:%M")


def esta_atrasada(tarefa: dict, agora: datetime | None = None) -> bool:
    if tarefa.get("status") == "concluida":
        return False
    limite = prazo_como_datetime(tarefa.get("prazo"))
    return limite is not None and limite < (agora or _agora_local())


# ── Timeline ────────────────────────────────────────────────────────────
def _registrar(conn, tarefa_id: int, tipo: str, texto: str, dados: dict | None = None) -> int:
    cur = conn.execute(
        "INSERT INTO tarefa_atualizacoes (tarefa_id, tipo, texto, dados, criado_em) VALUES (?, ?, ?, ?, ?)",
        (tarefa_id, tipo, texto, json.dumps(dados, ensure_ascii=False) if dados else None, _now()),
    )
    return cur.lastrowid


def registrar_evento(tarefa_id: int, texto: str, dados: dict | None = None) -> None:
    """Pra quem está fora deste módulo (ex: o scheduler do tasks.py avisando
    que um lembrete da tarefa disparou)."""
    init_tarefas_db()
    conn = get_connection()
    _registrar(conn, tarefa_id, "evento", texto, dados)
    conn.commit()
    conn.close()


# ── Tarefas ─────────────────────────────────────────────────────────────
_SELECT_TAREFA = (
    "SELECT id, texto AS titulo, descricao, status, prioridade, categoria, prazo, "
    "criado_em, concluida_em, atualizada_em FROM tarefas_pessoais"
)


def criar_tarefa(
    titulo: str,
    descricao: str = "",
    prioridade: str = "media",
    categoria: str | None = None,
    prazo: str | None = None,
    status: str = "a_fazer",
) -> int:
    titulo = (titulo or "").strip()
    if not titulo:
        raise ValueError("A tarefa precisa de um título.")
    if prioridade not in PRIORIDADES:
        raise ValueError(f"Prioridade inválida: {prioridade}")
    if status not in STATUS:
        raise ValueError(f"Status inválido: {status}")
    prazo = normalizar_prazo(prazo)
    categoria = (categoria or "").strip() or None
    init_tarefas_db()
    agora = _now()
    conn = get_connection()
    cur = conn.execute(
        "INSERT INTO tarefas_pessoais (texto, criado_em, descricao, status, prioridade, categoria, prazo, "
        "concluida, concluida_em, atualizada_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            titulo,
            agora,
            descricao or "",
            status,
            prioridade,
            categoria,
            prazo,
            1 if status == "concluida" else 0,
            agora if status == "concluida" else None,
            agora,
        ),
    )
    tarefa_id = cur.lastrowid
    _registrar(conn, tarefa_id, "evento", "Tarefa criada", {"tipo": "criada"})
    conn.commit()
    conn.close()
    return tarefa_id


def obter_tarefa(tarefa_id: int) -> dict | None:
    init_tarefas_db()
    conn = get_connection()
    row = conn.execute(f"{_SELECT_TAREFA} WHERE id = ? AND excluida_em IS NULL", (tarefa_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def _lembretes_ativos(conn, tarefa_ids: list[int] | None = None) -> dict[int, list[dict]]:
    sql = (
        "SELECT id, tarefa_id, title, due_at, recurrence, trigger_type, trigger_data, status FROM tasks "
        "WHERE tarefa_id IS NOT NULL AND status IN ('pending', 'scheduled')"
    )
    params: tuple = ()
    if tarefa_ids is not None:
        if not tarefa_ids:
            return {}
        sql += f" AND tarefa_id IN ({','.join('?' * len(tarefa_ids))})"
        params = tuple(tarefa_ids)
    por_tarefa: dict[int, list[dict]] = {}
    for row in conn.execute(sql + " ORDER BY due_at", params).fetchall():
        por_tarefa.setdefault(row["tarefa_id"], []).append(dict(row))
    return por_tarefa


def listar_tarefas(incluir_concluidas: bool = False) -> list[dict]:
    """Resumo pra lista — só o essencial do card, mais o que os filtros
    precisam. Detalhes completos ficam em detalhe_tarefa."""
    vincular_agendadas_soltas()
    conn = get_connection()
    filtro = "" if incluir_concluidas else " AND status != 'concluida'"
    tarefas = [dict(r) for r in conn.execute(f"{_SELECT_TAREFA} WHERE excluida_em IS NULL{filtro} ORDER BY id")]
    contagem = {
        r["tarefa_id"]: (r["total"], r["feitas"])
        for r in conn.execute(
            "SELECT tarefa_id, COUNT(*) AS total, SUM(concluida) AS feitas FROM tarefa_subtarefas GROUP BY tarefa_id"
        )
    }
    lembretes = _lembretes_ativos(conn)
    # Dependências ainda não concluídas — o card mostra "aguarda #N".
    aguardando: dict[int, list[int]] = {}
    for r in conn.execute(
        "SELECT d.tarefa_id, d.depende_de FROM tarefa_dependencias d JOIN tarefas_pessoais t ON t.id = d.depende_de "
        "WHERE t.status != 'concluida' AND t.excluida_em IS NULL ORDER BY d.depende_de"
    ):
        aguardando.setdefault(r["tarefa_id"], []).append(r["depende_de"])
    conn.close()
    agora = _agora_local()
    for t in tarefas:
        total, feitas = contagem.get(t["id"], (0, 0))
        t["subtarefas_total"] = total
        t["subtarefas_feitas"] = feitas or 0
        t["aguardando"] = aguardando.get(t["id"], [])
        t["atrasada"] = esta_atrasada(t, agora)
        proximos = lembretes.get(t["id"], [])
        t["lembrete"] = proximos[0] if proximos else None
    return tarefas


def listar_tarefas_pendentes() -> list[dict]:
    return listar_tarefas(incluir_concluidas=False)


def _descrever_mudanca(campo: str, antes, depois) -> str:
    if campo == "status":
        if depois == "concluida":
            return "Tarefa concluída"
        if antes == "concluida":
            return f"Tarefa reaberta ({STATUS[depois]})"
        return f"Status: {STATUS.get(antes, antes)} → {STATUS[depois]}"
    if campo == "prioridade":
        return f"Prioridade: {PRIORIDADES.get(antes, antes)} → {PRIORIDADES[depois]}"
    if campo == "prazo":
        if not depois:
            return "Prazo removido"
        if not antes:
            return f"Prazo definido: {formatar_prazo(depois)}"
        return f"Prazo: {formatar_prazo(antes)} → {formatar_prazo(depois)}"
    if campo == "categoria":
        if not depois:
            return "Categoria removida"
        return f"Categoria: {depois}" if not antes else f"Categoria: {antes} → {depois}"
    if campo == "titulo":
        return f"Título alterado: {depois}"
    return "Descrição atualizada"


def atualizar_tarefa(tarefa_id: int, **campos) -> dict:
    """Atualização parcial de qualquer propriedade. Cada campo que mudou de
    verdade vira um evento na timeline. Concluir cancela os lembretes ainda
    ativos da tarefa (senão um lembrete recorrente continuaria avisando de
    algo já feito). Devolve a tarefa atualizada."""
    atual = obter_tarefa(tarefa_id)
    if atual is None:
        raise LookupError(f"Tarefa #{tarefa_id} não existe.")

    novos: dict = {}
    if "titulo" in campos:
        titulo = (campos["titulo"] or "").strip()
        if not titulo:
            raise ValueError("A tarefa precisa de um título.")
        novos["titulo"] = titulo
    if "descricao" in campos:
        novos["descricao"] = campos["descricao"] or ""
    if "status" in campos:
        if campos["status"] not in STATUS:
            raise ValueError(f"Status inválido: {campos['status']}")
        novos["status"] = campos["status"]
    if "prioridade" in campos:
        if campos["prioridade"] not in PRIORIDADES:
            raise ValueError(f"Prioridade inválida: {campos['prioridade']}")
        novos["prioridade"] = campos["prioridade"]
    if "categoria" in campos:
        novos["categoria"] = (campos["categoria"] or "").strip() or None
    if "prazo" in campos:
        novos["prazo"] = normalizar_prazo(campos["prazo"])

    mudou = {k: v for k, v in novos.items() if atual[k] != v}
    if not mudou:
        return atual

    agora = _now()
    sets = {("texto" if k == "titulo" else k): v for k, v in mudou.items()}
    sets["atualizada_em"] = agora
    if "status" in mudou:
        sets["concluida"] = 1 if mudou["status"] == "concluida" else 0
        sets["concluida_em"] = agora if mudou["status"] == "concluida" else None

    conn = get_connection()
    conn.execute(
        f"UPDATE tarefas_pessoais SET {', '.join(f'{c} = ?' for c in sets)} WHERE id = ?",
        (*sets.values(), tarefa_id),
    )
    for campo, valor in mudou.items():
        antes = atual[campo]
        anterior = _evento_recente_do_campo(conn, tarefa_id, campo)
        if anterior is not None:
            # Edição em sequência do mesmo campo (escolher a data e logo
            # depois a hora do prazo, ajustar a descrição duas vezes) vira
            # UM evento, com o valor de antes da primeira edição.
            conn.execute("DELETE FROM tarefa_atualizacoes WHERE id = ?", (anterior["id"],))
            antes = (json.loads(anterior["dados"]) or {}).get("de", antes)
            if campo != "descricao" and antes == valor:
                continue  # voltou ao que era: nada a registrar
        _registrar(
            conn, tarefa_id, "evento", _descrever_mudanca(campo, antes, valor),
            {"tipo": campo, "de": antes, "para": valor} if campo != "descricao" else {"tipo": campo},
        )
    if mudou.get("status") == "concluida":
        _cancelar_lembretes(conn, tarefa_id, "tarefa concluída")
        for dependente in _dependentes(conn, tarefa_id):
            _registrar(
                conn, dependente["id"], "evento", f"Dependência concluída: #{tarefa_id} {atual['titulo']}",
                {"tipo": "dependencia_concluida", "tarefa": tarefa_id},
            )
    if "titulo" in mudou:
        # O aviso (push/toast) usa o título da linha de `tasks` — sem isso
        # o lembrete continuaria chegando com o nome antigo.
        conn.execute(
            "UPDATE tasks SET title = ? WHERE tarefa_id = ? AND status IN ('pending', 'scheduled')",
            (mudou["titulo"], tarefa_id),
        )
    conn.commit()
    conn.close()
    return obter_tarefa(tarefa_id)


_JANELA_JUNTAR_EVENTOS = timedelta(minutes=2)
_CAMPOS_QUE_JUNTAM = {"prazo", "titulo", "descricao", "categoria"}


def _evento_recente_do_campo(conn, tarefa_id: int, campo: str) -> dict | None:
    """O último item da timeline, se for uma mudança deste mesmo campo
    feita há pouco. Só os campos de texto/data — status e prioridade
    contam a história mesmo quando mudam rápido."""
    if campo not in _CAMPOS_QUE_JUNTAM:
        return None
    ultimo = conn.execute(
        "SELECT * FROM tarefa_atualizacoes WHERE tarefa_id = ? ORDER BY criado_em DESC, id DESC LIMIT 1", (tarefa_id,)
    ).fetchone()
    if ultimo is None or ultimo["tipo"] != "evento" or not ultimo["dados"]:
        return None
    if json.loads(ultimo["dados"]).get("tipo") != campo:
        return None
    if datetime.fromisoformat(_now()) - datetime.fromisoformat(ultimo["criado_em"]) > _JANELA_JUNTAR_EVENTOS:
        return None
    return dict(ultimo)


def _cancelar_lembretes(conn, tarefa_id: int, motivo: str) -> None:
    ativos = conn.execute(
        "SELECT id FROM tasks WHERE tarefa_id = ? AND status IN ('pending', 'scheduled')", (tarefa_id,)
    ).fetchall()
    if not ativos:
        return
    conn.execute(
        "UPDATE tasks SET status = 'cancelled' WHERE tarefa_id = ? AND status IN ('pending', 'scheduled')",
        (tarefa_id,),
    )
    texto = "Lembrete cancelado" if len(ativos) == 1 else f"{len(ativos)} lembretes cancelados"
    _registrar(conn, tarefa_id, "evento", f"{texto} ({motivo})", {"tipo": "lembrete_cancelado"})


def concluir_tarefa(tarefa_id: int) -> dict:
    return atualizar_tarefa(tarefa_id, status="concluida")


def excluir_tarefa(tarefa_id: int) -> None:
    """Exclusão lógica (excluida_em) — a linha, as subtarefas e o histórico
    ficam no banco; só somem da lista."""
    if obter_tarefa(tarefa_id) is None:
        raise LookupError(f"Tarefa #{tarefa_id} não existe.")
    conn = get_connection()
    _cancelar_lembretes(conn, tarefa_id, "tarefa excluída")
    _registrar(conn, tarefa_id, "evento", "Tarefa excluída", {"tipo": "excluida"})
    conn.execute("UPDATE tarefas_pessoais SET excluida_em = ? WHERE id = ?", (_now(), tarefa_id))
    conn.commit()
    conn.close()


# ── Subtarefas ──────────────────────────────────────────────────────────
def _obter_subtarefa(conn, subtarefa_id: int) -> dict:
    row = conn.execute("SELECT * FROM tarefa_subtarefas WHERE id = ?", (subtarefa_id,)).fetchone()
    if row is None:
        raise LookupError(f"Subtarefa #{subtarefa_id} não existe.")
    return dict(row)


def listar_subtarefas(tarefa_id: int) -> list[dict]:
    init_tarefas_db()
    conn = get_connection()
    rows = conn.execute("SELECT * FROM tarefa_subtarefas WHERE tarefa_id = ? ORDER BY id", (tarefa_id,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def adicionar_subtarefa(tarefa_id: int, texto: str) -> int:
    texto = (texto or "").strip()
    if not texto:
        raise ValueError("A subtarefa precisa de um texto.")
    if obter_tarefa(tarefa_id) is None:
        raise LookupError(f"Tarefa #{tarefa_id} não existe.")
    conn = get_connection()
    cur = conn.execute(
        "INSERT INTO tarefa_subtarefas (tarefa_id, texto, criado_em) VALUES (?, ?, ?)", (tarefa_id, texto, _now())
    )
    _registrar(conn, tarefa_id, "evento", f"Subtarefa adicionada: {texto}", {"tipo": "subtarefa_adicionada"})
    conn.execute("UPDATE tarefas_pessoais SET atualizada_em = ? WHERE id = ?", (_now(), tarefa_id))
    conn.commit()
    conn.close()
    return cur.lastrowid


def atualizar_subtarefa(subtarefa_id: int, texto: str | None = None, concluida: bool | None = None) -> dict:
    init_tarefas_db()
    conn = get_connection()
    try:
        sub = _obter_subtarefa(conn, subtarefa_id)
        if texto is not None:
            texto = texto.strip()
            if not texto:
                raise ValueError("A subtarefa precisa de um texto.")
            if texto != sub["texto"]:
                conn.execute("UPDATE tarefa_subtarefas SET texto = ? WHERE id = ?", (texto, subtarefa_id))
        if concluida is not None and bool(concluida) != bool(sub["concluida"]):
            conn.execute(
                "UPDATE tarefa_subtarefas SET concluida = ?, concluida_em = ? WHERE id = ?",
                (1 if concluida else 0, _now() if concluida else None, subtarefa_id),
            )
            nome = texto or sub["texto"]
            _registrar(
                conn, sub["tarefa_id"], "evento",
                f"Subtarefa concluída: {nome}" if concluida else f"Subtarefa reaberta: {nome}",
                {"tipo": "subtarefa_concluida" if concluida else "subtarefa_reaberta"},
            )
        conn.execute("UPDATE tarefas_pessoais SET atualizada_em = ? WHERE id = ?", (_now(), sub["tarefa_id"]))
        conn.commit()
        return _obter_subtarefa(conn, subtarefa_id)
    finally:
        conn.close()


def remover_subtarefa(subtarefa_id: int) -> None:
    init_tarefas_db()
    conn = get_connection()
    try:
        sub = _obter_subtarefa(conn, subtarefa_id)
        conn.execute("DELETE FROM tarefa_subtarefas WHERE id = ?", (subtarefa_id,))
        _registrar(conn, sub["tarefa_id"], "evento", f"Subtarefa removida: {sub['texto']}", {"tipo": "subtarefa_removida"})
        conn.commit()
    finally:
        conn.close()


# ── Comentários (atualizações manuais) ──────────────────────────────────
def adicionar_comentario(tarefa_id: int, texto: str) -> int:
    texto = (texto or "").strip()
    if not texto:
        raise ValueError("O comentário está vazio.")
    if obter_tarefa(tarefa_id) is None:
        raise LookupError(f"Tarefa #{tarefa_id} não existe.")
    conn = get_connection()
    comentario_id = _registrar(conn, tarefa_id, "comentario", texto)
    conn.execute("UPDATE tarefas_pessoais SET atualizada_em = ? WHERE id = ?", (_now(), tarefa_id))
    conn.commit()
    conn.close()
    return comentario_id


def _obter_comentario(conn, comentario_id: int) -> dict:
    row = conn.execute(
        "SELECT * FROM tarefa_atualizacoes WHERE id = ? AND tipo = 'comentario'", (comentario_id,)
    ).fetchone()
    if row is None:
        raise LookupError(f"Comentário #{comentario_id} não existe.")
    return dict(row)


def editar_comentario(comentario_id: int, texto: str) -> dict:
    texto = (texto or "").strip()
    if not texto:
        raise ValueError("O comentário está vazio.")
    init_tarefas_db()
    conn = get_connection()
    try:
        _obter_comentario(conn, comentario_id)  # eventos automáticos não são editáveis
        conn.execute(
            "UPDATE tarefa_atualizacoes SET texto = ?, editado_em = ? WHERE id = ?", (texto, _now(), comentario_id)
        )
        conn.commit()
        return _obter_comentario(conn, comentario_id)
    finally:
        conn.close()


def apagar_comentario(comentario_id: int) -> None:
    init_tarefas_db()
    conn = get_connection()
    try:
        _obter_comentario(conn, comentario_id)
        conn.execute("DELETE FROM tarefa_atualizacoes WHERE id = ?", (comentario_id,))
        conn.execute(
            "UPDATE tarefa_anexos SET removido_em = ? WHERE atualizacao_id = ? AND removido_em IS NULL",
            (_now(), comentario_id),
        )
        conn.commit()
    finally:
        conn.close()


# ── Anexos ──────────────────────────────────────────────────────────────
def _nome_seguro(nome: str) -> str:
    """Só o nome do arquivo (sem pasta) e sem caractere que o Windows
    recusa — o nome original continua guardado no banco pra mostrar."""
    nome = Path(nome or "arquivo").name.strip() or "arquivo"
    nome = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", nome)
    return nome[-120:]


def _checar_destino_do_anexo(conn, tarefa_id: int, atualizacao_id: int | None) -> None:
    if obter_tarefa(tarefa_id) is None:
        raise LookupError(f"Tarefa #{tarefa_id} não existe.")
    if atualizacao_id is not None:
        com = _obter_comentario(conn, atualizacao_id)
        if com["tarefa_id"] != tarefa_id:
            raise ValueError("Esse comentário é de outra tarefa.")


def adicionar_anexo_arquivo(
    tarefa_id: int, nome: str, conteudo: bytes, mime: str | None = None, atualizacao_id: int | None = None
) -> int:
    if not conteudo:
        raise ValueError("O arquivo está vazio.")
    if len(conteudo) > TAMANHO_MAXIMO_ANEXO:
        raise ValueError(f"Arquivo grande demais (máximo {TAMANHO_MAXIMO_ANEXO // (1024 * 1024)} MB).")
    init_tarefas_db()
    conn = get_connection()
    try:
        _checar_destino_do_anexo(conn, tarefa_id, atualizacao_id)
        nome = (nome or "arquivo").strip() or "arquivo"
        # Prefixo aleatório: dois anexos com o mesmo nome não se sobrescrevem.
        relativo = Path(str(tarefa_id)) / f"{uuid.uuid4().hex[:10]}_{_nome_seguro(nome)}"
        destino = pasta_anexos() / relativo
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(conteudo)
        cur = conn.execute(
            "INSERT INTO tarefa_anexos (tarefa_id, atualizacao_id, tipo, nome, caminho, tamanho, mime, criado_em) "
            "VALUES (?, ?, 'arquivo', ?, ?, ?, ?, ?)",
            (tarefa_id, atualizacao_id, nome, relativo.as_posix(), len(conteudo), mime, _now()),
        )
        if atualizacao_id is None:  # anexo de comentário já aparece dentro do comentário
            _registrar(conn, tarefa_id, "evento", f"Anexo adicionado: {nome}", {"tipo": "anexo_adicionado"})
        conn.execute("UPDATE tarefas_pessoais SET atualizada_em = ? WHERE id = ?", (_now(), tarefa_id))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def adicionar_anexo_link(tarefa_id: int, url: str, nome: str | None = None, atualizacao_id: int | None = None) -> int:
    url = (url or "").strip()
    if not re.match(r"^https?://\S+$", url, re.IGNORECASE):
        raise ValueError("Link inválido — precisa começar com http:// ou https://.")
    nome = (nome or "").strip() or url
    init_tarefas_db()
    conn = get_connection()
    try:
        _checar_destino_do_anexo(conn, tarefa_id, atualizacao_id)
        cur = conn.execute(
            "INSERT INTO tarefa_anexos (tarefa_id, atualizacao_id, tipo, nome, url, criado_em) VALUES (?, ?, 'link', ?, ?, ?)",
            (tarefa_id, atualizacao_id, nome, url, _now()),
        )
        if atualizacao_id is None:
            _registrar(conn, tarefa_id, "evento", f"Link adicionado: {nome}", {"tipo": "anexo_adicionado"})
        conn.execute("UPDATE tarefas_pessoais SET atualizada_em = ? WHERE id = ?", (_now(), tarefa_id))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _anexos(conn, tarefa_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id, tarefa_id, atualizacao_id, tipo, nome, url, tamanho, mime, criado_em FROM tarefa_anexos "
        "WHERE tarefa_id = ? AND removido_em IS NULL ORDER BY id",
        (tarefa_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def obter_anexo(anexo_id: int) -> dict:
    """Com `arquivo` = caminho absoluto no disco (só pra rota de download)."""
    init_tarefas_db()
    conn = get_connection()
    row = conn.execute("SELECT * FROM tarefa_anexos WHERE id = ? AND removido_em IS NULL", (anexo_id,)).fetchone()
    conn.close()
    if row is None:
        raise LookupError(f"Anexo #{anexo_id} não existe.")
    anexo = dict(row)
    anexo["arquivo"] = pasta_anexos() / anexo["caminho"] if anexo["caminho"] else None
    return anexo


def remover_anexo(anexo_id: int) -> int:
    """Some da tarefa, mas o arquivo continua na pasta (nada é apagado do
    disco por um toque). Devolve o id da tarefa."""
    anexo = obter_anexo(anexo_id)
    conn = get_connection()
    conn.execute("UPDATE tarefa_anexos SET removido_em = ? WHERE id = ?", (_now(), anexo_id))
    if anexo["atualizacao_id"] is None:
        _registrar(conn, anexo["tarefa_id"], "evento", f"Anexo removido: {anexo['nome']}", {"tipo": "anexo_removido"})
    conn.commit()
    conn.close()
    return anexo["tarefa_id"]


# ── Dependências ────────────────────────────────────────────────────────
# "A depende de B" = A só deveria andar depois de B concluída. Só informa
# (card mostra "aguarda #B", conclusão de B aparece na timeline de A) —
# o status de A não muda sozinho; quem decide é o Pedro.
def _dependencias(conn, tarefa_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT t.id, t.texto AS titulo, t.status FROM tarefa_dependencias d "
        "JOIN tarefas_pessoais t ON t.id = d.depende_de WHERE d.tarefa_id = ? AND t.excluida_em IS NULL ORDER BY t.id",
        (tarefa_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def _dependentes(conn, tarefa_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT t.id, t.texto AS titulo, t.status FROM tarefa_dependencias d "
        "JOIN tarefas_pessoais t ON t.id = d.tarefa_id WHERE d.depende_de = ? AND t.excluida_em IS NULL ORDER BY t.id",
        (tarefa_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def _cria_ciclo(conn, tarefa_id: int, depende_de: int) -> bool:
    """Se `depende_de` já depende (direta ou indiretamente) de `tarefa_id`,
    a nova ligação fecha um ciclo — nenhuma das duas poderia começar."""
    visitar, vistos = [depende_de], set()
    while visitar:
        atual = visitar.pop()
        if atual == tarefa_id:
            return True
        if atual in vistos:
            continue
        vistos.add(atual)
        visitar.extend(
            r["depende_de"] for r in conn.execute("SELECT depende_de FROM tarefa_dependencias WHERE tarefa_id = ?", (atual,))
        )
    return False


def adicionar_dependencia(tarefa_id: int, depende_de: int) -> None:
    if tarefa_id == depende_de:
        raise ValueError("Uma tarefa não pode depender dela mesma.")
    if obter_tarefa(tarefa_id) is None:
        raise LookupError(f"Tarefa #{tarefa_id} não existe.")
    outra = obter_tarefa(depende_de)
    if outra is None:
        raise LookupError(f"Tarefa #{depende_de} não existe.")
    conn = get_connection()
    try:
        ja = conn.execute(
            "SELECT 1 FROM tarefa_dependencias WHERE tarefa_id = ? AND depende_de = ?", (tarefa_id, depende_de)
        ).fetchone()
        if ja:
            return
        if _cria_ciclo(conn, tarefa_id, depende_de):
            raise ValueError(f"A #{depende_de} já depende desta tarefa — as duas ficariam esperando uma pela outra.")
        conn.execute(
            "INSERT INTO tarefa_dependencias (tarefa_id, depende_de, criado_em) VALUES (?, ?, ?)",
            (tarefa_id, depende_de, _now()),
        )
        _registrar(
            conn, tarefa_id, "evento", f"Depende de #{depende_de} {outra['titulo']}",
            {"tipo": "dependencia_adicionada", "tarefa": depende_de},
        )
        conn.commit()
    finally:
        conn.close()


def remover_dependencia(tarefa_id: int, depende_de: int) -> None:
    init_tarefas_db()
    conn = get_connection()
    try:
        cur = conn.execute(
            "DELETE FROM tarefa_dependencias WHERE tarefa_id = ? AND depende_de = ?", (tarefa_id, depende_de)
        )
        if cur.rowcount == 0:
            raise LookupError(f"A tarefa #{tarefa_id} não depende da #{depende_de}.")
        outra = conn.execute("SELECT texto FROM tarefas_pessoais WHERE id = ?", (depende_de,)).fetchone()
        _registrar(
            conn, tarefa_id, "evento", f"Dependência removida: #{depende_de} {outra['texto'] if outra else ''}".rstrip(),
            {"tipo": "dependencia_removida", "tarefa": depende_de},
        )
        conn.commit()
    finally:
        conn.close()


def timeline(tarefa_id: int) -> list[dict]:
    init_tarefas_db()
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM tarefa_atualizacoes WHERE tarefa_id = ? ORDER BY criado_em, id", (tarefa_id,)
    ).fetchall()
    conn.close()
    itens = []
    for r in rows:
        item = dict(r)
        item["dados"] = json.loads(item["dados"]) if item["dados"] else None
        itens.append(item)
    return itens


def detalhe_tarefa(tarefa_id: int) -> dict | None:
    tarefa = obter_tarefa(tarefa_id)
    if tarefa is None:
        return None
    tarefa["atrasada"] = esta_atrasada(tarefa)
    tarefa["subtarefas"] = listar_subtarefas(tarefa_id)
    tarefa["timeline"] = timeline(tarefa_id)
    conn = get_connection()
    tarefa["lembretes"] = _lembretes_ativos(conn, [tarefa_id]).get(tarefa_id, [])
    anexos = _anexos(conn, tarefa_id)
    tarefa["dependencias"] = _dependencias(conn, tarefa_id)
    tarefa["bloqueia"] = _dependentes(conn, tarefa_id)
    conn.close()
    tarefa["anexos"] = [a for a in anexos if a["atualizacao_id"] is None]
    por_comentario: dict[int, list[dict]] = {}
    for a in anexos:
        if a["atualizacao_id"] is not None:
            por_comentario.setdefault(a["atualizacao_id"], []).append(a)
    for item in tarefa["timeline"]:
        if item["tipo"] == "comentario":
            item["anexos"] = por_comentario.get(item["id"], [])
    return tarefa


def categorias_em_uso() -> list[str]:
    """Padrão + as personalizadas que o Pedro já usou, pra sugestão na tela."""
    init_tarefas_db()
    conn = get_connection()
    usadas = [
        r["categoria"]
        for r in conn.execute(
            "SELECT DISTINCT categoria FROM tarefas_pessoais WHERE categoria IS NOT NULL AND excluida_em IS NULL"
        )
    ]
    conn.close()
    return CATEGORIAS_PADRAO + sorted(c for c in usadas if c not in CATEGORIAS_PADRAO)
