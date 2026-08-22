"""Histórico de downloads (downloads.py/yt-dlp e galeria.py/gallery-dl) —
guardado em db.py (tabela downloads) pra você conseguir responder "onde
baixou isso" mesmo fora da janela de histórico de conversa recente.

Mesmo padrão de gating de consciencia.py: só entra no prompt de sistema
quando a pergunta é mesmo sobre downloads passados — incluir sempre custaria
tokens à toa em toda mensagem comum."""

import re
from datetime import datetime

from db import get_downloads_recentes

_PERGUNTA_DOWNLOAD_PATTERN = re.compile(
    r"\b(onde|cad[eê])\b.{0,30}\bbaix\w*\b"
    r"|\bbaix\w*\b.{0,30}\b(onde|cad[eê])\b"
    r"|\b(hist[oó]rico|últimos?)\s+(de\s+)?downloads?\b"
    r"|\bo que\b.{0,15}\bvoc[eê]\b.{0,15}\bbaix\w*\b",
    re.IGNORECASE,
)

MAX_ARQUIVOS_POR_ENTRADA = 3


def eh_pergunta_sobre_downloads(texto: str) -> bool:
    return bool(_PERGUNTA_DOWNLOAD_PATTERN.search(texto))


def _formatar_data(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).strftime("%d/%m/%Y %H:%M")
    except ValueError:
        return iso


def _formatar_arquivos(bruto: str) -> str:
    nomes = bruto.splitlines()
    if len(nomes) > MAX_ARQUIVOS_POR_ENTRADA:
        extras = len(nomes) - MAX_ARQUIVOS_POR_ENTRADA
        nomes = nomes[:MAX_ARQUIVOS_POR_ENTRADA] + [f"(e mais {extras})"]
    return ", ".join(nomes)


def bloco_downloads_recentes() -> str:
    downloads = get_downloads_recentes()
    if not downloads:
        return "Você ainda não baixou nenhum vídeo ou galeria."

    linhas = [
        f"- [{d['tipo']}] {d['site']}, {_formatar_data(d['created_at'])} — "
        f"{d['pasta']}: {_formatar_arquivos(d['arquivos'])}"
        for d in downloads
    ]
    return (
        "Últimos downloads que você fez (mais recente primeiro, use isso pra "
        "responder onde algo foi baixado):\n" + "\n".join(linhas)
    )
