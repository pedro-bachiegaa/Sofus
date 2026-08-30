# ============================================================
#  TASKS.PY — Task Manager do Sofos
#
#  Diferente de lembretes.py (aviso simples com horário) e
#  tarefas_pessoais.py (lista sem prazo): aqui é tarefa com PRAZO e
#  RECORRÊNCIA de verdade, guardada como estrutura própria (Task Store
#  em db.py), não texto livre — o Ollama nunca é a autoridade sobre
#  data/hora/status, só narra o que já foi extraído por regex (mesma
#  filosofia de lembretes/finanças/agenda).
#
#  Peças:
#    - Task Store  → db.py (schema + CRUD, ver seção "Task Manager")
#    - Task Parser → interpretar_pedido_de_task (abaixo), reusa
#      lembretes.interpretar_pedido pra data/hora em vez de duplicar
#      regex de calendário
#    - Scheduler   → checar_tasks_e_executar, chamado periodicamente
#      pela mesma thread de fundo que já confere lembretes (widget.py)
#    - API         → as funções públicas deste módulo (criar/listar/
#      cancelar/editar/concluir)
#
#  Escopo atual (de propósito): a única "ação" que uma tarefa executa
#  de verdade é notificar (toast do Windows). O campo `actions` já
#  existe na Task Store pensando no futuro (abrir programa, rodar
#  script...), mas rodar qualquer ação além de "notification" ainda
#  não está implementado — cada uma delas vai precisar passar pelo
#  Permission Manager (permissions.py) antes de existir de verdade.
# ============================================================

from __future__ import annotations

import calendar
import json
import re
from datetime import datetime, timedelta

from db import (
    atualizar_task,
    cancelar_task as _cancelar_task_db,
    criar_task as _criar_task_db,
    listar_tasks,
    listar_tasks_ativas,
    marcar_task_agendada_de_novo,
    marcar_task_concluida,
    marcar_task_executando,
    marcar_task_falhou,
    obter_task,
    tasks_vencidas,
)
from lembretes import DIAS_SEMANA, interpretar_pedido
from tarefas import variar

_NOMES_DIA_SEMANA = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]


# ── Extração de recorrência ────────────────────────────────────────────
_TODO_DIA_MES = re.compile(r"\btodo\s+dia\s+(\d{1,2})\s+do\s+m[êe]s\b|\btodo\s+dia\s+(\d{1,2})\b", re.IGNORECASE)
_A_CADA_DIAS = re.compile(r"\ba\s+cada\s+(\d+)\s+dias?\b", re.IGNORECASE)
_TODA_DIA_SEMANA = re.compile(
    r"\btoda[s]?\s+(domingo|segunda(?:-feira)?|ter[çc]a(?:-feira)?|quarta(?:-feira)?|"
    r"quinta(?:-feira)?|sexta(?:-feira)?|s[áa]bado)\b",
    re.IGNORECASE,
)
_E_DIA_SEMANA = re.compile(
    r"\be\s+(domingo|segunda(?:-feira)?|ter[çc]a(?:-feira)?|quarta(?:-feira)?|"
    r"quinta(?:-feira)?|sexta(?:-feira)?|s[áa]bado)\b",
    re.IGNORECASE,
)
_TODO_DIA = re.compile(r"\b(todo\s+dia|todos\s+os\s+dias|diariamente)\b", re.IGNORECASE)


def _remover_trecho(texto: str, match: re.Match) -> str:
    return (texto[: match.start()] + " " + texto[match.end() :]).strip()


def _extrair_recorrencia(texto: str) -> tuple[dict | None, str]:
    """Acha um padrão de repetição no texto (todo dia/toda segunda e
    quarta/todo dia 5/a cada 3 dias) — devolve (recorrência, texto sem
    esse trecho) ou (None, texto original) se for tarefa única.
    "todo dia N" é checado antes de "todo dia" sozinho, senão o padrão
    genérico (diária) casaria primeiro e nunca deixaria o mensal
    aparecer."""
    m = _TODO_DIA_MES.search(texto)
    if m:
        dia_mes = int(m.group(1) or m.group(2))
        return {"tipo": "mensal", "dia_mes": dia_mes}, _remover_trecho(texto, m)

    m = _A_CADA_DIAS.search(texto)
    if m:
        return {"tipo": "intervalo", "dias": int(m.group(1))}, _remover_trecho(texto, m)

    m = _TODA_DIA_SEMANA.search(texto)
    if m:
        dias_semana = [DIAS_SEMANA[m.group(1).lower()]]
        restante = _remover_trecho(texto, m)
        m2 = _E_DIA_SEMANA.search(restante)
        while m2:
            dias_semana.append(DIAS_SEMANA[m2.group(1).lower()])
            restante = _remover_trecho(restante, m2)
            m2 = _E_DIA_SEMANA.search(restante)
        return {"tipo": "semanal", "dias_semana": sorted(set(dias_semana))}, restante

    m = _TODO_DIA.search(texto)
    if m:
        return {"tipo": "diaria"}, _remover_trecho(texto, m)

    return None, texto


def _proxima_execucao(recorrencia: dict, apos: datetime) -> datetime:
    """Calcula a PRÓXIMA ocorrência depois de `apos` já ter disparado —
    usado pelo scheduler toda vez que uma tarefa recorrente roda."""
    tipo = recorrencia["tipo"]
    if tipo == "diaria":
        return apos + timedelta(days=1)
    if tipo == "intervalo":
        return apos + timedelta(days=recorrencia.get("dias", 1))
    if tipo == "semanal":
        dias_semana = recorrencia.get("dias_semana") or [apos.weekday()]
        for delta in range(1, 8):
            candidato = apos + timedelta(days=delta)
            if candidato.weekday() in dias_semana:
                return candidato
        return apos + timedelta(days=7)
    if tipo == "mensal":
        dia_mes = recorrencia.get("dia_mes", apos.day)
        ano, mes = apos.year, apos.month + 1
        if mes > 12:
            mes = 1
            ano += 1
        dia_valido = min(dia_mes, calendar.monthrange(ano, mes)[1])
        return apos.replace(year=ano, month=mes, day=dia_valido)
    raise ValueError(f"Tipo de recorrência desconhecido: {tipo}")


def _primeira_execucao(recorrencia: dict, hora: int, minuto: int, agora: datetime) -> datetime:
    """Igual a _proxima_execucao, mas pra quando a tarefa está sendo
    CRIADA agora — diferente de "já disparou uma vez", hoje ainda conta
    como candidato válido se a hora pedida não tiver passado."""
    candidato_hoje = agora.replace(hour=hora, minute=minuto, second=0, microsecond=0)
    tipo = recorrencia["tipo"]

    if tipo in ("diaria", "intervalo"):
        if candidato_hoje > agora:
            return candidato_hoje
        dias = 1 if tipo == "diaria" else recorrencia.get("dias", 1)
        return candidato_hoje + timedelta(days=dias)

    if tipo == "semanal":
        dias_semana = recorrencia.get("dias_semana") or [agora.weekday()]
        for delta in range(0, 8):
            candidato = candidato_hoje + timedelta(days=delta)
            if candidato.weekday() in dias_semana and candidato > agora:
                return candidato
        return candidato_hoje + timedelta(days=7)

    if tipo == "mensal":
        dia_mes = recorrencia.get("dia_mes", agora.day)
        dia_valido = min(dia_mes, calendar.monthrange(agora.year, agora.month)[1])
        candidato = candidato_hoje.replace(day=dia_valido)
        if candidato > agora:
            return candidato
        return _proxima_execucao(recorrencia, apos=candidato)

    raise ValueError(f"Tipo de recorrência desconhecido: {tipo}")


def _formatar_recorrencia(recorrencia: dict | None) -> str:
    if recorrencia is None:
        return ""
    tipo = recorrencia["tipo"]
    if tipo == "diaria":
        return " (repete todo dia)"
    if tipo == "intervalo":
        return f" (repete a cada {recorrencia['dias']} dias)"
    if tipo == "semanal":
        dias = ", ".join(_NOMES_DIA_SEMANA[d] for d in recorrencia["dias_semana"])
        return f" (repete toda {dias})"
    if tipo == "mensal":
        return f" (repete todo dia {recorrencia['dia_mes']} do mês)"
    return ""


def _formatar_quando(quando: datetime) -> str:
    hoje = datetime.now().date()
    hora_str = quando.strftime("%H:%M")
    if quando.date() == hoje:
        return f"hoje às {hora_str}"
    if quando.date() == hoje + timedelta(days=1):
        return f"amanhã às {hora_str}"
    return f"{_NOMES_DIA_SEMANA[quando.weekday()]} ({quando.strftime('%d/%m')}) às {hora_str}"


# ── Extração de prioridade ──────────────────────────────────────────────
_PRIORIDADE_PADROES = [
    (re.compile(r"\burgente\b", re.IGNORECASE), "urgent"),
    (re.compile(r"\b(alta\s+prioridade|prioridade\s+alta|priorize|priorit[áa]ria?)\b", re.IGNORECASE), "high"),
    (re.compile(r"\b(baixa\s+prioridade|prioridade\s+baixa|sem\s+pressa)\b", re.IGNORECASE), "low"),
]


def _extrair_prioridade(texto: str) -> tuple[str, str]:
    for padrao, nivel in _PRIORIDADE_PADROES:
        m = padrao.search(texto)
        if m:
            return nivel, _remover_trecho(texto, m)
    return "normal", texto


# ── Criar tarefa (chat) ──────────────────────────────────────────────────
_GATILHO_CRIAR_TASK = re.compile(
    r"\b(cria|criar|crie|nova|novo|adiciona|adicione|adicionar|agenda|agende|agendar)\s+"
    r"(uma\s+|um\s+)?tarefa\b",
    re.IGNORECASE,
)


def interpretar_pedido_de_task(texto: str, agora: datetime | None = None):
    """Extrai (titulo, quando, recorrencia, prioridade) de um pedido de
    criar tarefa em português natural. None se não achar o gatilho ou
    não conseguir extrair uma data/hora — tarefa sem prazo nenhum não é
    o escopo deste parser (isso já é tarefas_pessoais.py)."""
    agora = agora or datetime.now()

    m = _GATILHO_CRIAR_TASK.search(texto)
    if not m:
        return None
    restante = _remover_trecho(texto, m)

    prioridade, restante = _extrair_prioridade(restante)
    recorrencia, restante = _extrair_recorrencia(restante)

    resultado = interpretar_pedido(restante, agora)
    if resultado is None:
        return None
    quando, titulo = resultado

    if recorrencia is not None:
        quando = _primeira_execucao(recorrencia, quando.hour, quando.minute, agora)

    if not titulo:
        return None
    return titulo, quando, recorrencia, prioridade


def eh_pedido_de_criar_task(texto: str) -> bool:
    return interpretar_pedido_de_task(texto) is not None


def resolver_criar_task(texto: str, source: str = "chat") -> str:
    resultado = interpretar_pedido_de_task(texto)
    if resultado is None:
        return "Não entendi o prazo dessa tarefa — me diz um dia/hora, tipo 'amanhã às 19h'."
    titulo, quando, recorrencia, prioridade = resultado

    recurrence_json = json.dumps(recorrencia) if recorrencia else None
    task_id = _criar_task_db(
        title=titulo,
        due_at=quando.isoformat(),
        recurrence=recurrence_json,
        priority=prioridade,
        source=source,
    )
    return variar(
        f"Tarefa #{task_id} criada: {titulo}, {_formatar_quando(quando)}{_formatar_recorrencia(recorrencia)}.",
        f"Beleza, tarefa #{task_id} — {titulo}, {_formatar_quando(quando)}{_formatar_recorrencia(recorrencia)}.",
        f"Anotado: tarefa #{task_id} ({titulo}) {_formatar_quando(quando)}{_formatar_recorrencia(recorrencia)}.",
    )


# ── Listar tarefas agendadas (chat) ──────────────────────────────────────
# Exige "tarefa(s)" + "agendada(s)" junto — só "tarefa" sozinho já é
# usado por tarefas_pessoais.py (lista sem prazo) pra listar/adicionar/
# concluir; sem essa palavra extra os dois sistemas colidiriam no mesmo
# texto ("quais tarefas eu tenho" continua sendo da lista sem prazo).
_PALAVRA_TAREFA = re.compile(r"\btarefas?\b", re.IGNORECASE)
_PALAVRA_AGENDADA = re.compile(r"\bagendad[ao]s?\b", re.IGNORECASE)
_VERBO_CONSULTA = re.compile(r"\b(ver|ve|mostr\w*|quais?|list\w*|tenho|que)\b", re.IGNORECASE)


def eh_pedido_de_listar_tasks(texto: str) -> bool:
    return bool(
        _PALAVRA_TAREFA.search(texto) and _PALAVRA_AGENDADA.search(texto) and _VERBO_CONSULTA.search(texto)
    )


def resolver_listar_tasks() -> str:
    ativas = listar_tasks_ativas()
    if not ativas:
        return "Você não tem nenhuma tarefa agendada."
    linhas = []
    for t in ativas:
        quando = datetime.fromisoformat(t["due_at"])
        recorrencia = json.loads(t["recurrence"]) if t["recurrence"] else None
        linhas.append(f"#{t['id']} {t['title']} — {_formatar_quando(quando)}{_formatar_recorrencia(recorrencia)}")
    if len(linhas) == 1:
        return f"Você tem 1 tarefa agendada: {linhas[0]}."
    return f"Você tem {len(linhas)} tarefas agendadas:\n" + "\n".join(linhas)


# ── API (uso programático — widget/mobile/testes) ────────────────────────
def criar_task_estruturada(
    title: str,
    due_at: datetime,
    description: str = "",
    recurrence: dict | None = None,
    priority: str = "normal",
    source: str = "api",
    actions: list[str] | None = None,
) -> int:
    """Cria uma tarefa sem passar pelo parser de linguagem natural —
    usado por testes e por qualquer chamada programática futura."""
    return _criar_task_db(
        title=title,
        due_at=due_at.isoformat(),
        description=description,
        recurrence=json.dumps(recurrence) if recurrence else None,
        priority=priority,
        source=source,
        actions=json.dumps(actions) if actions else '["notification"]',
    )


def cancelar_task(task_id: int) -> str:
    task = obter_task(task_id)
    if task is None:
        return f"Não achei nenhuma tarefa #{task_id}."
    if task["status"] in ("completed", "cancelled", "failed"):
        return f"Tarefa #{task_id} já está {task['status']}, não tem o que cancelar."
    _cancelar_task_db(task_id)
    return f"Tarefa #{task_id} ({task['title']}) cancelada."


def concluir_task_manualmente(task_id: int) -> str:
    """Marca como concluída antes do horário — não conta como disparo
    pro scheduler, então uma tarefa recorrente concluída manualmente NÃO
    reagenda a próxima ocorrência sozinha (fica completed de vez; crie
    outra se quiser continuar a série)."""
    task = obter_task(task_id)
    if task is None:
        return f"Não achei nenhuma tarefa #{task_id}."
    if task["status"] in ("completed", "cancelled", "failed"):
        return f"Tarefa #{task_id} já está {task['status']}."
    marcar_task_concluida(task_id, datetime.now().isoformat())
    return f"Tarefa #{task_id} ({task['title']}) marcada como concluída."


def editar_task(task_id: int, **campos) -> str:
    """Edita título/prazo/prioridade/descrição de uma tarefa que ainda
    não rodou. `due_at`, se passado, deve ser um datetime."""
    task = obter_task(task_id)
    if task is None:
        return f"Não achei nenhuma tarefa #{task_id}."
    if "due_at" in campos and isinstance(campos["due_at"], datetime):
        campos["due_at"] = campos["due_at"].isoformat()
    atualizar_task(task_id, **campos)
    return f"Tarefa #{task_id} atualizada."


# ── Scheduler ─────────────────────────────────────────────────────────
def _executar_acoes(task: dict) -> str:
    """Roda cada ação da tarefa — hoje só 'notification' existe de
    verdade. Qualquer outra ação (open_app, run_script...) levanta
    ValueError de propósito: o campo já existe no schema pensando no
    futuro, mas nenhuma dessas ações roda de verdade ainda (quando
    rodarem, cada uma passa pelo Permission Manager antes)."""
    acoes = json.loads(task["actions"] or '["notification"]')
    resultados = []
    for acao in acoes:
        if acao == "notification":
            _notificar_desktop(task)
            resultados.append("notificado")
        else:
            raise ValueError(
                f"Ação '{acao}' ainda não implementada — Task Manager só executa 'notification' por enquanto."
            )
    return "; ".join(resultados)


def _notificar_desktop(task: dict) -> None:
    try:
        from winotify import Notification

        toast = Notification(app_id="Sofos", title="Tarefa", msg=task["title"])
        toast.show()
    except Exception as exc:
        print(f"[tasks] não consegui mostrar o toast do Windows: {exc}")


def checar_tasks_e_executar() -> None:
    """Chamado periodicamente pela mesma thread de fundo que confere
    lembretes (widget.py) — dispara toda tarefa vencida, uma de cada
    vez, e decide o próximo estado dela (completed/scheduled/failed)."""
    agora = datetime.now()
    for task in tasks_vencidas(agora.isoformat()):
        marcar_task_executando(task["id"])
        try:
            _executar_acoes(task)
        except Exception as exc:
            marcar_task_falhou(task["id"], str(exc))
            continue

        recorrencia = json.loads(task["recurrence"]) if task["recurrence"] else None
        if recorrencia is None:
            marcar_task_concluida(task["id"], agora.isoformat())
        else:
            due_atual = datetime.fromisoformat(task["due_at"])
            proxima = _proxima_execucao(recorrencia, apos=due_atual)
            marcar_task_agendada_de_novo(task["id"], proxima.isoformat())
