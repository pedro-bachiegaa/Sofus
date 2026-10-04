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

Sprites: assets/mascot/<estado>/*.png — cada PNG da pasta é um quadro
(hoje um só por estado; o movimento — respirar, balançar, pular — é
desenhado aqui em _transformacao). Estado sem pasta usa o idle.
"""

import ctypes
import ctypes.wintypes as wt
import math
import threading
import time
from pathlib import Path

import numpy as np
import win32api
import win32con
import win32gui
from PIL import Image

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


def _carregar_sprites(lado: int) -> dict[str, list[Image.Image]]:
    sprites = {}
    for pasta in sorted(p for p in PASTA_SPRITES.iterdir() if p.is_dir()):
        quadros = []
        for arquivo in sorted(pasta.glob("*.png")):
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
        ang = 2.5 * math.sin(tau * t / 1.8)
    elif estado == "working":
        dy = -2.5 * abs(math.sin(tau * t / 0.9))            # digitando
    elif estado == "long":
        dy = -1.5 * abs(math.sin(tau * t / 1.6))            # contínuo, mais calmo
        ang = 1.2 * math.sin(tau * t / 3.2)
    elif estado == "speaking":
        dy = -2.0 * abs(math.sin(tau * t / 0.45))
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
    return dx, dy, ang, sx, sy


class Mascote:
    def __init__(self, ao_abrir, ao_configurar, ao_fechar):
        """Callbacks rodam numa thread nova (nunca no loop do mascote,
        que travaria a animação/o arrasto enquanto eles rodam)."""
        self._ao_abrir = ao_abrir
        self._ao_configurar = ao_configurar
        self._ao_fechar = ao_fechar
        self._hwnd = None
        self._pronto = threading.Event()
        self._estado = "idle"
        self._estado_desde = time.monotonic()
        self._visivel = False
        self._arrasto = None  # (cursor_x, cursor_y, janela_x, janela_y, moveu)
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
        self._w = self._h = round(lado * (1 + 2 * FOLGA))
        self._inicio = time.monotonic()

        instancia = win32api.GetModuleHandle(None)
        classe = win32gui.WNDCLASS()
        classe.lpfnWndProc = self._wndproc
        classe.hInstance = instancia
        classe.lpszClassName = "SofosMascote"
        classe.hCursor = win32gui.LoadCursor(0, win32con.IDC_HAND)
        win32gui.RegisterClass(classe)

        x, y = self._posicao_inicial()
        estilo_ex = win32con.WS_EX_LAYERED | win32con.WS_EX_TOOLWINDOW  # sem botão na barra de tarefas
        if self._sempre_no_topo:
            estilo_ex |= win32con.WS_EX_TOPMOST
        self._hwnd = win32gui.CreateWindowEx(
            estilo_ex, "SofosMascote", "Sofos", win32con.WS_POPUP,
            x, y, self._w, self._h, 0, 0, instancia, None,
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
        info = _BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        info.bmiHeader.biWidth = self._w
        info.bmiHeader.biHeight = -self._h  # negativo = linhas de cima pra baixo
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        self._bits = ctypes.c_void_p()
        self._bitmap = _gdi32.CreateDIBSection(self._dc_mem, ctypes.byref(info), 0, ctypes.byref(self._bits), None, 0)
        self._bitmap_antigo = _gdi32.SelectObject(self._dc_mem, self._bitmap)

    def _liberar_bitmap(self) -> None:
        _gdi32.SelectObject(self._dc_mem, self._bitmap_antigo)
        _gdi32.DeleteObject(self._bitmap)
        _gdi32.DeleteDC(self._dc_mem)
        _user32.ReleaseDC(None, self._dc_tela)

    def _desenhar(self) -> None:
        agora = time.monotonic()
        quadros = self._sprites.get(self._estado) or self._sprites["idle"]
        t = agora - self._inicio
        t_estado = agora - self._estado_desde
        sprite = quadros[int(t * 6) % len(quadros)]
        dx, dy, ang, sx, sy = _transformacao(self._estado, t, t_estado)

        if sx != 1 or sy != 1:
            sprite = sprite.resize((max(1, round(sprite.width * sx)), max(1, round(sprite.height * sy))), Image.BICUBIC)
        if ang:
            sprite = sprite.rotate(ang, resample=Image.BICUBIC, expand=True)
        tela = Image.new("RGBA", (self._w, self._h), (0, 0, 0, 0))
        base = self._h - round(self._h * FOLGA / 2)  # onde ficam os "pés"
        tela.alpha_composite(sprite, (round((self._w - sprite.width) / 2 + dx), round(base - sprite.height + dy)))

        # UpdateLayeredWindow quer BGRA com alpha pré-multiplicado.
        rgba = np.asarray(tela, dtype=np.uint16)
        alpha = rgba[..., 3:4]
        bgra = np.empty((self._h, self._w, 4), dtype=np.uint8)
        bgra[..., :3] = ((rgba[..., 2::-1] * alpha + 127) // 255).astype(np.uint8)
        bgra[..., 3] = rgba[..., 3]
        dados = bgra.tobytes()
        ctypes.memmove(self._bits, dados, len(dados))

        esq, topo, _, _ = win32gui.GetWindowRect(self._hwnd)
        mistura = _BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER, alpha por pixel
        _user32.UpdateLayeredWindow(
            self._hwnd, self._dc_tela, ctypes.byref(wt.POINT(esq, topo)), ctypes.byref(wt.SIZE(self._w, self._h)),
            self._dc_mem, ctypes.byref(wt.POINT(0, 0)), 0, ctypes.byref(mistura), 2,  # ULW_ALPHA
        )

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
                jx, jy, _, _ = win32gui.GetWindowRect(hwnd)
                self._arrasto = [cx, cy, jx, jy, False]
                win32gui.SetCapture(hwnd)
                return 0
            if msg == win32con.WM_MOUSEMOVE and self._arrasto:
                cx, cy = win32api.GetCursorPos()
                ox, oy, jx, jy, moveu = self._arrasto
                if moveu or abs(cx - ox) > _DISTANCIA_ARRASTO or abs(cy - oy) > _DISTANCIA_ARRASTO:
                    self._arrasto[4] = True
                    win32gui.SetWindowPos(
                        hwnd, 0, jx + cx - ox, jy + cy - oy, 0, 0,
                        win32con.SWP_NOSIZE | win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE,
                    )
                return 0
            if msg == win32con.WM_LBUTTONUP and self._arrasto:
                moveu = self._arrasto[4]
                self._arrasto = None
                win32gui.ReleaseCapture()
                if moveu:
                    x, y, _, _ = win32gui.GetWindowRect(hwnd)
                    preferencias_interface.salvar(mascote_x=x, mascote_y=y)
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
