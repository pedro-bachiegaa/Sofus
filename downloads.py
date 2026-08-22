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

# Nome de arquivo intermediário do yt-dlp antes do merge (ex:
# "...f251.webm" ou "...fdash-123v.mp4") — se isso sobrar como resultado
# final, o merge não rolou (normalmente porque não achou o ffmpeg) e o
# Pedro ficou só com um pedaço (vídeo OU áudio), não o vídeo completo.
_NOME_NAO_MESCLADO_PATTERN = re.compile(r"\.f[\w-]+\.\w+$")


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


def _localizar_no_winget(nome_exe: str) -> str:
    """Fallback pra quando o PATH desse processo está desatualizado — o
    Sofos pode ficar rodando por dias, e o winget só atualiza o PATH de
    janelas/processos novos ("restart your shell to use the new value").
    Procura direto na pasta de pacotes do winget em vez de depender do PATH
    herdado na hora que esse processo começou."""
    pasta_pacotes = Path.home() / "AppData" / "Local" / "Microsoft" / "WinGet" / "Packages"
    if not pasta_pacotes.is_dir():
        return ""
    encontrados = list(pasta_pacotes.glob(f"**/{nome_exe}"))
    return str(encontrados[0]) if encontrados else ""


def _localizar_executavel(nome: str) -> str:
    """PATH primeiro (caso normal); só cai pro fallback do winget se não
    achar — ver _localizar_no_winget."""
    return shutil.which(nome) or _localizar_no_winget(f"{nome}.exe")


def eh_pedido_de_download(texto: str) -> bool:
    return bool(_VERBO_BAIXAR.search(texto) and _URL_PATTERN.search(texto))


def baixar_video(url: str) -> str:
    yt_dlp_exe = _localizar_executavel("yt-dlp")
    if not yt_dlp_exe:
        return (
            "yt-dlp não está disponível. Se acabou de instalar, feche e abra de "
            "novo o terminal/servidor do Sofos — o Windows só atualiza o PATH "
            "em janelas novas."
        )

    pasta = SOFOS_VIDEOS_ROOT / _pasta_para_url(url)
    pasta.mkdir(parents=True, exist_ok=True)

    # Formato explícito (melhor vídeo + melhor áudio, mesclados em mp4) em
    # vez do padrão do yt-dlp — sem isso, se o ffmpeg não for encontrado
    # pra mesclar, ele silenciosamente baixa só uma faixa (viu isso
    # acontecer: um vídeo do YouTube virou só o áudio, sem aviso nenhum).
    comando = [yt_dlp_exe, "-f", "bv*+ba/b", "--merge-output-format", "mp4", url]
    ffmpeg_exe = _localizar_executavel("ffmpeg")
    if ffmpeg_exe:
        comando += ["--ffmpeg-location", str(Path(ffmpeg_exe).parent)]

    try:
        resultado = subprocess.run(
            comando,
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
    if not nome_arquivo:
        return f"Baixei o vídeo em Videos/{pasta.name}."

    if _NOME_NAO_MESCLADO_PATTERN.search(nome_arquivo):
        aviso_ffmpeg = "" if ffmpeg_exe else " (não achei o ffmpeg instalado)"
        return (
            f"Baixei '{nome_arquivo}' em Videos/{pasta.name}, mas parece que só "
            f"veio uma parte (vídeo ou áudio, não os dois juntos){aviso_ffmpeg} — "
            "confere o arquivo antes de assumir que está completo."
        )

    return f"Baixei '{nome_arquivo}' em Videos/{pasta.name}."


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
