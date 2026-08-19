import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request

from config import SOFOS_MOBILE_PIN, SOFOS_SESSION_TTL_DAYS
from db import get_connection

LOOPBACK_ADDRESSES = {"127.0.0.1", "::1"}


def init_auth_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token_hash TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            last_used_at TEXT NOT NULL,
            revoked INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.commit()
    conn.close()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_pin(pin: str) -> bool:
    # Fail closed: an unset PIN must never be satisfiable (an empty
    # submitted pin should not "match" an empty configured one).
    if not SOFOS_MOBILE_PIN:
        return False
    # constant-time compare — a naive `==` leaks timing info about how many
    # leading characters matched, which matters for a secret this short.
    return secrets.compare_digest(pin, SOFOS_MOBILE_PIN)


def create_session() -> str:
    token = secrets.token_urlsafe(32)
    now = _now()
    expires_at = now + timedelta(days=SOFOS_SESSION_TTL_DAYS)

    conn = get_connection()
    conn.execute(
        "INSERT INTO sessions (token_hash, created_at, expires_at, last_used_at) VALUES (?, ?, ?, ?)",
        (_hash_token(token), now.isoformat(), expires_at.isoformat(), now.isoformat()),
    )
    conn.commit()
    conn.close()

    return token


def _validate_token(token: str) -> bool:
    conn = get_connection()
    row = conn.execute(
        "SELECT expires_at, revoked FROM sessions WHERE token_hash = ?",
        (_hash_token(token),),
    ).fetchone()

    if row is None or row["revoked"] or datetime.fromisoformat(row["expires_at"]) < _now():
        conn.close()
        return False

    conn.execute(
        "UPDATE sessions SET last_used_at = ? WHERE token_hash = ?",
        (_now().isoformat(), _hash_token(token)),
    )
    conn.commit()
    conn.close()
    return True


def _is_loopback(request: Request) -> bool:
    # Requests made from the PC itself (the existing desktop UI at
    # localhost:8000) are already behind the same trust boundary the whole
    # app has relied on since before this feature existed — physical access
    # to the machine. Only requests arriving from elsewhere (the Tailscale
    # interface, in particular) need a session token.
    host = request.client.host if request.client else None
    return host in LOOPBACK_ADDRESSES


def require_auth(request: Request) -> None:
    if _is_loopback(request):
        return

    token = None
    auth_header = request.headers.get("authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[len("Bearer ") :]
    if not token:
        token = request.cookies.get("sofos_session")

    if not token or not _validate_token(token):
        raise HTTPException(status_code=401, detail="Não autenticado.")
