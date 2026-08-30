import sqlite3
from datetime import datetime, timezone

from config import DB_PATH


def get_connection() -> sqlite3.Connection:
    # timeout=10: sem isso, o padrão do sqlite3 é falhar IMEDIATAMENTE com
    # "database is locked" se outro processo tiver uma escrita em
    # andamento no exato instante — real desde que o widget.py ganhou uma
    # thread de fundo escrevendo no mesmo banco (lembretes/contas fixas/
    # agenda) a cada minuto, rodando num processo separado do servidor
    # mobile. Com timeout, o sqlite3 espera e tenta de novo em vez de
    # explodir na primeira colisão.
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def save_message(role: str, content: str) -> None:
    conn = get_connection()
    conn.execute(
        "INSERT INTO messages (role, content, created_at) VALUES (?, ?, ?)",
        (role, content, _now()),
    )
    conn.commit()
    conn.close()


def get_all_messages() -> list[dict]:
    conn = get_connection()
    rows = conn.execute("SELECT role, content FROM messages ORDER BY id ASC").fetchall()
    conn.close()
    return [{"role": row["role"], "content": row["content"]} for row in rows]


def save_memory(content: str) -> None:
    conn = get_connection()
    conn.execute(
        "INSERT INTO memories (content, created_at) VALUES (?, ?)",
        (content, _now()),
    )
    conn.commit()
    conn.close()


def get_all_memories() -> list[str]:
    conn = get_connection()
    rows = conn.execute("SELECT content FROM memories ORDER BY id ASC").fetchall()
    conn.close()
    return [row["content"] for row in rows]


def count_messages() -> int:
    conn = get_connection()
    count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    conn.close()
    return count


def count_memories() -> int:
    conn = get_connection()
    count = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    conn.close()
    return count


def init_access_log_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS access_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            occurred_at TEXT NOT NULL,
            identity TEXT NOT NULL,
            source_ip TEXT,
            action TEXT NOT NULL,
            detail TEXT,
            success INTEGER NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def log_access(identity: str, source_ip: str | None, action: str, detail: str, success: bool) -> None:
    conn = get_connection()
    conn.execute(
        "INSERT INTO access_log (occurred_at, identity, source_ip, action, detail, success) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (_now(), identity, source_ip, action, detail, int(success)),
    )
    conn.commit()
    conn.close()


def init_downloads_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS downloads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tipo TEXT NOT NULL,
            site TEXT NOT NULL,
            url TEXT NOT NULL,
            pasta TEXT NOT NULL,
            arquivos TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def registrar_download(tipo: str, site: str, url: str, pasta: str, arquivos: list[str]) -> None:
    """tipo: "vídeo" ou "galeria". pasta: caminho relativo mostrado ao
    usuário (ex: "Videos/YouTube"). arquivos: nomes dos arquivos baixados
    nessa chamada. init_downloads_db() é chamado aqui (não só uma vez no
    app.py) porque widget.py roda sozinho, sem passar pela inicialização
    do servidor."""
    init_downloads_db()
    conn = get_connection()
    conn.execute(
        "INSERT INTO downloads (tipo, site, url, pasta, arquivos, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (tipo, site, url, pasta, "\n".join(arquivos), _now()),
    )
    conn.commit()
    conn.close()


def get_downloads_recentes(limite: int = 15) -> list[dict]:
    init_downloads_db()  # pode ser a primeira chamada da sessão, antes de qualquer download real
    conn = get_connection()
    rows = conn.execute(
        "SELECT tipo, site, pasta, arquivos, created_at FROM downloads ORDER BY id DESC LIMIT ?",
        (limite,),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def init_lembretes_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS lembretes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            texto TEXT NOT NULL,
            quando TEXT NOT NULL,
            criado_em TEXT NOT NULL,
            notificado_desktop INTEGER NOT NULL DEFAULT 0,
            confirmado_mobile INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    # ADD COLUMN em cima de CREATE TABLE IF NOT EXISTS porque o banco do
    # Pedro já tinha a tabela `lembretes` antes do Web Push existir — sem
    # isso, quem já usava lembretes ficaria com um banco desatualizado pra
    # sempre (CREATE TABLE IF NOT EXISTS não altera tabela já existente).
    try:
        conn.execute("ALTER TABLE lembretes ADD COLUMN push_notificado INTEGER NOT NULL DEFAULT 0")
    except sqlite3.OperationalError:
        pass  # coluna já existe
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS push_subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            endpoint TEXT NOT NULL UNIQUE,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            criado_em TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


# `quando` é sempre horário LOCAL sem timezone (ex: "2026-08-28T15:00:00"),
# não UTC como `criado_em` — é o que o Pedro disse ("às 15h"), comparado
# direto contra datetime.now() local em lembretes.py. Único usuário, única
# máquina, então não vale a complexidade de converter timezone aqui.
def criar_lembrete(texto: str, quando_iso: str) -> int:
    init_lembretes_db()  # widget.py roda sozinho, sem passar pela inicialização do servidor
    conn = get_connection()
    cursor = conn.execute(
        "INSERT INTO lembretes (texto, quando, criado_em) VALUES (?, ?, ?)",
        (texto, quando_iso, _now()),
    )
    conn.commit()
    novo_id = cursor.lastrowid
    conn.close()
    return novo_id


def listar_lembretes_pendentes_desktop(agora_iso: str) -> list[dict]:
    """Lembretes cujo horário já chegou e ainda não geraram o toast do
    Windows — widget.py chama isso periodicamente."""
    init_lembretes_db()
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, texto, quando FROM lembretes "
        "WHERE notificado_desktop = 0 AND quando <= ? ORDER BY quando ASC",
        (agora_iso,),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def marcar_notificado_desktop(lembrete_id: int) -> None:
    conn = get_connection()
    conn.execute("UPDATE lembretes SET notificado_desktop = 1 WHERE id = ?", (lembrete_id,))
    conn.commit()
    conn.close()


def listar_lembretes_pendentes_push() -> list[dict]:
    """Lembretes que ainda não mandaram Web Push — lembretes.py confere em
    Python se já bateu a antecedência (quando - LEMBRETE_ANTECEDENCIA_PUSH_
    MINUTOS <= agora), mais simples que fazer aritmética de data no SQL."""
    init_lembretes_db()
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, texto, quando FROM lembretes "
        "WHERE push_notificado = 0 AND confirmado_mobile = 0 ORDER BY quando ASC"
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def marcar_push_notificado(lembrete_id: int) -> None:
    conn = get_connection()
    conn.execute("UPDATE lembretes SET push_notificado = 1 WHERE id = ?", (lembrete_id,))
    conn.commit()
    conn.close()


def salvar_subscription_push(endpoint: str, p256dh: str, auth: str) -> None:
    """INSERT OR REPLACE pelo endpoint — cada dispositivo/navegador gera um
    endpoint próprio, então recadastrar (ex: depois de limpar dados do
    navegador) só atualiza a linha em vez de duplicar."""
    init_lembretes_db()
    conn = get_connection()
    conn.execute(
        "INSERT INTO push_subscriptions (endpoint, p256dh, auth, criado_em) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(endpoint) DO UPDATE SET p256dh = excluded.p256dh, auth = excluded.auth",
        (endpoint, p256dh, auth, _now()),
    )
    conn.commit()
    conn.close()


def listar_subscriptions_push() -> list[dict]:
    init_lembretes_db()
    conn = get_connection()
    rows = conn.execute("SELECT endpoint, p256dh, auth FROM push_subscriptions").fetchall()
    conn.close()
    return [dict(row) for row in rows]


def remover_subscription_push(endpoint: str) -> None:
    """Chamado quando o navegador devolve 404/410 pro endpoint — a
    inscrição expirou ou foi revogada do lado do navegador, então não
    adianta tentar de novo."""
    conn = get_connection()
    conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))
    conn.commit()
    conn.close()


def listar_lembretes_pendentes(limite: int = 20) -> list[dict]:
    """TODOS os lembretes ainda não confirmados — futuros e vencidos
    juntos, ordenados por data. Usado por "quais são meus lembretes"
    (widget) e pela lista de lembretes do /mobile, que marca visualmente
    os já vencidos comparando `quando` com a hora atual."""
    init_lembretes_db()
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, texto, quando FROM lembretes "
        "WHERE confirmado_mobile = 0 ORDER BY quando ASC LIMIT ?",
        (limite,),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def confirmar_lembrete_mobile(lembrete_id: int) -> None:
    conn = get_connection()
    conn.execute("UPDATE lembretes SET confirmado_mobile = 1 WHERE id = ?", (lembrete_id,))
    conn.commit()
    conn.close()


def init_resumo_diario_db() -> None:
    conn = get_connection()
    conn.execute(
        "CREATE TABLE IF NOT EXISTS resumo_diario (id INTEGER PRIMARY KEY CHECK (id = 1), ultima_data TEXT)"
    )
    conn.commit()
    conn.close()


def resumo_ja_dado_hoje(hoje_iso: str) -> bool:
    """hoje_iso no formato YYYY-MM-DD — usado pelo resumo.py pra só falar
    o resumo do dia uma vez, mesmo reiniciando o widget várias vezes no
    mesmo dia (comum durante desenvolvimento)."""
    init_resumo_diario_db()
    conn = get_connection()
    row = conn.execute("SELECT ultima_data FROM resumo_diario WHERE id = 1").fetchone()
    conn.close()
    return row is not None and row["ultima_data"] == hoje_iso


def marcar_resumo_dado(hoje_iso: str) -> None:
    init_resumo_diario_db()
    conn = get_connection()
    conn.execute(
        "INSERT INTO resumo_diario (id, ultima_data) VALUES (1, ?) "
        "ON CONFLICT(id) DO UPDATE SET ultima_data = excluded.ultima_data",
        (hoje_iso,),
    )
    conn.commit()
    conn.close()


# ── Lista de tarefas sem prazo (tarefas_pessoais.py) ─────────────────────
# Diferente de lembretes.py: sem hora nenhuma, só "adiciona/tira da
# lista" — cobre o "lembra que X" que o lembretes.py rejeita de propósito
# por não ter horário (ver eh_pedido_de_lembrete).


def init_tarefas_pessoais_db() -> None:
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
    conn.commit()
    conn.close()


def adicionar_tarefa(texto: str) -> int:
    init_tarefas_pessoais_db()
    conn = get_connection()
    cursor = conn.execute(
        "INSERT INTO tarefas_pessoais (texto, criado_em) VALUES (?, ?)",
        (texto, _now()),
    )
    conn.commit()
    novo_id = cursor.lastrowid
    conn.close()
    return novo_id


def listar_tarefas_pendentes(limite: int = 50) -> list[dict]:
    init_tarefas_pessoais_db()
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, texto FROM tarefas_pessoais WHERE concluida = 0 ORDER BY id ASC LIMIT ?",
        (limite,),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def concluir_tarefa(tarefa_id: int) -> None:
    conn = get_connection()
    conn.execute("UPDATE tarefas_pessoais SET concluida = 1 WHERE id = ?", (tarefa_id,))
    conn.commit()
    conn.close()
