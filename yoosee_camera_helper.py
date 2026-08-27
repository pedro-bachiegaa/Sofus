# ============================================================
#  YOOSEE_CAMERA_HELPER.PY
#
#  Clica na miniatura da câmera (lista de dispositivos) e, depois
#  de esperar a tela de login/conexão, dá duplo clique no vídeo
#  pra ver ao vivo — tudo num processo À PARTE, ELEVADO (tarefa
#  agendada "SofosClicarYoosee"), mesmo motivo do
#  yoosee_focar_helper.py: mover o mouse de verdade dentro da
#  janela elevada do Yoosee só funciona de forma confiável se
#  quem mexe também for elevado (testado na prática: sem
#  elevação combinando, o cursor simplesmente não chega no
#  lugar certo, às vezes nem se move).
#
#  Antes disso era clique inline em widget.py (miniatura) +
#  camera_fullscreen_helper.py via subprocess comum (vídeo) —
#  os dois quebraram assim que o widget.py voltou a rodar sem
#  admin (ver clique.py/_focar_yoosee pro porquê disso).
#
#  Uso: python yoosee_camera_helper.py (sem argumentos — acha a
#  janela do Yoosee sozinho, já deve estar focada/maximizada por
#  yoosee_focar_helper.py antes disso).
#  Escreve "OK" ou "ERRO <mensagem>" no arquivo de resultado (ver
#  CAMINHO_RESULTADO) — mesmo padrão do helper de focar.
# ============================================================

import os
import time
from pathlib import Path

import pyautogui
import win32gui

import clique

CAMINHO_RESULTADO = Path(os.environ.get("TEMP", ".")) / "sofos_clicar_yoosee_resultado.txt"


def _mover_e_verificar(x: int, y: int, duration: float) -> None:
    pyautogui.moveTo(x, y, duration=duration)
    pos = pyautogui.position()
    if abs(pos.x - x) > 5 or abs(pos.y - y) > 5:
        raise RuntimeError(f"cursor nao chegou em ({x}, {y}) - ficou em ({pos.x}, {pos.y})")


def main(caminho_resultado: Path) -> None:
    hwnd = clique._encontrar_janela_yoosee()
    if not hwnd:
        caminho_resultado.write_text("ERRO janela do Yoosee não encontrada", encoding="utf-8")
        return

    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    largura, altura = right - left, bottom - top

    thumb_x = left + int(largura * 0.075)
    thumb_y = top + int(altura * 0.29)
    _mover_e_verificar(thumb_x, thumb_y, clique.DURACAO_MOVIMENTO)
    pyautogui.click()

    # Tela de login do Yoosee + delay de conexão até o vídeo ao vivo
    # aparecer de verdade — sem esperar isso, o duplo clique seguinte
    # acontecia cedo demais, antes da câmera terminar de carregar.
    time.sleep(4)

    video_x = left + int(largura * 0.35)
    video_y = top + int(altura * 0.3)
    _mover_e_verificar(video_x, video_y, clique.DURACAO_MOVIMENTO)
    pyautogui.doubleClick()

    caminho_resultado.write_text("OK", encoding="utf-8")


if __name__ == "__main__":
    try:
        main(CAMINHO_RESULTADO)
    except Exception as e:
        CAMINHO_RESULTADO.write_text(f"ERRO {type(e).__name__}: {e}", encoding="utf-8")
