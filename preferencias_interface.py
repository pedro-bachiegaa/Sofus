"""Preferências da interface desktop (widget + mascote): sempre no topo,
posição do mascote etc.

Ficam em %LOCALAPPDATA%\\Sofos\\interface.json — fora do OneDrive de
propósito: posição na tela é de cada máquina/monitor, não faz sentido
sincronizar entre o PC e o notebook.
"""

import json
import os
import threading
from pathlib import Path

_ARQUIVO = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Sofos" / "interface.json"

_PADRAO = {
    "widget_sempre_no_topo": True,   # comportamento de sempre do widget
    "mascote_sempre_no_topo": True,
    "mascote_x": None,               # None = canto inferior direito
    "mascote_y": None,
}

_lock = threading.Lock()


def carregar() -> dict:
    try:
        dados = json.loads(_ARQUIVO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        dados = {}
    return {**_PADRAO, **{k: v for k, v in dados.items() if k in _PADRAO}}


def salvar(**mudancas) -> dict:
    with _lock:
        dados = {**carregar(), **mudancas}
        _ARQUIVO.parent.mkdir(parents=True, exist_ok=True)
        _ARQUIVO.write_text(json.dumps(dados, indent=2), encoding="utf-8")
    return dados
