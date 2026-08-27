# ============================================================
#  STEAM_INSTALAR_HELPER.PY
#
#  Roda como PROCESSO SEPARADO — mesmo motivo do
#  camera_fullscreen_helper.py: pyautogui não move o cursor de
#  verdade quando chamado direto de dentro do processo do
#  widget.py (causa nunca identificada, testado exaustivamente
#  nessa mesma automação da câmera), mas funciona 100% das vezes
#  como script Python solto. jogos.py dispara isso via subprocess
#  depois de achar a janela do diálogo "Instalar" da Steam.
#
#  Clica no botão "Instalar" do diálogo, numa posição relativa
#  (fração da largura/altura da janela) medida a partir de um
#  diálogo real — pode precisar de ajuste fino se o layout mudar
#  (idioma do client, tema, nome de jogo muito comprido).
#
#  Uso: python steam_instalar_helper.py <left> <top> <right> <bottom>
#  Imprime "OK" e sai com código 0 se deu tudo certo; senão imprime
#  o erro e sai com código 1.
# ============================================================

import sys

import pyautogui


def _mover_e_verificar(x: int, y: int, duration: float) -> None:
    pyautogui.moveTo(x, y, duration=duration)
    pos = pyautogui.position()
    if abs(pos.x - x) > 5 or abs(pos.y - y) > 5:
        raise RuntimeError(f"cursor nao chegou em ({x}, {y}) - ficou em ({pos.x}, {pos.y})")


def main() -> None:
    left, top, right, bottom = (int(a) for a in sys.argv[1:5])
    largura = right - left
    altura = bottom - top

    # Medido no diálogo real (jogo "Big Walk", 3.54GB): botão "Instalar"
    # fica embaixo à esquerda do par Instalar/Cancelar, perto do rodapé.
    botao_x = left + int(largura * 0.39)
    botao_y = top + int(altura * 0.91)
    _mover_e_verificar(botao_x, botao_y, 0.3)
    pyautogui.click()


if __name__ == "__main__":
    try:
        main()
        print("OK")
    except Exception as e:
        print(f"{type(e).__name__}: {e}")
        sys.exit(1)
