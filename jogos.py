"""Abrir um jogo na Steam ou na Epic Games Store a partir do nome. Resolve
a BUSCA (nome -> jogo certo) e abre o client/navegador na página certa. Na
Steam, também confirma o diálogo de instalação sozinho (clique automático,
autorizado pelo Pedro) — na Epic não: sem API de busca pública e sem um
diálogo nativo previsível pra automatizar, então só abre a busca no
navegador e quem clica em "Obter"/"Comprar" é o Pedro."""

import os
import re
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.parse import quote

import requests

from tarefas import variar

TIMEOUT_BUSCA_SEGUNDOS = 10
ESPERA_MAXIMA_DIALOGO_SEGUNDOS = 5
_TITULOS_DIALOGO_INSTALAR = ("instalar", "install")

ABRIR_JOGO_STEAM_TOOL = {
    "type": "function",
    "function": {
        "name": "abrir_jogo_steam",
        "description": (
            "Abre e já confirma a instalação de um jogo na Steam (cliente "
            "Steam instalado) pelo nome — usado quando o usuário pedir para "
            "'baixar'/'instalar'/'abrir' um jogo 'na Steam'. Só funciona pra "
            "jogo que o usuário já é dono; nunca compra nada sozinho."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "nome": {
                    "type": "string",
                    "description": "Nome do jogo a procurar na Steam, ex: 'Counter Strike 2'.",
                }
            },
            "required": ["nome"],
        },
    },
}

ABRIR_JOGO_EPIC_TOOL = {
    "type": "function",
    "function": {
        "name": "abrir_jogo_epic",
        "description": (
            "Abre a busca de um jogo na Epic Games Store (navegador) pelo "
            "nome — usado quando o usuário pedir para 'baixar'/'instalar'/"
            "'abrir' um jogo 'na Epic'. Não clica em comprar/obter sozinho, "
            "só abre a busca pro usuário escolher e confirmar."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "nome": {
                    "type": "string",
                    "description": "Nome do jogo a procurar na Epic Games Store, ex: 'Fortnite'.",
                }
            },
            "required": ["nome"],
        },
    },
}


def _achar_dialogo_instalar_steam():
    """Acha o HWND do diálogo 'Instalar' da Steam (visível, do tamanho de
    um diálogo de verdade, não da janela principal) — mesma lógica do
    clique._encontrar_janela_yoosee, filtro por título + tamanho pra não
    pegar a janela errada. Retorna None se não achar."""
    import win32gui

    candidatas = []

    def _callback(hwnd, _lparam):
        if not win32gui.IsWindowVisible(hwnd):
            return True
        titulo = win32gui.GetWindowText(hwnd).strip().lower()
        if not any(titulo == t or titulo.startswith(t) for t in _TITULOS_DIALOGO_INSTALAR):
            return True
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        largura, altura = right - left, bottom - top
        if 250 < largura < 900 and 250 < altura < 900:
            candidatas.append((largura * altura, hwnd))
        return True

    win32gui.EnumWindows(_callback, None)
    if not candidatas:
        return None
    candidatas.sort()
    return candidatas[0][1]


def _confirmar_instalacao_steam() -> str | None:
    """Espera o diálogo 'Instalar' aparecer (aberto por steam://install) e
    clica no botão de confirmar, num processo separado (ver
    steam_instalar_helper.py — mesmo motivo do camera_fullscreen_helper.py
    pro Yoosee). Retorna None se deu certo, ou uma mensagem de
    erro/diagnóstico (jogo já instalado, diálogo não apareceu, etc)."""
    import win32gui

    hwnd = None
    for _ in range(int(ESPERA_MAXIMA_DIALOGO_SEGUNDOS / 0.5)):
        hwnd = _achar_dialogo_instalar_steam()
        if hwnd:
            break
        time.sleep(0.5)

    if not hwnd:
        return "o diálogo de instalação não apareceu (talvez já esteja instalado, ou baixando)"

    rect = win32gui.GetWindowRect(hwnd)
    script = Path(__file__).resolve().parent / "steam_instalar_helper.py"
    try:
        resultado = subprocess.run(
            [sys.executable, str(script), *map(str, rect)],
            capture_output=True, text=True, timeout=15,
        )
        if resultado.returncode != 0:
            saida = (resultado.stdout or "").strip()
            return (resultado.stderr or "").strip() or saida or "processo separado falhou sem mensagem"
        return None
    except Exception as e:
        return f"{type(e).__name__}: {e}"


def _match_forte(termo: str, nome_resultado: str) -> bool:
    """A busca da Steam é fuzzy e às vezes erra feio (ex: 'hollow night'
    bateu em 'Elden Ring Nightreign The Forsaken Hollows') — agora que
    abrir_jogo_steam CONFIRMA a instalação sozinha, um match ruim
    significa baixar o jogo errado sem o Pedro perceber. Exige que a
    maioria das palavras do que ele pediu apareça no nome do resultado
    antes de deixar confirmar automático."""
    termo_tokens = set(re.findall(r"\w+", termo.lower()))
    if not termo_tokens:
        return False
    nome_tokens = set(re.findall(r"\w+", nome_resultado.lower()))
    return len(termo_tokens & nome_tokens) / len(termo_tokens) >= 0.6


def abrir_jogo_steam(nome: str) -> str:
    nome = nome.strip()
    if not nome:
        return "Nenhum jogo informado pra buscar na Steam."

    try:
        resposta = requests.get(
            "https://store.steampowered.com/api/storesearch/",
            params={"term": nome, "cc": "br", "l": "portuguese"},
            timeout=TIMEOUT_BUSCA_SEGUNDOS,
        )
        resposta.raise_for_status()
        itens = resposta.json().get("items", [])
    except Exception as exc:
        return f"Não consegui buscar '{nome}' na Steam agora: {exc}"

    if not itens:
        return f"Não achei nenhum jogo '{nome}' na Steam."

    melhor = itens[0]
    appid = melhor["id"]
    nome_oficial = melhor["name"]

    try:
        os.startfile(f"steam://install/{appid}")
    except OSError:
        return (
            f"Achei {nome_oficial} na Steam, mas não consegui abrir o "
            "cliente — confere se a Steam está instalada."
        )

    if not _match_forte(nome, nome_oficial):
        # Busca fuzzy errou o suficiente pra não confiar num clique
        # automático (testado na prática: "hollow night" abriu "Elden
        # Ring Nightreign The Forsaken Hollows") — abre a página mas não
        # confirma sozinho, pra não baixar o jogo errado sem o Pedro ver.
        return (
            f"Abri '{nome_oficial}' na Steam, mas não é bem um match certeiro "
            f"pra '{nome}' — confere se é o jogo certo antes de clicar em "
            "'Instalar' (não confirmei sozinho por causa disso)."
        )

    # steam://install não pula a confirmação — a Steam sempre abre um
    # diálogo pedindo pra clicar em "Instalar" antes de baixar de verdade.
    # Autorizado pelo Pedro a clicar sozinho nesse diálogo (ver conversa) —
    # mensagem final reflete o que REALMENTE aconteceu (clicou ou não),
    # nunca assume sucesso: já vimos o modelo que narra por cima inventar
    # que o download "já começou" quando só o diálogo tinha aberto.
    erro_confirmacao = _confirmar_instalacao_steam()
    if erro_confirmacao is None:
        return variar(
            f"Abri {nome_oficial} na Steam e já confirmei a instalação — deve começar a baixar.",
            f"{nome_oficial} confirmado e instalando na Steam agora.",
        )
    return (
        f"Abri {nome_oficial} na Steam, mas não consegui clicar em 'Instalar' "
        f"sozinho ({erro_confirmacao}) — confirma manualmente lá."
    )


def abrir_jogo_epic(nome: str) -> str:
    nome = nome.strip()
    if not nome:
        return "Nenhum jogo informado pra buscar na Epic Games Store."

    url = f"https://store.epicgames.com/pt-BR/browse?q={quote(nome)}&sortBy=relevancy&sortDir=DESC"
    try:
        webbrowser.open(url)
    except Exception as exc:
        return f"Não consegui abrir o navegador: {exc}"

    return variar(
        f"Abri a busca de {nome} na Epic Games Store — clica em 'Obter' ou "
        "'Comprar' lá pra instalar, essa parte eu não faço sozinho.",
    )
