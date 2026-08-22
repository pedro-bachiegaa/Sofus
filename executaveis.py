"""Localização de programas externos (yt-dlp, ffmpeg, gallery-dl...) que o
Sofos chama via subprocess.

Não basta shutil.which: o Sofos pode ficar rodando por dias, e um
`winget install` só atualiza o PATH de janelas/processos NOVOS ("restart
your shell to use the new value") — um processo já rodando fica com o PATH
antigo até reiniciar. Isso já causou um bug real: um download de vídeo saiu
sem áudio porque o processo não achava o ffmpeg recém-instalado."""

import shutil
from pathlib import Path


def _localizar_no_winget(nome_exe: str) -> str:
    """Fallback: procura direto na pasta de pacotes do winget em vez de
    depender do PATH herdado na hora que esse processo começou."""
    pasta_pacotes = Path.home() / "AppData" / "Local" / "Microsoft" / "WinGet" / "Packages"
    if not pasta_pacotes.is_dir():
        return ""
    encontrados = list(pasta_pacotes.glob(f"**/{nome_exe}"))
    return str(encontrados[0]) if encontrados else ""


def localizar_executavel(nome: str) -> str:
    """PATH primeiro (caso normal); só cai pro fallback do winget se não
    achar — ver _localizar_no_winget. Retorna "" se não achar em lugar
    nenhum."""
    return shutil.which(nome) or _localizar_no_winget(f"{nome}.exe")
