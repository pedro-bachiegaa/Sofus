# ============================================================
#  GROQ_CHAVES.PY — Chave principal do Groq + reservas
#
#  Todas as chamadas à API do Groq passam por post(): usa a chave
#  principal (GROQ_API_KEY) e, se ela bater no limite de uso (429) ou for
#  recusada (401/403), tenta a próxima de GROQ_API_KEYS_EXTRA (separadas
#  por vírgula no .env). Uma chave que bateu no limite descansa até o
#  tempo que o Groq mandou esperar, pra não pagar uma chamada perdida
#  toda vez; se todas estiverem limitadas, devolve a última resposta e
#  quem chamou decide (esperar, cair pro Ollama local...).
# ============================================================

import re
import threading
import time

import requests

from config import GROQ_API_KEY, GROQ_API_KEYS_EXTRA

CHAVES = [k for k in [GROQ_API_KEY, *(c.strip() for c in GROQ_API_KEYS_EXTRA.split(","))] if k]

_DESCANSO_PADRAO = 60.0  # s, quando o Groq não diz quanto esperar
_descansa_ate: dict[str, float] = {}
_lock = threading.Lock()


def _descanso(resp: requests.Response) -> float:
    espera = resp.headers.get("retry-after")
    if espera:
        try:
            return float(espera)
        except ValueError:
            pass
    achou = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", resp.text)
    if achou:
        return float(achou.group(1) or 0) * 60 + float(achou.group(2))
    return _DESCANSO_PADRAO


def post(url: str, headers: dict | None = None, **kwargs) -> requests.Response:
    agora = time.monotonic()
    with _lock:
        livres = [k for k in CHAVES if _descansa_ate.get(k, 0) <= agora]
    ordem = livres + [k for k in CHAVES if k not in livres]  # as descansando ficam por último
    resp = None
    for chave in ordem:
        resp = requests.post(url, headers={**(headers or {}), "Authorization": f"Bearer {chave}"}, **kwargs)
        if resp.status_code == 429:
            with _lock:
                _descansa_ate[chave] = time.monotonic() + _descanso(resp)
            continue
        if resp.status_code in (401, 403):
            print(f"[GROQ] chave final ...{chave[-4:]} recusada ({resp.status_code}), tentando a próxima")
            continue
        return resp
    if resp is None:
        raise RuntimeError("Nenhuma chave do Groq configurada.")
    return resp
