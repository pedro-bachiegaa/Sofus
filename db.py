import sqlite3
from datetime import datetime, timezone

from config import DB_PATH


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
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
