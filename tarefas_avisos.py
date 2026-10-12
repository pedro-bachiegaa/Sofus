"""Resumo das tarefas mais urgentes ao longo do dia — o Sofos manda
mensagem no chat do celular + push algumas vezes por dia
(SOFOS_TAREFAS_AVISOS_POR_DIA, padrão 3), sem precisar o Pedro abrir a
lista.

Horários ALEATÓRIOS, pedido do Pedro (2026-10-12): segunda e quarta
entre 07:00 e 20:00, nos outros dias entre 09:00 e 20:00. O dia é
dividido em fatias iguais e cada aviso cai num minuto sorteado dentro da
sua fatia — aleatório, mas nunca dois colados (ver horarios_do_dia). O sorteio usa a data como
semente: o mesmo dia sempre dá os mesmos horários, então reiniciar o
servidor no meio do dia não sorteia de novo.

Roda no relógio do servidor principal (relogio.py), a cada minuto. Cada
horário sai no máximo uma vez: a linha em `tarefa_avisos_enviados`
é gravada ANTES de mandar (INSERT OR IGNORE como trava), então reiniciar
o servidor ou dois processos olhando o mesmo banco não repetem o aviso.
Se o servidor estava fora no horário, o aviso ainda sai até
JANELA_ATRASO depois; passado isso, fica pro próximo horário (não chega
uma enxurrada de resumos velhos de uma vez).

Nada é inventado aqui: o texto é montado só com título, prazo e
prioridade que já estão no banco. Sem tarefa urgente, não manda nada.
"""

from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta

import tarefas_store
from config import TAREFAS_AVISOS_POR_DIA
from db import _now, get_connection, save_message

JANELA_ATRASO = timedelta(minutes=45)
MAXIMO_NO_AVISO = 5
_PERTO_DO_PRAZO = timedelta(hours=24)

# weekday(): 0 = segunda, 2 = quarta
_INICIO_CEDO = {0: time(7, 0), 2: time(7, 0)}
_INICIO_PADRAO = time(9, 0)
_FIM = time(20, 0)


def _init() -> None:
    conn = get_connection()
    conn.execute(
        "CREATE TABLE IF NOT EXISTS tarefa_avisos_enviados (horario TEXT PRIMARY KEY, enviado_em TEXT NOT NULL)"
    )
    conn.commit()
    conn.close()


def horarios_do_dia(dia: date) -> list[datetime]:
    quantidade = TAREFAS_AVISOS_POR_DIA
    if quantidade <= 0:
        return []
    inicio = datetime.combine(dia, _INICIO_CEDO.get(dia.weekday(), _INICIO_PADRAO))
    minutos = int((datetime.combine(dia, _FIM) - inicio).total_seconds() // 60)
    sorteio = random.Random(f"tarefas-avisos-{dia.isoformat()}")
    fatia = minutos / quantidade
    # Sorteia só no miolo da fatia (20% de margem em cada ponta): dois
    # avisos ficam a pelo menos 40% de uma fatia de distância (~1h45 com 3
    # por dia), nunca 11:16 e 11:34.
    margem = fatia * 0.2
    return [
        inicio + timedelta(minutes=int(i * fatia + sorteio.uniform(margem, fatia - margem)))
        for i in range(quantidade)
    ]


def tarefas_urgentes(agora: datetime | None = None) -> list[tuple[dict, str]]:
    """(tarefa, motivo) em ordem de urgência: atrasadas, vencendo nas
    próximas 24 h, e prioridade alta sem prazo próximo."""
    agora = agora or datetime.now()
    urgentes = []
    for t in tarefas_store.listar_tarefas():
        limite = tarefas_store.prazo_como_datetime(t["prazo"])
        if t["atrasada"]:
            urgentes.append((0, limite, t, f"atrasada desde {tarefas_store.formatar_prazo(t['prazo'])}"))
        elif limite is not None and limite - agora <= _PERTO_DO_PRAZO:
            dia = "hoje" if limite.date() == agora.date() else "amanhã"
            hora = "" if len(t["prazo"]) == 10 else f" às {limite.strftime('%H:%M')}"
            urgentes.append((1, limite, t, f"vence {dia}{hora}"))
        elif t["prioridade"] == "alta":
            urgentes.append((2, limite or datetime.max, t, "prioridade alta"))
    urgentes.sort(key=lambda u: (u[0], u[1] or datetime.max, u[2]["id"]))
    return [(t, motivo) for _, _, t, motivo in urgentes]


def montar_aviso(urgentes: list[tuple[dict, str]], agora: datetime) -> tuple[str, str]:
    """(título, texto). Texto puro, sem markdown — vai pro chat e pro push."""
    if agora.hour < 12:
        titulo = "Bom dia! Tarefas pra hoje"
    elif agora.hour < 18:
        titulo = "Tarefas que pedem atenção"
    else:
        titulo = "Antes de encerrar o dia"
    linhas = []
    for t, motivo in urgentes[:MAXIMO_NO_AVISO]:
        extra = ""
        if t["subtarefas_total"]:
            extra = f", {t['subtarefas_feitas']}/{t['subtarefas_total']} subtarefas"
        linhas.append(f"• #{t['id']} {t['titulo']} — {motivo}{extra}")
    resto = len(urgentes) - MAXIMO_NO_AVISO
    if resto > 0:
        linhas.append(f"…e mais {resto} na aba Tarefas.")
    return titulo, "\n".join(linhas)


def _horario_devido(agora: datetime) -> str | None:
    """O horário de hoje que já chegou e ainda está dentro da janela."""
    for marcado in reversed(horarios_do_dia(agora.date())):
        if marcado <= agora <= marcado + JANELA_ATRASO:
            return marcado.strftime("%Y-%m-%d %H:%M")
    return None


def checar_e_avisar(agora: datetime | None = None) -> bool:
    """Chamado a cada minuto pelo relogio.py. True se mandou um aviso."""
    agora = agora or datetime.now()
    horario = _horario_devido(agora)
    if horario is None:
        return False
    _init()
    conn = get_connection()
    cur = conn.execute(
        "INSERT OR IGNORE INTO tarefa_avisos_enviados (horario, enviado_em) VALUES (?, ?)", (horario, _now())
    )
    conn.commit()
    conn.close()
    if cur.rowcount == 0:
        return False  # este horário já foi tratado

    urgentes = tarefas_urgentes(agora)
    if not urgentes:
        return False
    titulo, texto = montar_aviso(urgentes, agora)
    save_message("assistant", f"{titulo}\n\n{texto}")
    from push import enviar_push  # import tardio: pywebpush só existe onde o servidor roda

    primeira = texto.split("\n", 1)[0]
    corpo = primeira if len(urgentes) == 1 else f"{primeira} (+{len(urgentes) - 1})"
    enviar_push(titulo, corpo[:180], url="/mobile?aba=tarefas")
    return True
