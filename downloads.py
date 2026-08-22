"""Download de vídeo por URL (Instagram, YouTube, TikTok etc.) via yt-dlp.

Detecção 100% determinística (verbo "baix..." + uma URL no texto) — nunca
passa pela escolha do modelo, mesmo motivo do Sala do Futuro em tarefas.py:
o modelo pequeno inventa link/nome errado quando tem escolha, e aqui não
sobra nenhuma ambiguidade real pra justificar esse risco."""

import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from config import SOFOS_VIDEOS_ROOT

# Vídeo curto (reel/short) baixa em segundos; isso é só uma rede de
# segurança contra o processo travar pra sempre numa URL problemática.
DOWNLOAD_TIMEOUT_SEGUNDOS = 300

_VERBO_BAIXAR = re.compile(r"\bbaix\w*\b", re.IGNORECASE)
_URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)

# Domínio -> subpasta dentro de SOFOS_VIDEOS_ROOT. yt-dlp suporta centenas
# de sites; só listamos os que o Pedro já usa — qualquer outro cai em
# "Outros" em vez de falhar.
_PASTA_POR_DOMINIO = {
    "instagram.com": "Instagram",
    "youtube.com": "YouTube",
    "youtu.be": "YouTube",
    "tiktok.com": "TikTok",
    "twitter.com": "X",
    "x.com": "X",
    "facebook.com": "Facebook",
    "fb.watch": "Facebook",
}

# Pega a última linha "Merging formats into "X.mp4"" (quando junta vídeo+
# áudio) ou "Destination: X.mp4" (quando é um formato só) da saída do
# yt-dlp, pra devolver o nome real do arquivo baixado em vez de uma
# mensagem genérica.
_NOME_ARQUIVO_PATTERN = re.compile(r'(?:Merging formats into|Destination:)\s+"?(.+?\.\w+)"?\s*$', re.MULTILINE)


def _limpar_url(bruta: str) -> str:
    """Tira pontuação de frase colada no final (ex: '...reel/abc123.' numa
    frase) sem mexer na query string de verdade da URL."""
    return bruta.rstrip(").,;:!?\"'")


def _extrair_url(texto: str) -> str:
    m = _URL_PATTERN.search(texto)
    return _limpar_url(m.group(0)) if m else ""


def _pasta_para_url(url: str) -> str:
    dominio = urlparse(url).netloc.lower().removeprefix("www.")
    return _PASTA_POR_DOMINIO.get(dominio, "Outros")


def _extrair_nome_arquivo(saida: str) -> str:
    matches = _NOME_ARQUIVO_PATTERN.findall(saida)
    return matches[-1] if matches else ""


def eh_pedido_de_download(texto: str) -> bool:
    return bool(_VERBO_BAIXAR.search(texto) and _URL_PATTERN.search(texto))


def baixar_video(url: str) -> str:
    if not shutil.which("yt-dlp"):
        return (
            "yt-dlp não está disponível no PATH. Se acabou de instalar, feche e "
            "abra de novo o terminal/servidor do Sofos — o Windows só atualiza "
            "o PATH em janelas novas."
        )

    pasta = SOFOS_VIDEOS_ROOT / _pasta_para_url(url)
    pasta.mkdir(parents=True, exist_ok=True)

    try:
        resultado = subprocess.run(
            ["yt-dlp", url],
            cwd=pasta,
            capture_output=True,
            text=True,
            timeout=DOWNLOAD_TIMEOUT_SEGUNDOS,
        )
    except subprocess.TimeoutExpired:
        return f"O download demorou mais de {DOWNLOAD_TIMEOUT_SEGUNDOS}s e foi interrompido."
    except Exception as exc:
        return f"Não consegui baixar o vídeo: {exc}"

    saida = (resultado.stdout or "") + (resultado.stderr or "")
    if resultado.returncode != 0:
        ultima_linha = next(
            (linha for linha in reversed(saida.strip().splitlines()) if linha.strip()),
            "erro desconhecido",
        )
        return f"Não consegui baixar o vídeo: {ultima_linha}"

    nome_arquivo = _extrair_nome_arquivo(saida)
    if nome_arquivo:
        return f"Baixei '{nome_arquivo}' em Videos/{pasta.name}."
    return f"Baixei o vídeo em Videos/{pasta.name}."


def resolver_download(texto: str, status_cb=lambda msg: None) -> str | None:
    """Se o texto é um pedido de download (verbo + URL), baixa e retorna o
    resultado formatado. Retorna None se não for sobre isso."""
    if not eh_pedido_de_download(texto):
        return None
    url = _extrair_url(texto)
    if not url:
        return None
    status_cb(f"Baixando vídeo de {urlparse(url).netloc}...")
    return baixar_video(url)
