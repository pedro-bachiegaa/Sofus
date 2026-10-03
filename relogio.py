"""Relógio de fundo do servidor sempre ligado — tudo que precisa rodar a
cada minuto independente do PC principal/widget estar de pé.

Só sobe na máquina com SOFOS_SERVIDOR_PRINCIPAL=true (ver config.py),
chamado pelo app.py. Antes isso tudo morava na thread _checar_lembretes do
widget.py, então com o PC desligado nenhum push de lembrete chegava, conta
fixa/compromisso não virava lembrete e tarefa agendada não disparava. O
widget ficou só com o toast do Windows (lembretes_checar_e_notificar),
que por natureza é de quem está na frente do PC.

Uma máquina só roda isso de propósito: duas rodando ao mesmo tempo
mandariam push em dobro e disputariam as mesmas tarefas vencidas.
"""

import threading
import time

import rotina
from agenda import sincronizar_lembretes_agenda
from config import SERVIDOR_PRINCIPAL
from financas import sincronizar_lembretes_contas_fixas
from lembretes import lembretes_checar_push
from tasks import checar_tasks_e_executar

INTERVALO_SEGUNDOS = 60

# Cada checagem isolada no seu próprio try/except — Firestore/Calendar fora
# do ar não trava as outras.
_CHECAGENS = (
    ("lembretes", lembretes_checar_push),
    ("financas", sincronizar_lembretes_contas_fixas),
    ("agenda", sincronizar_lembretes_agenda),
    ("tasks", checar_tasks_e_executar),
    ("rotina", rotina.reconciliar_hoje),
)


def _loop() -> None:
    while True:
        for nome, checagem in _CHECAGENS:
            try:
                checagem()
            except Exception as exc:
                print(f"[relogio] erro em {nome}: {exc}")
        time.sleep(INTERVALO_SEGUNDOS)


def iniciar() -> None:
    if not SERVIDOR_PRINCIPAL:
        return
    threading.Thread(target=_loop, daemon=True, name="relogio").start()
