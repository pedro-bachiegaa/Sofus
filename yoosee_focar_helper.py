# ============================================================
#  YOOSEE_FOCAR_HELPER.PY
#
#  Restaura (se minimizado), MAXIMIZA e traz a janela do Yoosee
#  pra frente — via API do Windows direto (ShowWindow/
#  SetForegroundWindow), que só funciona contra a janela
#  elevada do Yoosee se QUEM CHAMA também for elevado (UIPI).
#
#  Antes disso rodava dentro do próprio widget.py, e o widget
#  inteiro precisava ser elevado só por causa desse pedacinho —
#  só que WebView2 (a UI nova, ver static/widget/) quebra
#  clique/teclado quando o app roda como Administrador (testado
#  na prática, é limitação conhecida do Chromium/WebView2, não
#  bug nosso). Então o widget voltou a rodar SEM admin, e só
#  ESSA ação específica (focar/maximizar) virou um processo à
#  parte, disparado ELEVADO via a tarefa agendada
#  "SofosFocarYoosee" (mesma ideia da SofosAbrirYoosee, que já
#  abre o Yoosee.exe elevado sem pedir UAC a cada vez).
#
#  Como schtasks /run é assíncrono (não dá pra capturar
#  saída/esperar terminar direto) e uma tarefa agendada tem
#  linha de comando FIXA (sem argumento dinâmico por chamada),
#  esse helper sempre escreve o resultado no MESMO arquivo em
#  %TEMP% (ver CAMINHO_RESULTADO) — clique._focar_yoosee (quem
#  chama, sem privilégio) apaga esse arquivo antes, dispara a
#  tarefa e fica só espiando ele reaparecer, com um timeout curto.
#
#  Uso: python yoosee_focar_helper.py (sem argumentos)
#  Escreve no arquivo "OK left,top,right,bottom" se deu certo, ou
#  "ERRO <mensagem>" se falhou. Sempre sai com código 0 — quem
#  precisa saber se deu certo é quem lê o arquivo, não o código
#  de saída (a tarefa agendada não repassa isso pra ninguém).
# ============================================================

import os
import time
from pathlib import Path

import win32con
import win32gui

import clique

CAMINHO_RESULTADO = Path(os.environ.get("TEMP", ".")) / "sofos_focar_yoosee_resultado.txt"


def main(caminho_resultado: Path) -> None:
    hwnd = clique._encontrar_janela_yoosee()
    if not hwnd:
        caminho_resultado.write_text("ERRO janela do Yoosee não encontrada", encoding="utf-8")
        return

    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        time.sleep(0.2)

    # Antes de maximizar, reposiciona a janela pra dentro do monitor
    # PRINCIPAL (0,0) de propósito — testado na prática: se a janela do
    # Yoosee estava (ou lembrava de uma vez anterior) perto da fronteira
    # entre dois monitores, ShowWindow(SW_MAXIMIZE) às vezes maximizava
    # "no meio" dos dois em vez de preencher um só. Mover pra um retângulo
    # claramente dentro de um monitor só antes de maximizar tira essa
    # ambiguidade — maximiza sempre no mesmo monitor, não importa onde o
    # Sofos (ou qualquer outra coisa) esteja.
    win32gui.MoveWindow(hwnd, 60, 60, 900, 600, True)
    time.sleep(0.2)
    win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
    win32gui.SetForegroundWindow(hwnd)
    time.sleep(0.3)

    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    caminho_resultado.write_text(f"OK {left},{top},{right},{bottom}", encoding="utf-8")


if __name__ == "__main__":
    try:
        main(CAMINHO_RESULTADO)
    except Exception as e:
        CAMINHO_RESULTADO.write_text(f"ERRO {type(e).__name__}: {e}", encoding="utf-8")
