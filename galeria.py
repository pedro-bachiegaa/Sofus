"""Download de galeria/fotos por URL (Twitter/X, Instagram, Pixiv, Reddit
etc.) via gallery-dl — mesmo padrão de downloads.py (yt-dlp), mas pra
imagens em vez de vídeo.

Detecção 100% determinística: verbo "baix..." + uma palavra que indica
imagem/galeria (senão o pedido é de downloads.py/yt-dlp, o caso mais comum
— vídeo), OU um perfil do Instagram reconhecido (ver eh_pedido_de_galeria).

Instagram tem um caso especial: "destaques"/"highlights", "story"/"stories"
e um perfil puro (sem palavra nenhuma) apontam pra três URLs bem diferentes
do gallery-dl — ver _url_instagram_por_conteudo. Confirmado contra o código
fonte do extractor do gallery-dl (USER/highlights/, stories/USER/, USER/)."""

import re
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from config import SOFOS_GALLERY_DL_BROWSER, SOFOS_GALLERY_DL_COOKIES_FILE, SOFOS_IMAGES_ROOT
from db import registrar_download
from executaveis import localizar_executavel
from tarefas import variar

DOWNLOAD_TIMEOUT_SEGUNDOS = 300

_VERBO_BAIXAR = re.compile(r"\bbaix\w*\b", re.IGNORECASE)
_URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)

# Palavras que, junto com o verbo "baix...", indicam que é imagem/galeria
# (gallery-dl) e não vídeo (yt-dlp) — compartilhado com downloads.py, que
# EXCLUI esses casos de eh_pedido_de_download.
ALVO_GALERIA = re.compile(
    r"\b(fotos?|imagens?|galeria|destaques?|highlights?|stor(?:y|ies))\b", re.IGNORECASE
)

_DESTAQUES_PATTERN = re.compile(r"\b(highlights?|destaques?)\b", re.IGNORECASE)
_STORY_PATTERN = re.compile(r"\bstor(?:y|ies)\b", re.IGNORECASE)

# Primeiro (e, no caso de /stories/USER/, segundo) segmento de um link do
# Instagram — usado tanto pra achar o usuário quanto pra saber que é
# instagram.com mesmo (não outro site).
_INSTAGRAM_URL_PATTERN = re.compile(
    r"instagram\.com/([^/?#\s]+)(?:/([^/?#\s]+))?", re.IGNORECASE
)
# Menção "@fulano" sem URL — só conta como Instagram se a palavra
# "instagram" também aparecer na frase (senão não dá pra saber o site).
_ARROBA_PATTERN = re.compile(r"(?<!\S)@([A-Za-z0-9_.]+)")
# Primeiro segmento do link que NÃO é um nome de usuário (é uma seção do
# site) — sem isso, "instagram.com/reel/abc123" seria lido como usuário
# "reel", ou "instagram.com/p/abc123" como usuário "p".
_SEGMENTOS_NAO_USUARIO = {"stories", "p", "reel", "reels", "explore", "highlights", "tv", "tagged", "direct"}

# Domínio -> subpasta dentro de SOFOS_IMAGES_ROOT. gallery-dl suporta
# dezenas de sites; só listamos os que o Pedro já usa — qualquer outro cai
# em "Outros" em vez de falhar.
_PASTA_POR_DOMINIO = {
    "instagram.com": "Instagram",
    "twitter.com": "X",
    "x.com": "X",
    "pixiv.net": "Pixiv",
    "reddit.com": "Reddit",
    "pinterest.com": "Pinterest",
    "deviantart.com": "DeviantArt",
}


def _limpar_url(bruta: str) -> str:
    """Tira pontuação de frase colada no final sem mexer na query string de
    verdade da URL."""
    return bruta.rstrip(").,;:!?\"'")


def _extrair_url(texto: str) -> str:
    m = _URL_PATTERN.search(texto)
    return _limpar_url(m.group(0)) if m else ""


def _pasta_para_url(url: str) -> str:
    dominio = urlparse(url).netloc.lower().removeprefix("www.")
    return _PASTA_POR_DOMINIO.get(dominio, "Outros")


def _extrair_usuario_instagram(texto: str) -> str:
    """Acha o usuário de um perfil do Instagram citado — por URL
    (instagram.com/fulano, instagram.com/stories/fulano/...) ou por menção
    "@fulano" (só se a palavra "instagram" também estiver na frase, senão
    não dá pra saber que é desse site)."""
    m = _INSTAGRAM_URL_PATTERN.search(texto)
    if m:
        primeiro, segundo = m.group(1).lower(), m.group(2)
        if primeiro == "stories" and segundo:
            return segundo
        if primeiro not in _SEGMENTOS_NAO_USUARIO:
            return m.group(1)
    if "instagram" in texto.lower():
        m2 = _ARROBA_PATTERN.search(texto)
        if m2:
            return m2.group(1)
    return ""


def _url_instagram_por_conteudo(texto: str, usuario: str) -> str:
    """destaques/highlights e story/stories apontam pra URLs bem diferentes
    de um perfil normal — sem palavra nenhuma, o padrão é posts (o feed),
    que é só a URL do perfil sem nada a mais."""
    if _DESTAQUES_PATTERN.search(texto):
        return f"https://www.instagram.com/{usuario}/highlights/"
    if _STORY_PATTERN.search(texto):
        return f"https://www.instagram.com/stories/{usuario}/"
    return f"https://www.instagram.com/{usuario}/"


def eh_pedido_de_galeria(texto: str) -> bool:
    if not _VERBO_BAIXAR.search(texto):
        return False
    if _URL_PATTERN.search(texto) and ALVO_GALERIA.search(texto):
        return True
    # Perfil do Instagram reconhecido (URL ou @menção + "instagram") conta
    # mesmo sem palavra de imagem/galeria — não existe outra leitura
    # sensata pra "baixa o perfil/os destaques/os stories de @fulano".
    return bool(_extrair_usuario_instagram(texto))


# Instagram exige login pra baixar quase tudo desde 2023, até perfil
# público (dá "HTTP redirect to login page" sem isso, confirmado na
# prática) — outros sites (Pixiv, Reddit, X) não bateram nesse erro ainda,
# então os cookies só entram pro Instagram por enquanto.
_DOMINIOS_QUE_EXIGEM_LOGIN = {"instagram.com"}


# gallery-dl entrega vídeo do Instagram (destaques/stories em vídeo, não só
# foto) como pares separados de vídeo/áudio (ex:
# "123.fdash-456v.mp4" + "123.fdash-789a.m4a") SEM mesclar — diferente do
# yt-dlp, essa é uma limitação conhecida do gallery-dl (confirmado:
# issue #7581 no repositório). Detecta o par pelo prefixo antes de
# ".fdash-" e junta na mão com ffmpeg.
_PAR_DASH_PATTERN = re.compile(r"^(?P<base>.+)\.fdash-\d+(?P<tipo>[av])\.(?P<ext>\w+)$")


def _mesclar_pares_dash(pasta: Path, ffmpeg_exe: str) -> None:
    if not ffmpeg_exe:
        return

    grupos: dict[str, dict[str, Path]] = {}
    for arquivo in pasta.iterdir():
        m = _PAR_DASH_PATTERN.match(arquivo.name)
        if m:
            grupos.setdefault(m.group("base"), {})[m.group("tipo")] = arquivo

    for base, partes in grupos.items():
        video, audio = partes.get("v"), partes.get("a")
        if not (video and audio):
            continue
        destino = pasta / f"{base}.mp4"
        try:
            resultado = subprocess.run(
                [ffmpeg_exe, "-y", "-i", str(video), "-i", str(audio), "-c", "copy", str(destino)],
                capture_output=True,
                text=True,
                timeout=120,
            )
        except Exception:
            continue
        if resultado.returncode == 0 and destino.exists():
            video.unlink(missing_ok=True)
            audio.unlink(missing_ok=True)


def _flags_de_autenticacao(url: str) -> list[str]:
    dominio = urlparse(url).netloc.lower().removeprefix("www.")
    if dominio not in _DOMINIOS_QUE_EXIGEM_LOGIN:
        return []
    # Um cookies.txt exportado manualmente (extensão "Get cookies.txt
    # LOCALLY") tem prioridade sobre ler direto do navegador — não depende
    # de descriptografar o cookie store do Chrome ao vivo, que é frágil
    # (Chrome moderno costuma falhar nisso com o navegador aberto, às vezes
    # mesmo fechado — problema conhecido, não é bug daqui).
    if SOFOS_GALLERY_DL_COOKIES_FILE and Path(SOFOS_GALLERY_DL_COOKIES_FILE).is_file():
        return ["--cookies", SOFOS_GALLERY_DL_COOKIES_FILE]
    return ["--cookies-from-browser", SOFOS_GALLERY_DL_BROWSER]


def baixar_galeria(url: str) -> str:
    gallery_dl_exe = localizar_executavel("gallery-dl")
    if not gallery_dl_exe:
        return (
            "gallery-dl não está disponível. Se acabou de instalar, feche e abra "
            "de novo o terminal/servidor do Sofos — o Windows só atualiza o PATH "
            "em janelas novas."
        )

    pasta = SOFOS_IMAGES_ROOT / _pasta_para_url(url)
    pasta.mkdir(parents=True, exist_ok=True)
    antes = {p.name for p in pasta.iterdir() if p.is_file()}

    comando = [gallery_dl_exe, "-D", str(pasta), *_flags_de_autenticacao(url), url]

    try:
        resultado = subprocess.run(
            comando,
            capture_output=True,
            text=True,
            timeout=DOWNLOAD_TIMEOUT_SEGUNDOS,
        )
    except subprocess.TimeoutExpired:
        return f"O download demorou mais de {DOWNLOAD_TIMEOUT_SEGUNDOS}s e foi interrompido."
    except Exception as exc:
        return f"Não consegui baixar a galeria: {exc}"

    saida = (resultado.stdout or "") + (resultado.stderr or "")
    if resultado.returncode != 0:
        linhas = [linha for linha in saida.strip().splitlines() if linha.strip()]
        ultima_linha = linhas[-1] if linhas else "erro desconhecido"
        # Linha de erro final sozinha ("HTTP redirect to login page") não
        # diz POR QUE os cookies não foram lidos — se teve aviso de
        # decrypt/DPAPI antes dela, isso é o motivo de verdade.
        linhas_cookie = [l for l in linhas if re.search(r"decrypt|dpapi|cookie", l, re.IGNORECASE)]

        if "login" in saida.lower() or linhas_cookie:
            detalhe = f" [{linhas_cookie[-1]}]" if linhas_cookie else ""
            return (
                f"Não consegui baixar a galeria: {ultima_linha}{detalhe} — os cookies do "
                f"{SOFOS_GALLERY_DL_BROWSER} não foram lidos. Tenta: 1) fechar o Chrome "
                "por completo (confere no Gerenciador de Tarefas se não ficou um "
                "chrome.exe rodando em segundo plano) e pedir de novo; 2) se persistir, "
                "exporta um cookies.txt com a extensão 'Get cookies.txt LOCALLY' e "
                "configura SOFOS_GALLERY_DL_COOKIES_FILE no .env com o caminho do arquivo."
            )
        return f"Não consegui baixar a galeria: {ultima_linha}"

    ffmpeg_exe = localizar_executavel("ffmpeg")
    _mesclar_pares_dash(pasta, ffmpeg_exe)

    # Diff real do disco em vez de parsear a saída do gallery-dl (o
    # parsing por linha se mostrou não confiável na prática — contou 3
    # quando na verdade tinham vindo 6 arquivos). Depois do merge acima,
    # essa contagem já reflete os vídeos juntados, não as partes soltas.
    depois = {p.name for p in pasta.iterdir() if p.is_file()}
    novos = depois - antes
    if not novos:
        return f"Rodou sem erro, mas não achei arquivo novo em Pictures/{pasta.name} — pode já ter baixado isso antes."

    aviso = ""
    if not ffmpeg_exe and any(_PAR_DASH_PATTERN.match(nome) for nome in novos):
        aviso = " (alguns vieram com vídeo e áudio separados — não achei o ffmpeg pra juntar)"

    pasta_relativa = f"Pictures/{pasta.name}"
    registrar_download("galeria", pasta.name, url, pasta_relativa, sorted(novos))

    return variar(
        f"Baixei {len(novos)} arquivo(s) em {pasta_relativa}{aviso}.",
        f"Pronto, {len(novos)} arquivo(s) salvos em {pasta_relativa}{aviso}.",
        f"Baixados {len(novos)} arquivo(s), foram pra {pasta_relativa}{aviso}.",
    )


def resolver_galeria(texto: str, status_cb=lambda msg: None) -> str | None:
    """Se o texto é um pedido de galeria (verbo + imagem/galeria, ou perfil
    do Instagram reconhecido), baixa e retorna o resultado formatado.
    Retorna None se não for sobre isso."""
    if not eh_pedido_de_galeria(texto):
        return None

    usuario_instagram = _extrair_usuario_instagram(texto)
    url = _url_instagram_por_conteudo(texto, usuario_instagram) if usuario_instagram else _extrair_url(texto)
    if not url:
        return None

    status_cb(f"Baixando galeria de {urlparse(url).netloc}...")
    return baixar_galeria(url)
