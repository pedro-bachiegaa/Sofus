"""Histórico de downloads (downloads.py/yt-dlp e galeria.py/gallery-dl) —
guardado em db.py (tabela downloads) pra responder "onde baixou isso" com
certeza, mesmo fora da janela de histórico de conversa recente.

100% determinístico (mesmo motivo do Sala do Futuro/aprende que X em
tarefas.py): testado na prática, um bloco de contexto SÓ pro modelo narrar
não bastou — mesmo com "Você ainda não baixou nada" no prompt, o modelo
inventou uma data e citou uma fonte de aprendizado que não tinha nada a ver.
resolver_pergunta_downloads() responde direto, sem passar pelo modelo."""

import os
import re
import subprocess
from datetime import datetime
from pathlib import Path

from config import SOFOS_IMAGES_ROOT, SOFOS_VIDEOS_ROOT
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


# "onde está?" / "cadê o vídeo?" — a frase INTEIRA tem que ser isso, pra não
# roubar "onde está meu pai". Sem dizer o quê, só vale logo depois de baixar.
_ONDE_ESTA_PATTERN = re.compile(
    r"^\W*(?:sofos\W+)?(?:e\s+)?(?:cad[eê]|onde\s+(?:é\s+que\s+)?"
    r"(?:est[aá]|t[aá]|ficou|foi\s+parar|(?:voc[eê]\s+)?salvou))"
    r"(?:\s+(?:o|a|os|as|esse|essa)?\s*(?P<oque>v[ií]deo|arquivo|fotos?|imagens?|download))?\W*$",
    re.IGNORECASE,
)
_RECENTE_SEGUNDOS = 30 * 60


def _pede_o_ultimo(texto: str) -> bool:
    m = _ONDE_ESTA_PATTERN.match(texto)
    if m is None:
        return False
    if m["oque"]:
        return True
    ultimo = get_downloads_recentes(1)
    if not ultimo:
        return False
    quando = datetime.fromisoformat(ultimo[0]["created_at"])
    return (datetime.now(quando.tzinfo) - quando).total_seconds() <= _RECENTE_SEGUNDOS


def eh_pergunta_sobre_downloads(texto: str) -> bool:
    return bool(_PERGUNTA_DOWNLOAD_PATTERN.search(texto)) or _pede_o_ultimo(texto)


def _resposta_ultimo(abrir: bool) -> str:
    downloads = get_downloads_recentes(1)
    if not downloads:
        return "Ainda não baixei nenhum vídeo ou galeria."
    tipo_raiz, _, site = downloads[0]["pasta"].partition("/")
    raiz = SOFOS_VIDEOS_ROOT if tipo_raiz == "Videos" else SOFOS_IMAGES_ROOT
    nomes = downloads[0]["arquivos"].splitlines()
    nome = Path(nomes[0]).name if nomes else ""
    # Downloads antigos foram pra pasta do perfil, fora do OneDrive.
    candidatas = [raiz / site, Path.home() / tipo_raiz / site]
    pasta = next((p for p in candidatas if nome and (p / nome).exists()), None)
    pasta = pasta or next((p for p in candidatas if p.is_dir()), None)
    if pasta is None:
        return f"Foi pra {downloads[0]['pasta']}, mas essa pasta não existe neste computador."
    arquivo = pasta / nome if nome and (pasta / nome).exists() else None
    resposta = f"Está em {arquivo or pasta}."
    if abrir:
        if arquivo:
            subprocess.Popen(f'explorer /select,"{arquivo}"')  # abre a pasta com ele marcado
        else:
            os.startfile(pasta)
        resposta += " Abri a pasta pra você."
    return resposta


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


def resolver_pergunta_downloads(texto: str, abrir: bool = False) -> str | None:
    """Se o texto pergunta sobre downloads passados, responde direto do
    banco. Retorna None se não for sobre isso. `abrir` (só o widget do PC)
    abre a pasta quando a pergunta é pelo último."""
    if _pede_o_ultimo(texto):
        return _resposta_ultimo(abrir)
    if not eh_pergunta_sobre_downloads(texto):
        return None
    return _resposta_downloads_recentes()
