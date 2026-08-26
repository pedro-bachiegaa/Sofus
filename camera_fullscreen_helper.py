# ============================================================
#  CAMERA_FULLSCREEN_HELPER.PY
#
#  Roda como PROCESSO SEPARADO — não como thread dentro do
#  widget.py. Testado exaustivamente na prática: o pyautogui não
#  move o cursor de verdade quando chamado de dentro do processo
#  do widget.py (motivo não identificado — não é DPI, não é
#  antivírus de terceiros, não é voz vs. texto — testado tudo),
#  mas funciona 100% das vezes como script Python solto. Em vez
#  de resolver o mistério, o clique.py contorna ele disparando
#  isso via subprocess (ver _maximizar_yoosee_no_monitor_terminal).
#
#  Só dá um DUPLO CLIQUE na imagem da câmera (pedido do Pedro,
#  depois de testar mover/maximizar a janela via arrasto e atalho
#  de teclado — os dois bloqueados pelo Windows quando o Yoosee
#  roda elevado e quem chama não. Isso foi resolvido rodando o
#  Sofos inteiro também elevado — ver YOOSEE_TAREFA_AGENDADA e
#  SofosIniciarAdmin — então esse duplo clique já roda no mesmo
#  nível de privilégio da janela alvo). O restaurar/focar/maximizar
#  da janela em si (inclusive destravar o caso dela abrir minimizada)
#  é feito antes disso, em clique._focar_yoosee, via API do Windows
#  direto — não precisa de subprocess pra isso.
#
#  Uso: python camera_fullscreen_helper.py <left> <top> <right> <bottom>
#  Imprime "OK" e sai com código 0 se deu tudo certo; senão imprime
#  o erro e sai com código 1.
# ============================================================

import sys

import pyautogui

import clique


def _mover_e_verificar(x: int, y: int, duration: float) -> None:
    pyautogui.moveTo(x, y, duration=duration)
    pos = pyautogui.position()
    if abs(pos.x - x) > 5 or abs(pos.y - y) > 5:
        raise RuntimeError(f"cursor nao chegou em ({x}, {y}) - ficou em ({pos.x}, {pos.y})")


def main() -> None:
    left, top, right, bottom = (int(a) for a in sys.argv[1:5])
    largura = right - left
    altura = bottom - top

    video_x = left + int(largura * 0.35)
    video_y = top + int(altura * 0.3)
    _mover_e_verificar(video_x, video_y, clique.DURACAO_MOVIMENTO)
    pyautogui.doubleClick()


if __name__ == "__main__":
    try:
        main()
        print("OK")
    except Exception as e:
        print(f"{type(e).__name__}: {e}")
        sys.exit(1)
