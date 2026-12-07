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
from pathlib import Path

import lugares
import rotina
import tarefas_avisos
from agenda import sincronizar_lembretes_agenda
from backup_banco import fazer_backup
from config import DB_PATH, SERVIDOR_PRINCIPAL
from financas import sincronizar_lembretes_contas_fixas
from lembretes import lembretes_checar_push
from tasks import checar_tasks_e_executar

INTERVALO_SEGUNDOS = 60

_ultima_falha_backup = 0.0


def _backup_diario() -> None:
    """Cópia do dia em <pasta do banco>/backups (C:\\SofosData\\backups no
    notebook) — ver backup_banco.py. Depois que a de hoje existe, é só um
    stat por minuto. Se falhar, só tenta de novo depois de 1 h (senão o
    mesmo erro sairia no log a cada minuto)."""
    global _ultima_falha_backup
    if time.monotonic() - _ultima_falha_backup < 3600 and _ultima_falha_backup:
        return
    try:
        feito = fazer_backup(Path(DB_PATH).parent / "backups", origem=Path(DB_PATH))
    except Exception:
        _ultima_falha_backup = time.monotonic()
        raise
    if feito:
        print(f"[relogio] backup do banco: {feito}")


# Cada checagem isolada no seu próprio try/except — Firestore/Calendar fora
# do ar não trava as outras.
_CHECAGENS = (
    ("lembretes", lembretes_checar_push),
    ("financas", sincronizar_lembretes_contas_fixas),
    ("agenda", sincronizar_lembretes_agenda),
    ("tasks", checar_tasks_e_executar),
    ("tarefas_avisos", tarefas_avisos.checar_e_avisar),
    ("rotina", rotina.reconciliar_hoje),
    ("lugares", lugares.checar),
    ("backup", _backup_diario),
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
