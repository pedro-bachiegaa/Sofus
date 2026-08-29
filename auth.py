import hashlib
import secrets
import subprocess
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request

from config import SOFOS_MOBILE_PIN, SOFOS_SESSION_TTL_DAYS
from db import get_connection


def _tailscale_ip_proprio() -> str | None:
    # Desde que o servidor passou a exigir HTTPS (Web Push, ver push.py), o
    # próprio widget (static/widget/main.js) chama o domino/cartas pelo
    # nome MagicDNS em vez de 127.0.0.1 — é o único jeito de bater com o
    # nome do certificado. Isso faz a chamada sair e voltar pela interface
    # do Tailscale, então request.client.host chega como o IP Tailscale da
    # própria máquina, não mais "127.0.0.1". Confiar nesse IP específico é
    # seguro: ninguém no tailnet consegue forjar pacote como se viesse dele
    # (autenticado por WireGuard), só a própria máquina pode ser ele.
    try:
        resultado = subprocess.run(
            ["tailscale", "ip", "-4"], capture_output=True, text=True, timeout=3
        )
        ip = resultado.stdout.strip()
        return ip or None
    except Exception:
        return None


LOOPBACK_ADDRESSES = {"127.0.0.1", "::1"}
_ip_tailscale_proprio = _tailscale_ip_proprio()
if _ip_tailscale_proprio:
    LOOPBACK_ADDRESSES.add(_ip_tailscale_proprio)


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
    # Requests made from the PC itself — either literally 127.0.0.1/::1, or
    # (since HTTPS became mandatory) the machine's own Tailscale IP, see
    # _tailscale_ip_proprio above — are already behind the same trust
    # boundary the whole app has relied on since before this feature
    # existed: physical access to the machine. Only requests arriving from
    # a genuinely different device on the tailnet need a session token.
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
