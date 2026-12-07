"""Onde o Pedro está.

Duas fontes, ambas gravam na mesma linha do banco (a mais nova vale):
- o /mobile, quando a mensagem fala de lugar (static/mobile/main.js);
- o iCloud ("Buscar"), com o celular no bolso — só quando há lembrete de
  lugar ativo (lugares.checar). Precisa do pacote pyicloud e de um login
  feito uma vez com scripts/icloud_login.py na máquina do servidor.

A sessão do iCloud fica em %LOCALAPPDATA%\\Sofos\\icloud, fora do OneDrive,
e a senha no cofre do Windows (keyring) — nunca em arquivo do projeto.
Só o aparelho de SOFOS_ICLOUD_APARELHO é lido, nunca os da família.
"""

import os
import time
from pathlib import Path

from db import get_connection

PASTA_SESSAO = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "Sofos" / "icloud"
IDADE_MAXIMA = 10 * 60  # posição mais velha que isso não serve

_servico = None
_ultima_falha = 0.0


def _conn():
    conn = get_connection()
    conn.execute(
        "CREATE TABLE IF NOT EXISTS localizacao_atual "
        "(id INTEGER PRIMARY KEY CHECK (id = 1), lat REAL, lon REAL, quando REAL)"
    )
    return conn


def registrar(lat: float, lon: float, quando: float | None = None) -> None:
    quando = quando or time.time()
    conn = _conn()
    conn.execute(
        "INSERT INTO localizacao_atual (id, lat, lon, quando) VALUES (1, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET lat = excluded.lat, lon = excluded.lon, "
        "quando = excluded.quando WHERE excluded.quando >= localizacao_atual.quando",
        (lat, lon, quando),
    )
    conn.commit()
    conn.close()


def ultima(idade_maxima: float = IDADE_MAXIMA) -> tuple[float, float] | None:
    conn = _conn()
    linha = conn.execute("SELECT lat, lon, quando FROM localizacao_atual WHERE id = 1").fetchone()
    conn.close()
    if linha is None or time.time() - linha["quando"] > idade_maxima:
        return None
    return linha["lat"], linha["lon"]


def icloud_configurado() -> bool:
    return bool(os.getenv("SOFOS_ICLOUD_EMAIL"))


def atualizar_pelo_icloud() -> bool:
    """Lê a posição do iPhone e grava. False se não der (sem configurar,
    sessão vencida, celular sem sinal)."""
    global _servico, _ultima_falha
    if not icloud_configurado() or time.time() - _ultima_falha < 15 * 60:
        return False
    try:
        if _servico is None:
            from pyicloud import PyiCloudService  # opcional: só no servidor

            servico = PyiCloudService(os.environ["SOFOS_ICLOUD_EMAIL"], cookie_directory=str(PASTA_SESSAO),
                                      with_family=False, refresh_interval=None)
            if servico.requires_2fa:
                raise RuntimeError("sessão vencida — rode scripts/icloud_login.py de novo")
            _servico = servico
        nome = os.getenv("SOFOS_ICLOUD_APARELHO", "")
        aparelhos = _servico.devices
        aparelhos.refresh(locate=True)  # pede uma posição nova ao celular
        posicao = next(d for d in aparelhos if d["name"] == nome).location
        if not posicao:
            return False
        registrar(posicao["latitude"], posicao["longitude"], posicao["timeStamp"] / 1000)
        return True
    except Exception as exc:
        # Espera antes de tentar de novo: insistir num login recusado pode
        # travar a conta da Apple.
        _servico = None
        _ultima_falha = time.time()
        print(f"[localizacao] iCloud falhou: {exc!r}")
        return False
