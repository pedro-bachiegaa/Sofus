"""Histórico de downloads (downloads.py/yt-dlp e galeria.py/gallery-dl) —
guardado em db.py (tabela downloads) pra responder "onde baixou isso" com
certeza, mesmo fora da janela de histórico de conversa recente.

100% determinístico (mesmo motivo do Sala do Futuro/aprende que X em
tarefas.py): testado na prática, um bloco de contexto SÓ pro modelo narrar
não bastou — mesmo com "Você ainda não baixou nada" no prompt, o modelo
inventou uma data e citou uma fonte de aprendizado que não tinha nada a ver.
resolver_pergunta_downloads() responde direto, sem passar pelo modelo."""

import re
from datetime import datetime

from db import get_downloads_recentes

_PERGUNTA_DOWNLOAD_PATTERN = re.compile(
    r"\b(onde|cad[eê])\b.{0,30}\bbaix\w*\b"
    r"|\bbaix\w*\b.{0,30}\b(onde|cad[eê])\b"
    r"|\b(hist[oó]rico|últimos?)\s+(de\s+)?downloads?\b"
    r"|\bo que\b.{0,15}\bvoc[eê]\b.{0,15}\bbaix\w*\b"
    # "quantos downloads eu fiz" — checado antes de banco.py de propósito
    # (mesmo pré-filtro "quant\w+" bate lá também), pra cair aqui e trazer
    # tipo/site/data/pasta/arquivos em vez de só um COUNT cru.
    r"|\bquant[ao]s?\b.{0,20}\bdownloads?\b"
    r"|\bdownloads?\b.{0,20}\bquant[ao]s?\b",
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


def _resposta_downloads_recentes() -> str:
    downloads = get_downloads_recentes()
    if not downloads:
        return "Ainda não baixei nenhum vídeo ou galeria."

    linhas = [
        f"[{d['tipo']}] {d['site']}, {_formatar_data(d['created_at'])} — "
        f"{d['pasta']}: {_formatar_arquivos(d['arquivos'])}"
        for d in downloads
    ]
    return "Últimos downloads que eu fiz (mais recente primeiro):\n" + "\n".join(linhas)


def resolver_pergunta_downloads(texto: str) -> str | None:
    """Se o texto pergunta sobre downloads passados, responde direto do
    banco. Retorna None se não for sobre isso."""
    if not eh_pergunta_sobre_downloads(texto):
        return None
    return _resposta_downloads_recentes()
