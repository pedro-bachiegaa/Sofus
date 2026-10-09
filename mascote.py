"""Mascote flutuante do Sofos — a capivara que aparece quando o widget é
minimizado e mostra o estado atual do agente (ver estado_sofos.py).

Janela nativa do Windows (WS_EX_LAYERED + UpdateLayeredWindow com alpha
por pixel), não uma segunda janela do pywebview: o transparent=True do
pywebview deixou o widget inteiro "clique-através" quando testado (ver
widget.py). Aqui só a capivara existe na tela — pixel transparente deixa
o clique passar pro que estiver atrás, pixel da capivara é clicável.

Roda na própria thread, com o próprio loop de mensagens; os métodos
públicos só postam mensagens/trocam um atributo, seguros de chamar de
qualquer thread.

Sprites: assets/mascot/<estado>/, gerados por ferramentas/gerar_mascote.py.
Com camadas.json, o estado é montado em camadas (_Camadas): corpo que
pisca + cada enfeite solto da arte animado sozinho (zZz subindo, "…"
digitando, espiral girando...). Sem ele, cada PNG numerado da pasta é um
quadro. Por cima dos dois, o movimento do corpo inteiro (respirar,
balançar, pular) de _transformacao. Estado sem pasta usa o idle.
"""

import ctypes
import ctypes.wintypes as wt
import json
import math
import random
import threading
import time
from pathlib import Path

import numpy as np
import win32api
import win32con
import win32gui
from PIL import Image, ImageDraw, ImageOps
from scipy.ndimage import find_objects, label as ndimage_label, map_coordinates

import carinho
import preferencias_interface

PASTA_SPRITES = Path(__file__).resolve().parent / "assets" / "mascot"
TAMANHO_BASE = 104   # lado maior do sprite, em px a 100% de escala
FOLGA = 0.16         # espaço em volta, proporcional, pro pulo/balanço
FPS = 24
MARGEM_TELA = 24

_WM_MOSTRAR = win32con.WM_APP + 1
_WM_OCULTAR = win32con.WM_APP + 2
_WM_TOPO = win32con.WM_APP + 3
_ID_TIMER = 1
_DISTANCIA_ARRASTO = 4  # px antes de um clique virar arrasto

# Carinho (carinho.py) só aparece com o agente nesses estados — qualquer
# outro (pensando, trabalhando, esperando, sucesso, erro, ouvindo,
# falando...) é importante e tem prioridade.
ESTADOS_QUE_ACEITAM_CARINHO = {"idle", "sleeping"}
TROCA_DE_POSE = 7.0  # s parada no mesmo nível de carinho antes de sortear outra pose

(_MENU_ABRIR, _MENU_OCULTAR, _MENU_TOPO, _MENU_CONFIG, _MENU_FECHAR) = range(1, 6)

# ── GDI via ctypes (handles de 64 bits precisam de restype explícito) ──
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


_user32.GetDC.restype = wt.HDC
_user32.GetDC.argtypes = [wt.HWND]
_user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
_user32.UpdateLayeredWindow.argtypes = [
    wt.HWND, wt.HDC, ctypes.POINTER(wt.POINT), ctypes.POINTER(wt.SIZE), wt.HDC,
    ctypes.POINTER(wt.POINT), wt.DWORD, ctypes.POINTER(_BLENDFUNCTION), wt.DWORD,
]
_gdi32.CreateCompatibleDC.restype = wt.HDC
_gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
_gdi32.CreateDIBSection.restype = wt.HBITMAP
_gdi32.CreateDIBSection.argtypes = [
    wt.HDC, ctypes.POINTER(_BITMAPINFO), wt.UINT, ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD,
]
_gdi32.SelectObject.restype = wt.HGDIOBJ
_gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
_gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
_gdi32.DeleteDC.argtypes = [wt.HDC]
# SetTimer/KillTimer não existem no win32gui.
_user32.SetTimer.restype = ctypes.c_size_t
_user32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p]
_user32.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]


def _escala_dpi() -> float:
    try:
        return _user32.GetDpiForSystem() / 96
    except AttributeError:
        return 1.0


class _Camadas:
    """Estado montado em camadas (camadas.json, gerado por
    ferramentas/gerar_mascote.py): corpo — que pisca, se tiver a versão
    de olhos fechados — mais cada enfeite solto da arte (balão, zZz,
    gota, coração...) com a própria animação."""

    def __init__(self, pasta: Path, lado: int):
        info = json.loads((pasta / "camadas.json").read_text(encoding="utf-8"))
        # "referencia" (cena da perseguição): dimensiona e centraliza pela
        # capivara principal — o resto da cena (o policial) sobra pra trás.
        ref = info.get("referencia") or [0, 0, info["largura"], info["altura"]]
        # "escala" (cenas largas de ouvir/falar): o lado maior da cena mede
        # lado*escala, senão a capivara sairia pequena perto dos outros estados.
        f = lado * info.get("escala", 1.0) / max(ref[2] - ref[0], ref[3] - ref[1])
        self._folga_topo = round(lado * 0.15)  # espaço pros enfeites que sobem
        self._folga_lado = round(lado * 0.12)  # pra poeira/policial que vão pra trás
        self.ancora_x = (ref[0] + ref[2]) / 2 * f + self._folga_lado
        self._tamanho = (
            round(info["largura"] * f) + 2 * self._folga_lado,
            round(info["altura"] * f) + self._folga_topo,
        )

        def abrir(nome):
            img = Image.open(pasta / nome).convert("RGBA")
            return img.resize((max(1, round(img.width * f)), max(1, round(img.height * f))), Image.LANCZOS)

        self._corpo = abrir(info["corpo"])
        self._corpo_fechado = abrir(info["corpo_olhos_fechados"]) if "corpo_olhos_fechados" in info else None
        self._enfeites = []
        for e in info["enfeites"]:
            img = abrir(e["arquivo"])
            quadros = _quadros_de_pontos(img) if e["animacao"] == "pontos" else None
            pos = (round(e["x"] * f) + self._folga_lado, round(e["y"] * f) + self._folga_topo)
            self._enfeites.append((img, pos, e["animacao"], quadros, e.get("grupo")))
        self._lado = lado
        self._deformacoes = _preparar_deformacoes(info.get("deformacoes", []), f, self._corpo.size)

    def compor(self, t: float, t_estado: float, nivel: float = 0.0) -> Image.Image:
        """`nivel` (0..1): volume do microfone ouvindo / da voz falando —
        mexe o microfone e acende os tracinhos (deformações e "nivel")."""
        tela = Image.new("RGBA", self._tamanho, (0, 0, 0, 0))
        corpo = self._corpo
        if self._corpo_fechado is not None and _piscando(t):
            corpo = self._corpo_fechado
        if self._deformacoes:
            corpo = _deformar(corpo, self._deformacoes, t, nivel, self._lado)
        tela.alpha_composite(corpo, (self._folga_lado, self._folga_topo))
        n = len(self._enfeites)
        for i, (original, (x, y), animacao, quadros, grupo) in enumerate(self._enfeites):
            img, dx, dy = _animar_enfeite(original, animacao, quadros, t, t_estado, i / max(n, 1), self._lado, nivel)
            gx, gy = _movimento_grupo(grupo, t, self._lado)
            cx = x + dx + gx + (original.width - img.width) / 2
            cy = y + dy + gy + (original.height - img.height) / 2
            _colar(tela, img, cx, cy)
        return tela


def _movimento_grupo(grupo, t: float, lado: int) -> tuple[float, float]:
    """Deslocamento de um grupo inteiro de camadas. O policial (e a poeira
    e os riscos dele) chega mais perto e fica pra trás, e quica fora de
    fase com a fugitiva — que quica com o movimento do corpo todo."""
    if grupo != "policial":
        return 0.0, 0.0
    tau = 2 * math.pi
    return 0.07 * lado * math.sin(tau * t / 1.9), -4 * abs(math.sin(tau * (t / 0.3 + 0.5)))


def _colar(tela: Image.Image, img: Image.Image, x: float, y: float) -> None:
    """alpha_composite que aceita a peça saindo pra fora da tela (o do
    Pillow dá erro) — corta o que sobra."""
    x, y = round(x), round(y)
    esq, topo = max(0, -x), max(0, -y)
    dir_, base = min(img.width, tela.width - x), min(img.height, tela.height - y)
    if dir_ > esq and base > topo:
        tela.alpha_composite(img.crop((esq, topo, dir_, base)), (x + esq, y + topo))


def _piscando(t: float) -> bool:
    """Pisca a cada ~4 s, com uma piscada dupla de vez em quando."""
    return (t % 4.3) < 0.13 or 0.3 < (t % 13.1) < 0.42


def _quadros_de_pontos(balao: Image.Image) -> list[Image.Image]:
    """Balão "…" com 0, 1, 2 e 3 pontinhos — os pontos escondidos são
    pintados da cor do balão."""
    arr = np.asarray(balao).astype(np.int16)
    escuro = (arr[..., :3].max(axis=2) < 110) & (arr[..., 3] > 200)
    # Só o que está dentro do balão (o contorno escuro encosta na borda).
    interior = np.zeros_like(escuro)
    h, w = escuro.shape
    interior[h // 5:h - h // 5, w // 6:w - w // 6] = True
    rot, n = ndimage_label(escuro & interior)

    def eh_ponto(f):
        # Bolinha pequena e redonda — o contorno de baixo do balão também
        # cai no "interior" e é escuro, mas é comprido.
        larg, alt = f[1].stop - f[1].start, f[0].stop - f[0].start
        return larg < w / 5 and abs(larg - alt) <= max(larg, alt) / 2

    pontos = sorted((f for f in find_objects(rot) if f is not None and eh_ponto(f)), key=lambda f: f[1].start)
    if len(pontos) != 3:
        return [balao]
    quadros = []
    branco = tuple(int(c) for c in np.median(arr[(arr[..., :3].min(axis=2) > 200)][:, :3], axis=0)) + (255,)
    for visiveis in range(4):
        img = balao.copy()
        desenho = ImageDraw.Draw(img)
        for f in pontos[visiveis:]:
            # +3px: cobre também a borda suavizada do ponto (senão fica uma sombrinha)
            desenho.ellipse((f[1].start - 3, f[0].start - 3, f[1].stop + 2, f[0].stop + 2), fill=branco)
        quadros.append(img)
    return quadros


def _animar_enfeite(img, animacao, quadros, t, t_estado, fase, lado, nivel=0.0):
    """(imagem, dx, dy) do enfeite neste quadro; imagem None = invisível."""
    tau = 2 * math.pi
    if animacao == "nivel":                       # tracinhos de som: acendem com o volume
        escala = 0.92 + 0.16 * nivel
        img = img.resize((max(1, round(img.width * escala)), max(1, round(img.height * escala))), Image.BICUBIC)
        return _com_alpha(img, 0.3 + 0.7 * nivel), 0, 0
    if animacao == "pontos":                      # "…" digitando
        img = quadros[int(t / 0.38) % len(quadros)]
        return img, 0, -1.5 * math.sin(tau * t / 1.6)
    if animacao == "piscar":                      # tracinhos/lâmpada acendendo
        brilho = 0.55 + 0.45 * math.sin(tau * (t / 0.8 + fase))
        return _com_alpha(img, brilho), 0, 0
    if animacao == "flutuar":                     # zZz / coração subindo e sumindo
        p = (t / 2.4 + fase) % 1
        escala = 0.75 + 0.35 * p
        img = img.resize((max(1, round(img.width * escala)), max(1, round(img.height * escala))), Image.BICUBIC)
        return _com_alpha(img, math.sin(math.pi * p)), 4 * math.sin(tau * p), -p * 0.16 * lado
    if animacao == "cair":                        # gota escorrendo
        p = (t / 1.8 + fase) % 1
        return _com_alpha(img, math.sin(math.pi * p)), 0, p * 0.1 * lado
    if animacao == "poeira":                      # nuvenzinha de poeira dos pés
        p = (t / 0.9 + fase) % 1
        escala = 0.6 + 0.6 * p
        img = img.resize((max(1, round(img.width * escala)), max(1, round(img.height * escala))), Image.BICUBIC)
        return _com_alpha(img, 1 - p), -0.08 * lado * p, -0.03 * lado * p
    if animacao == "gotas":                       # suor de nervoso
        return img, 0, -2.5 * abs(math.sin(tau * (t / 0.35 + fase)))
    if animacao == "tremer":                      # risquinhos de balanço (carinho)
        return _com_alpha(img, 0.6 + 0.4 * abs(math.sin(tau * (t / 0.5 + fase)))), 1.6 * math.sin(tau * (t / 0.22 + fase)), 0
    if animacao == "riscos":                      # riscos de velocidade correndo
        p = (t / 0.3 + fase) % 1
        return _com_alpha(img, 0.45 + 0.55 * math.sin(math.pi * p)), -0.05 * lado * p, 0
    if animacao == "girar":                       # espiral de confusão
        return img.rotate(-(t * 140) % 360, resample=Image.BICUBIC, expand=True), 0, 0
    if animacao == "pop":                         # check aparecendo
        if t_estado < 0.45:
            # "ease out back": cresce do nada, passa um pouco de 100% e volta
            p = t_estado / 0.45 - 1
            escala = max(0.05, 1 + 2.70158 * p ** 3 + 1.70158 * p ** 2)
        else:
            escala = 1 + 0.05 * math.sin(tau * t / 1.2)
        return img.resize((max(1, round(img.width * escala)), max(1, round(img.height * escala))), Image.BICUBIC), 0, 0
    return img, 0, 0


# ── Deformações (ouvir/falar) ─────────────────────────────────────────
# Em vez de quadros desenhados, partes do corpo se mexem de leve: cada
# deformação é uma região redonda (centro, raio) com peso 1 no meio e 0 na
# borda, e um movimento (dx, dy em fração do lado; ângulo em graus em
# volta de um pivô). O resto da cena (cadeira, mesa, notebook) fica
# parado. Os pesos são calculados uma vez, ao carregar.

def _voz_sintetica(t: float) -> float:
    """Envelope de "fala" (0..1) pra animar sem o áudio de verdade:
    sílabas rápidas, frases e pausas naturais entre elas."""
    frase = t % 4.3
    if frase > 3.5:
        return 0.0
    silabas = abs(math.sin(2 * math.pi * t * 2.7))
    entonacao = 0.55 + 0.45 * abs(math.sin(2 * math.pi * t * 0.6))
    return silabas * entonacao * min(1.0, frase / 0.25, (3.5 - frase) / 0.25)


def _gesto(t: float, periodo: float, duracao: float) -> float:
    """0..1..0 de um gesto curto a cada `periodo` s, pulando uns ciclos
    (pausas naturais — nem toda frase tem gesto)."""
    ciclo = int(t // periodo)
    if (ciclo * 7919) % 3 == 0:
        return 0.0
    fase = t % periodo
    return math.sin(math.pi * fase / duracao) if fase < duracao else 0.0


def _mov_cabeca_ouvindo(t, nivel):
    return 0.0, 0.006 * math.sin(2 * math.pi * t / 3.6 + 1), 1.4 * math.sin(2 * math.pi * t / 3.6)


def _mov_microfone_ouvindo(t, nivel):
    # Chega um pouquinho mais perto de quem fala quando tem voz.
    return -0.028 * nivel, 0.005 * math.sin(2 * math.pi * t / 2.3), -1.5 * nivel


def _mov_cabeca_falando(t, nivel):
    return 0.0, -0.008 * nivel, 1.8 * math.sin(2 * math.pi * t / 2.9) + 1.2 * nivel


def _mov_pata_falando(t, nivel):
    g = _gesto(t, 2.6, 0.9)
    return 0.006 * g, -0.03 * g, 0.0


def _mov_microfone_falando(t, nivel):
    return 0.004 * nivel, 0.0, 0.0


_MOVIMENTOS = {
    "cabeca_ouvindo": _mov_cabeca_ouvindo,
    "microfone_ouvindo": _mov_microfone_ouvindo,
    "cabeca_falando": _mov_cabeca_falando,
    "pata_falando": _mov_pata_falando,
    "microfone_falando": _mov_microfone_falando,
}


def _preparar_deformacoes(defs: list, f: float, tamanho: tuple[int, int]) -> list:
    """[(peso, pivô, movimento)] já na escala do corpo + a grade de
    coordenadas (compartilhada) — ou [] se o estado não tem deformação."""
    if not defs:
        return []
    w, h = tamanho
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    prontas = []
    for d in defs:
        cx, cy = d["centro"][0] * f, d["centro"][1] * f
        raio = d["raio"] * f
        peso = np.clip(1 - ((xs - cx) ** 2 + (ys - cy) ** 2) / raio ** 2, 0, 1) ** 2
        prontas.append((peso, (d["pivo"][0] * f, d["pivo"][1] * f), _MOVIMENTOS[d["movimento"]]))
    return [(prontas, xs, ys)]


def _deformar(corpo: Image.Image, deformacoes: list, t: float, nivel: float, lado: int) -> Image.Image:
    (prontas, xs, ys), = deformacoes
    desl_x = np.zeros_like(xs)
    desl_y = np.zeros_like(ys)
    for peso, (px, py), mov in prontas:
        dx, dy, ang = mov(t, nivel)
        a = math.radians(ang)
        # Ponto girado em volta do pivô menos o ponto = deslocamento da rotação.
        rx = (xs - px) * (math.cos(a) - 1) - (ys - py) * math.sin(a)
        ry = (xs - px) * math.sin(a) + (ys - py) * (math.cos(a) - 1)
        desl_x += peso * (dx * lado + rx)
        desl_y += peso * (dy * lado + ry)
    if max(np.abs(desl_x).max(), np.abs(desl_y).max()) < 0.05:
        return corpo
    origem = np.asarray(corpo, dtype=np.float32)
    coords = [ys - desl_y, xs - desl_x]  # de onde vem cada pixel
    saida = np.empty_like(origem)
    for canal in range(4):
        saida[..., canal] = map_coordinates(origem[..., canal], coords, order=1, mode="constant", cval=0.0)
    return Image.fromarray(np.clip(saida, 0, 255).astype(np.uint8), "RGBA")

def _com_alpha(img: Image.Image, fator: float) -> Image.Image:
    fator = min(max(fator, 0.0), 1.0)
    if fator >= 0.999:
        return img
    r, g, b, a = img.split()
    return Image.merge("RGBA", (r, g, b, a.point(lambda v: round(v * fator))))


def _carregar_carinho(lado: int) -> dict[str, list[tuple[str, "_Camadas"]]]:
    """Poses das reações a carinho: assets/mascot/affection/<nível>/<pose>/
    (gerar_mascote.gerar_carinho) -> {"level_1": [(nome, camadas), ...]}."""
    poses = {}
    for nivel in sorted(p for p in (PASTA_SPRITES / "affection").glob("*") if p.is_dir()):
        lista = [(p.name, _Camadas(p, lado)) for p in sorted(nivel.iterdir()) if (p / "camadas.json").exists()]
        if lista:
            poses[nivel.name] = lista
    return poses


def _carregar_sprites(lado: int) -> dict:
    """estado -> _Camadas (se a pasta tiver camadas.json) ou lista de
    quadros (cada PNG da pasta é um quadro)."""
    sprites = {}
    for pasta in sorted(p for p in PASTA_SPRITES.iterdir() if p.is_dir()):
        if (pasta / "camadas.json").exists():
            sprites[pasta.name] = _Camadas(pasta, lado)
            continue
        quadros = []
        for arquivo in sorted(pasta.glob("[0-9]*.png")):
            img = Image.open(arquivo).convert("RGBA")
            img.thumbnail((lado, lado), Image.LANCZOS)
            quadros.append(img)
        if quadros:
            sprites[pasta.name] = quadros
    return sprites


def _transformacao(estado: str, t: float, t_estado: float) -> tuple[float, float, float, float, float]:
    """(dx, dy, ângulo, escala_x, escala_y) do quadro — movimento discreto
    por estado. dy negativo = pra cima; a escala é ancorada nos pés."""
    tau = 2 * math.pi
    dx = dy = ang = 0.0
    sx = sy = 1.0
    if estado == "idle":
        sy = 1 + 0.018 * math.sin(tau * t / 3.2)            # respirando
    elif estado == "sleeping":
        sy = 1 + 0.03 * math.sin(tau * t / 4.5)             # respiração lenta
        sx = 1 - 0.01 * math.sin(tau * t / 4.5)
    elif estado == "thinking":
        ang = 3.5 * math.sin(tau * t / 2.6)                 # balançando a cabeça
    elif estado == "listening":
        sy = 1 + 0.01 * math.sin(tau * t / 3.4)            # respiração discreta (o resto é deformação)
    elif estado == "working":
        dy = -2.5 * abs(math.sin(tau * t / 0.9))            # digitando
    elif estado == "long":
        dy = -1.5 * abs(math.sin(tau * t / 1.6))            # contínuo, mais calmo
        ang = 1.2 * math.sin(tau * t / 3.2)
    elif estado == "speaking":
        sy = 1 + 0.008 * math.sin(tau * t / 3.0)           # cena parada; cabeça/pata são deformação
    elif estado == "waiting":
        fase = t_estado % 2.2                               # pulinho a cada 2,2 s
        if fase < 0.4:
            dy = -9 * math.sin(math.pi * fase / 0.4)
    elif estado == "success":
        if t_estado < 0.35:                                 # "pop" ao chegar
            s = 1 + 0.16 * math.sin(math.pi * t_estado / 0.35)
            sx = sy = s
        dy = -3 * abs(math.sin(tau * t_estado / 0.8))
    elif estado == "error":
        fase = t_estado % 2.5                               # tremidinha de vez em quando
        if fase < 0.5:
            dx = 3 * math.sin(tau * fase / 0.12) * (1 - fase / 0.5)
    elif estado == "studying":
        ang = 1.5 * math.sin(tau * t / 3.0)                 # lendo, cabeça indo e vindo
        sy = 1 + 0.012 * math.sin(tau * t / 3.0)
    elif estado == "morning":
        sy = 1 + 0.02 * math.sin(tau * t / 3.5)             # café, bem calma
    elif estado == "mobile":
        dy = -1.5 * abs(math.sin(tau * t / 1.2))            # mexendo no tablet
    elif estado == "confused":
        ang = 4 * math.sin(tau * t / 2.4)                   # inclinando a cabeça, sem entender
    elif estado == "alert":
        fase = t_estado % 1.4                               # pulinhos chamando atenção
        if fase < 0.35:
            dy = -10 * math.sin(math.pi * fase / 0.35)
    elif estado == "blocked":
        fase = t_estado % 2.0                               # bufando
        if fase < 0.4:
            dx = 2.5 * math.sin(tau * fase / 0.1) * (1 - fase / 0.4)
    elif estado == "excited":
        dy = -6 * abs(math.sin(tau * t / 0.5))              # pulando de animação
        ang = 3 * math.sin(tau * t / 1.0)
    elif estado.startswith("carinho_"):                     # reações a carinho (carinho.py)
        nivel = estado[len("carinho_"):]
        if nivel == "level_1":
            ang = 2 * math.sin(tau * t / 2.2)                # inclinando, curtindo
        elif nivel == "level_2":
            dy = -2.5 * abs(math.sin(tau * t / 0.9))         # contente, pulinhos
            ang = 2 * math.sin(tau * t / 1.8)
        elif nivel == "level_3":
            dy = -2 * abs(math.sin(tau * t / 0.7))           # balançando o corpo
            ang = 4 * math.sin(tau * t / 1.4)
        else:                                                # especial: festa
            dy = -6 * abs(math.sin(tau * t / 0.6))
            ang = 3 * math.sin(tau * t / 0.6)
        if t_estado < 0.25:                                  # respiro ao trocar de pose
            s = 0.93 + 0.07 * t_estado / 0.25
            sx, sy = sx * s, sy * s
    elif estado == "dragging":
        dy = -5 * abs(math.sin(tau * t / 0.3))              # correndo: quica rápido
        ang = -3                                            # inclinada pra frente (arte olha pra direita)
        sy = 1 - 0.04 * abs(math.cos(tau * t / 0.3))        # amassa um pouco ao "pisar"
    return dx, dy, ang, sx, sy


class Mascote:
    def __init__(self, ao_abrir, ao_configurar, ao_fechar, ao_receber_carinho=None):
        """Callbacks rodam numa thread nova (nunca no loop do mascote,
        que travaria a animação/o arrasto enquanto eles rodam).
        `ao_receber_carinho`: chamado quando ela recebe carinho dormindo —
        o widget usa pra acordar o estado do agente."""
        self._ao_abrir = ao_abrir
        self._ao_configurar = ao_configurar
        self._ao_fechar = ao_fechar
        self._ao_receber_carinho = ao_receber_carinho
        # Carinho (carinho.py): camada de "humor" da interface, como o
        # arrasto — não é estado do agente e nunca passa por cima de um
        # estado importante (ver _estado_visual).
        self._carinho = carinho.Carinho()
        self._reacao = None
        self._pose = None
        self._pose_desde = 0.0
        self._hwnd = None
        self._pronto = threading.Event()
        self._estado = "idle"
        self._estado_desde = time.monotonic()
        self._nivel_mic = 0.0        # volume do microfone (widget), 0..1
        self._nivel_suave = 0.0      # o mesmo, suavizado quadro a quadro
        self._visivel = False
        self._arrasto = None  # (cursor_x, cursor_y, janela_x, janela_y, moveu)
        # Enquanto arrasta, a capivara corre (sprite "dragging") virada pro
        # lado do movimento — é da interface, não estado do agente, por
        # isso não passa pelo estado_sofos.
        self._arrastando_desde = None
        self._direcao = 1      # 1 = pra direita (como a arte), -1 = espelhada
        self._ultimo_cursor_x = 0
        prefs = preferencias_interface.carregar()
        self._sempre_no_topo = prefs["mascote_sempre_no_topo"]
        self._pos_salva = (prefs["mascote_x"], prefs["mascote_y"])

    # ── API pública (qualquer thread) ──────────────────────

    def iniciar(self) -> None:
        threading.Thread(target=self._rodar, daemon=True, name="mascote").start()
        self._pronto.wait(timeout=5)

    @property
    def visivel(self) -> bool:
        return self._visivel

    def mostrar(self) -> None:
        self._postar(_WM_MOSTRAR)

    def ocultar(self) -> None:
        self._postar(_WM_OCULTAR)

    @property
    def sempre_no_topo(self) -> bool:
        return self._sempre_no_topo

    def definir_sempre_no_topo(self, valor: bool) -> None:
        self._sempre_no_topo = bool(valor)
        preferencias_interface.salvar(mascote_sempre_no_topo=self._sempre_no_topo)
        self._postar(_WM_TOPO)

    def definir_estado(self, estado: str) -> None:
        if estado != self._estado:
            self._estado = estado
            self._estado_desde = time.monotonic()

    def definir_nivel_microfone(self, nivel: float) -> None:
        """Volume que está chegando no microfone — a capivara ouvindo
        aproxima o microfone e acende os tracinhos com ele."""
        self._nivel_mic = min(max(float(nivel), 0.0), 1.0)

    def encerrar(self) -> None:
        self._postar(win32con.WM_CLOSE)

    def _postar(self, msg: int) -> None:
        if self._hwnd:
            win32gui.PostMessage(self._hwnd, msg, 0, 0)

    # ── Thread do mascote ──────────────────────────────────

    def _rodar(self) -> None:
        escala = _escala_dpi()
        lado = round(TAMANHO_BASE * escala)
        self._sprites = _carregar_sprites(lado)
        self._poses_carinho = _carregar_carinho(lado)
        self._w = round(lado * (1 + 2 * FOLGA))
        self._h = self._w + round(lado * 0.15)  # + espaço pros enfeites que sobem (zZz, coração)
        self._inicio = time.monotonic()

        instancia = win32api.GetModuleHandle(None)
        classe = win32gui.WNDCLASS()
        classe.lpfnWndProc = self._wndproc
        classe.hInstance = instancia
        classe.lpszClassName = "SofosMascote"
        classe.hCursor = win32gui.LoadCursor(0, win32con.IDC_HAND)
        win32gui.RegisterClass(classe)

        # Posição "lógica" (canto da área normal do mascote). A janela de
        # verdade pode ficar maior que isso — na perseguição ela cresce pra
        # trás pra caber o policial — e é reposicionada a cada quadro.
        self._x, self._y = self._posicao_inicial()
        estilo_ex = win32con.WS_EX_LAYERED | win32con.WS_EX_TOOLWINDOW  # sem botão na barra de tarefas
        if self._sempre_no_topo:
            estilo_ex |= win32con.WS_EX_TOPMOST
        self._hwnd = win32gui.CreateWindowEx(
            estilo_ex, "SofosMascote", "Sofos", win32con.WS_POPUP,
            self._x, self._y, self._w, self._h, 0, 0, instancia, None,
        )
        self._preparar_bitmap()
        self._pronto.set()
        win32gui.PumpMessages()
        self._liberar_bitmap()

    def _posicao_inicial(self) -> tuple[int, int]:
        esq, topo, dir_, base = win32api.GetMonitorInfo(
            win32api.MonitorFromPoint((0, 0), win32con.MONITOR_DEFAULTTOPRIMARY)
        )["Work"]
        x, y = self._pos_salva
        if x is None or y is None:
            return dir_ - self._w - MARGEM_TELA, base - self._h - MARGEM_TELA
        # Posição salva pode ser de um monitor que não está mais ligado.
        v_x = win32api.GetSystemMetrics(win32con.SM_XVIRTUALSCREEN)
        v_y = win32api.GetSystemMetrics(win32con.SM_YVIRTUALSCREEN)
        v_w = win32api.GetSystemMetrics(win32con.SM_CXVIRTUALSCREEN)
        v_h = win32api.GetSystemMetrics(win32con.SM_CYVIRTUALSCREEN)
        x = min(max(x, v_x), v_x + v_w - self._w)
        y = min(max(y, v_y), v_y + v_h - self._h)
        return x, y

    def _preparar_bitmap(self) -> None:
        self._dc_tela = _user32.GetDC(None)
        self._dc_mem = _gdi32.CreateCompatibleDC(self._dc_tela)
        # Reservado com folga (a cena da perseguição é bem mais larga que a
        # capivara sozinha); cada quadro escreve só o pedaço que usa.
        self._dib_w, self._dib_h = self._w * 4, self._h * 2
        info = _BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        info.bmiHeader.biWidth = self._dib_w
        info.bmiHeader.biHeight = -self._dib_h  # negativo = linhas de cima pra baixo
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        self._bits = ctypes.c_void_p()
        self._bitmap = _gdi32.CreateDIBSection(self._dc_mem, ctypes.byref(info), 0, ctypes.byref(self._bits), None, 0)
        self._bitmap_antigo = _gdi32.SelectObject(self._dc_mem, self._bitmap)
        memoria = (ctypes.c_uint8 * (self._dib_w * self._dib_h * 4)).from_address(self._bits.value)
        self._dib = np.frombuffer(memoria, dtype=np.uint8).reshape(self._dib_h, self._dib_w, 4)

    def _liberar_bitmap(self) -> None:
        _gdi32.SelectObject(self._dc_mem, self._bitmap_antigo)
        _gdi32.DeleteObject(self._bitmap)
        _gdi32.DeleteDC(self._dc_mem)
        _user32.ReleaseDC(None, self._dc_tela)

    def _estado_visual(self, agora: float):
        """(nome do visual, fonte do sprite, desde quando) — a única regra
        de prioridade do que aparece:

            arrasto  >  estado importante do agente  >  carinho  >  estado

        Carinho só aparece com o agente parado ou dormindo. Se o Sofos
        começa a pensar/trabalhar/falar no meio de um carinho, a reação é
        interrompida (e zerada — não volta direto pro especial depois)."""
        reacao = self._carinho.atualizar(agora)
        if self._arrastando_desde is not None and "dragging" in self._sprites:
            return "dragging", self._sprites["dragging"], self._arrastando_desde
        if self._estado not in ESTADOS_QUE_ACEITAM_CARINHO:
            if reacao:
                self._carinho.zerar()
                self._reacao = None
            return self._estado, self._sprites.get(self._estado) or self._sprites["idle"], self._estado_desde
        if reacao and reacao in self._poses_carinho:
            self._escolher_pose(reacao, agora)
            return f"carinho_{reacao}", self._pose[1], self._pose_desde
        self._reacao = None
        return self._estado, self._sprites.get(self._estado) or self._sprites["idle"], self._estado_desde

    def _escolher_pose(self, reacao: str, agora: float) -> None:
        """Pose sorteada entre as do nível, nunca a mesma de antes. Troca
        ao mudar de nível e, parada no mesmo nível, de tempos em tempos
        (o especial fica do começo ao fim)."""
        if reacao == self._reacao and (reacao == "special" or agora - self._pose_desde < TROCA_DE_POSE):
            return
        opcoes = self._poses_carinho[reacao]
        if self._pose is not None and len(opcoes) > 1:
            opcoes = [p for p in opcoes if p[0] != self._pose[0]]
        self._pose = random.choice(opcoes)
        self._pose_desde = agora
        self._reacao = reacao

    def _desenhar(self) -> None:
        agora = time.monotonic()
        estado, fonte, desde = self._estado_visual(agora)
        t = agora - self._inicio
        t_estado = agora - desde
        if isinstance(fonte, _Camadas):
            sprite = fonte.compor(t, t_estado, self._nivel_do_quadro(estado, t))
        else:
            sprite = fonte[int(t * 6) % len(fonte)]
        dx, dy, ang, sx, sy = _transformacao(estado, t, t_estado)
        # Ponto do sprite que fica no centro do mascote: a capivara
        # principal (na perseguição, a cena sobra pra trás dela).
        ancora = fonte.ancora_x if isinstance(fonte, _Camadas) else sprite.width / 2
        if estado == "dragging" and self._direcao < 0:
            sprite = ImageOps.mirror(sprite)
            ancora = sprite.width - ancora
            ang = -ang

        if sx != 1 or sy != 1:
            sprite = sprite.resize((max(1, round(sprite.width * sx)), max(1, round(sprite.height * sy))), Image.BICUBIC)
            ancora *= sx
        if ang:
            antes = sprite.width
            sprite = sprite.rotate(ang, resample=Image.BICUBIC, expand=True)
            ancora += (sprite.width - antes) / 2

        base = self._h - round(self._w * FOLGA / 2)  # onde ficam os "pés"
        px = self._w / 2 - ancora + dx
        py = base - sprite.height + dy
        # Área da janela = a normal + o que o sprite passar dela.
        esq, topo = min(0, math.floor(px)), min(0, math.floor(py))
        larg = min(max(self._w, math.ceil(px + sprite.width)) - esq, self._dib_w)
        alt = min(max(self._h, math.ceil(py + sprite.height)) - topo, self._dib_h)
        tela = Image.new("RGBA", (larg, alt), (0, 0, 0, 0))
        _colar(tela, sprite, px - esq, py - topo)

        # UpdateLayeredWindow quer BGRA com alpha pré-multiplicado.
        rgba = np.asarray(tela, dtype=np.uint16)
        alpha = rgba[..., 3:4]
        destino = self._dib[:alt, :larg]
        destino[..., :3] = (rgba[..., 2::-1] * alpha + 127) // 255
        destino[..., 3] = rgba[..., 3]

        mistura = _BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER, alpha por pixel
        _user32.UpdateLayeredWindow(
            self._hwnd, self._dc_tela, ctypes.byref(wt.POINT(self._x + esq, self._y + topo)),
            ctypes.byref(wt.SIZE(larg, alt)), self._dc_mem, ctypes.byref(wt.POINT(0, 0)), 0,
            ctypes.byref(mistura), 2,  # ULW_ALPHA
        )

    def _nivel_do_quadro(self, estado: str, t: float) -> float:
        """Ouvindo: o microfone de verdade (suavizado, sem tremer). Falando:
        um ritmo de fala inventado — não precisa bater com o áudio."""
        if estado == "listening":
            self._nivel_suave += (self._nivel_mic - self._nivel_suave) * 0.3
            return self._nivel_suave
        if estado == "speaking":
            return _voz_sintetica(t)
        return 0.0

    def _aplicar_topo(self) -> None:
        win32gui.SetWindowPos(
            self._hwnd, win32con.HWND_TOPMOST if self._sempre_no_topo else win32con.HWND_NOTOPMOST,
            0, 0, 0, 0, win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
        )

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == _WM_MOSTRAR:
                self._visivel = True
                self._desenhar()
                win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
                self._aplicar_topo()
                _user32.SetTimer(hwnd, _ID_TIMER, 1000 // FPS, None)  # animação só enquanto visível
                return 0
            if msg == _WM_OCULTAR:
                self._visivel = False
                _user32.KillTimer(hwnd, _ID_TIMER)
                win32gui.ShowWindow(hwnd, win32con.SW_HIDE)
                return 0
            if msg == _WM_TOPO:
                self._aplicar_topo()
                return 0
            if msg == win32con.WM_TIMER:
                self._desenhar()
                return 0
            if msg == win32con.WM_LBUTTONDOWN:
                cx, cy = win32api.GetCursorPos()
                self._arrasto = [cx, cy, self._x, self._y, False]
                win32gui.SetCapture(hwnd)
                return 0
            if msg == win32con.WM_MOUSEMOVE and self._arrasto:
                cx, cy = win32api.GetCursorPos()
                ox, oy, jx, jy, moveu = self._arrasto
                if moveu or abs(cx - ox) > _DISTANCIA_ARRASTO or abs(cy - oy) > _DISTANCIA_ARRASTO:
                    if not moveu:
                        self._arrastando_desde = time.monotonic()
                        self._ultimo_cursor_x = ox
                    self._arrasto[4] = True
                    # Só troca de lado com um movimento horizontal claro
                    # (senão treme ao arrastar na vertical).
                    if abs(cx - self._ultimo_cursor_x) > 3:
                        self._direcao = 1 if cx > self._ultimo_cursor_x else -1
                        self._ultimo_cursor_x = cx
                    # Redesenha na hora (não espera o timer): o quadro já
                    # leva a posição nova — e o tamanho, que cresce na
                    # perseguição — pro UpdateLayeredWindow.
                    self._x, self._y = jx + cx - ox, jy + cy - oy
                    self._desenhar()
                return 0
            if msg == win32con.WM_MOUSEMOVE and not (wparam & win32con.MK_LBUTTON):
                # Cursor passando em cima da capivara SEM botão apertado e
                # fora de arrasto — o único movimento que conta como
                # carinho (o Windows só manda isto com o cursor num pixel
                # dela; o transparente deixa o mouse passar direto).
                cx, cy = win32api.GetCursorPos()
                afagou = self._carinho.movimento(cx, cy)
                if afagou and self._estado == "sleeping" and self._ao_receber_carinho:
                    self._chamar(self._ao_receber_carinho)
                return 0
            if msg == win32con.WM_LBUTTONUP and self._arrasto:
                moveu = self._arrasto[4]
                self._arrasto = None
                self._arrastando_desde = None
                win32gui.ReleaseCapture()
                if moveu:
                    self._desenhar()  # volta pro tamanho normal na hora
                    preferencias_interface.salvar(mascote_x=self._x, mascote_y=self._y)
                else:
                    self._chamar(self._ao_abrir)
                return 0
            if msg == win32con.WM_RBUTTONUP:
                self._menu(hwnd)
                return 0
            if msg == win32con.WM_CLOSE:
                win32gui.DestroyWindow(hwnd)
                return 0
            if msg == win32con.WM_DESTROY:
                win32gui.PostQuitMessage(0)
                return 0
        except Exception as exc:
            print(f"[mascote] erro tratando mensagem {msg}: {exc}")
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

    def _menu(self, hwnd) -> None:
        menu = win32gui.CreatePopupMenu()
        win32gui.AppendMenu(menu, win32con.MF_STRING, _MENU_ABRIR, "Abrir Sofos")
        win32gui.AppendMenu(menu, win32con.MF_STRING, _MENU_OCULTAR, "Ocultar mascote")
        topo = win32con.MF_CHECKED if self._sempre_no_topo else win32con.MF_UNCHECKED
        win32gui.AppendMenu(menu, win32con.MF_STRING | topo, _MENU_TOPO, "Sempre no topo")
        win32gui.AppendMenu(menu, win32con.MF_STRING, _MENU_CONFIG, "Configurações")
        win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
        win32gui.AppendMenu(menu, win32con.MF_STRING, _MENU_FECHAR, "Fechar Sofos")
        win32gui.SetMenuDefaultItem(menu, _MENU_ABRIR, False)

        x, y = win32api.GetCursorPos()
        # Sem o SetForegroundWindow o menu não fecha ao clicar fora (bug
        # documentado do TrackPopupMenu); o WM_NULL depois é a outra metade.
        win32gui.SetForegroundWindow(hwnd)
        escolha = win32gui.TrackPopupMenu(
            menu, win32con.TPM_RETURNCMD | win32con.TPM_RIGHTBUTTON | win32con.TPM_NONOTIFY,
            x, y, 0, hwnd, None,
        )
        win32gui.PostMessage(hwnd, win32con.WM_NULL, 0, 0)
        win32gui.DestroyMenu(menu)

        if escolha == _MENU_ABRIR:
            self._chamar(self._ao_abrir)
        elif escolha == _MENU_OCULTAR:
            self._wndproc(hwnd, _WM_OCULTAR, 0, 0)
        elif escolha == _MENU_TOPO:
            self.definir_sempre_no_topo(not self._sempre_no_topo)
        elif escolha == _MENU_CONFIG:
            self._chamar(self._ao_configurar)
        elif escolha == _MENU_FECHAR:
            self._chamar(self._ao_fechar)

    @staticmethod
    def _chamar(callback) -> None:
        threading.Thread(target=callback, daemon=True).start()
