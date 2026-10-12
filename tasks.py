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
#      pelo relógio do servidor sempre ligado (relogio.py)
#    - API         → as funções públicas deste módulo (criar/listar/
#      cancelar/editar/concluir)
#
#  Escopo atual (de propósito): a única "ação" que uma tarefa executa
#  de verdade é notificar (vira um lembrete vencido). O campo `actions` já
#  existe na Task Store pensando no futuro (abrir programa, rodar
#  script...), mas rodar qualquer ação além de "notification" ainda
#  não está implementado — cada uma delas vai precisar passar pelo
#  Permission Manager (permissions.py) antes de existir de verdade.
# ============================================================

from __future__ import annotations

import calendar
import json
import re
import unicodedata
from datetime import datetime, timedelta

import context_manager
from db import (
    atualizar_task,
    cancelar_task as _cancelar_task_db,
    criar_lembrete,
    criar_task as _criar_task_db,
    listar_tasks,
    listar_tasks_ativas,
    marcar_task_agendada_de_novo,
    marcar_task_concluida,
    marcar_task_executando,
    marcar_task_falhou,
    obter_task,
    tasks_aguardando_evento,
    tasks_vencidas,
)
import tarefas_store
from lembretes import DIAS_SEMANA, interpretar_pedido, resolver_referencia_de_dia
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
def _criar_tarefa_com_lembrete(titulo: str, prioridade: str, prazo: datetime | None, **task) -> int:
    """Desde a lista única (tarefas_store.py), o que o chat cria aqui é uma
    TAREFA da lista, e a linha de `tasks` vira o lembrete dela (scheduler,
    recorrência e evento continuam todos daqui). O número que o Pedro vê
    (#N) é o da tarefa, o mesmo da tela."""
    tarefa_id = tarefas_store.criar_tarefa(
        titulo,
        prioridade=tarefas_store.PRIORIDADE_DE_TASK.get(prioridade, "media"),
        prazo=prazo.isoformat(timespec="minutes") if prazo else None,
    )
    task_id = _criar_task_db(title=titulo, priority=prioridade, tarefa_id=tarefa_id, **task)
    tarefas_store.registrar_evento(
        tarefa_id, f"Lembrete criado: {descrever_lembrete(obter_task(task_id))}", {"tipo": "lembrete_criado"}
    )
    return tarefa_id


# ── Lembretes pela tela da tarefa (/mobile) ─────────────────────────────
# Mesmo parser do chat — "amanhã 14h", "toda segunda 8h", "quando eu
# chegar em casa" — mais data explícita ("20/10 14h") e o valor do campo
# de data/hora do celular ("2026-10-20T14:00").
_DATA_EXPLICITA = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b")
_DATA_ISO = re.compile(r"^\s*(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})")


def _hora_do_texto(texto: str, agora: datetime) -> tuple[int, int] | None:
    # "aviso": interpretar_pedido exige sobrar um conteúdo depois de tirar
    # a data (mesmo truque de lembretes._novo_horario).
    lido = interpretar_pedido(f"{texto} aviso", agora)
    return (lido[0].hour, lido[0].minute) if lido else None


def interpretar_quando(texto: str, agora: datetime | None = None) -> dict:
    """Texto curto de "quando avisar" → campos de uma linha de `tasks`.
    ValueError com uma frase pro Pedro se não entender ou já tiver passado."""
    agora = agora or datetime.now()
    texto = (texto or "").strip()
    if not texto:
        raise ValueError("Diz quando avisar — ex: amanhã 14h, toda segunda 8h, quando eu chegar em casa.")

    if _GATILHO_EVENTO_CRIAR.search(texto):
        lido = interpretar_pedido_de_task_evento(f"{texto} aviso", agora)
        if lido:
            _, evento, local, nao_antes, _, recorrente = lido
            return {
                "due_at": nao_antes.isoformat(),
                "recurrence": None,
                "trigger_type": "event",
                "trigger_data": json.dumps({"evento": evento, "local": local, "recorrente": recorrente}),
            }

    m = _DATA_ISO.match(texto)
    if m:
        quando = datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}")
        if quando <= agora:
            raise ValueError("Esse horário já passou.")
        return {"due_at": quando.isoformat(), "recurrence": None, "trigger_type": "time", "trigger_data": None}

    recorrencia, restante = _extrair_recorrencia(texto)
    if recorrencia is not None:
        hora, minuto = _hora_do_texto(restante, agora) or (9, 0)
        quando = _primeira_execucao(recorrencia, hora, minuto, agora)
        return {"due_at": quando.isoformat(), "recurrence": json.dumps(recorrencia), "trigger_type": "time", "trigger_data": None}

    m = _DATA_EXPLICITA.search(texto)
    if m:
        dia, mes = int(m.group(1)), int(m.group(2))
        ano = int(m.group(3)) if m.group(3) else agora.year
        if ano < 100:
            ano += 2000
        hora, minuto = _hora_do_texto(_remover_trecho(texto, m), agora) or (9, 0)
        try:
            quando = datetime(ano, mes, dia, hora, minuto)
        except ValueError as e:
            raise ValueError("Essa data não existe.") from e
        if quando <= agora and not m.group(3):
            quando = quando.replace(year=ano + 1)  # "05/01" dito em outubro = ano que vem
        if quando <= agora:
            raise ValueError("Esse horário já passou.")
        return {"due_at": quando.isoformat(), "recurrence": None, "trigger_type": "time", "trigger_data": None}

    lido = interpretar_pedido(f"{texto} aviso", agora)
    if lido is None:
        raise ValueError("Não entendi quando — tenta tipo 'amanhã 14h', '20/10 9h' ou 'toda segunda 8h'.")
    return {"due_at": lido[0].isoformat(), "recurrence": None, "trigger_type": "time", "trigger_data": None}


def descrever_lembrete(task: dict) -> str:
    """Data absoluta (não "amanhã"): o texto fica guardado na timeline."""
    if task["trigger_type"] == "event":
        dados = json.loads(task["trigger_data"] or "{}")
        texto = _formatar_gatilho_evento(dados.get("evento"), dados.get("local", "casa"))
        return texto + (" (sempre)" if dados.get("recorrente") else "")
    recorrencia = json.loads(task["recurrence"]) if task["recurrence"] else None
    return datetime.fromisoformat(task["due_at"]).strftime("%d/%m %H:%M") + _formatar_recorrencia(recorrencia)


def _lembrete_ativo_da_tarefa(task_id: int) -> dict:
    task = obter_task(task_id)
    if task is None or not task.get("tarefa_id") or task["status"] not in ("pending", "scheduled"):
        raise LookupError(f"Lembrete #{task_id} não existe ou já foi encerrado.")
    return task


def criar_lembrete_da_tarefa(tarefa_id: int, quando: str) -> int:
    tarefa = tarefas_store.obter_tarefa(tarefa_id)
    if tarefa is None:
        raise LookupError(f"Tarefa #{tarefa_id} não existe.")
    if tarefa["status"] == "concluida":
        raise ValueError("A tarefa já está concluída — reabra antes de criar lembrete.")
    campos = interpretar_quando(quando)
    prioridade = {v: k for k, v in tarefas_store.PRIORIDADE_DE_TASK.items()}.get(tarefa["prioridade"], "normal")
    task_id = _criar_task_db(title=tarefa["titulo"], priority=prioridade, source="mobile", tarefa_id=tarefa_id, **campos)
    tarefas_store.registrar_evento(
        tarefa_id, f"Lembrete criado: {descrever_lembrete(obter_task(task_id))}", {"tipo": "lembrete_criado"}
    )
    return task_id


def reagendar_lembrete(task_id: int, quando: str) -> int:
    """Devolve o id da tarefa dona do lembrete."""
    task = _lembrete_ativo_da_tarefa(task_id)
    antes = descrever_lembrete(task)
    atualizar_task(task_id, **interpretar_quando(quando))
    depois = descrever_lembrete(obter_task(task_id))
    tarefas_store.registrar_evento(
        task["tarefa_id"], f"Lembrete reagendado: {antes} → {depois}", {"tipo": "lembrete_reagendado"}
    )
    return task["tarefa_id"]


def cancelar_lembrete_da_tarefa(task_id: int) -> int:
    task = _lembrete_ativo_da_tarefa(task_id)
    _cancelar_task_db(task_id)
    tarefas_store.registrar_evento(
        task["tarefa_id"], f"Lembrete cancelado: {descrever_lembrete(task)}", {"tipo": "lembrete_cancelado"}
    )
    return task["tarefa_id"]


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
    task_id = _criar_tarefa_com_lembrete(
        titulo,
        prioridade,
        prazo=None if recorrencia else quando,
        due_at=quando.isoformat(),
        recurrence=recurrence_json,
        source=source,
    )
    # tasks.py não passa pelo Tool Registry (roteador determinístico
    # próprio, sem tool-calling do Ollama) — por isso o Context Manager é
    # alimentado direto aqui, no ponto real de sucesso (task_id só existe
    # se o INSERT no Task Store deu certo), não em tools_registry.py.
    context_manager.update_from_result("task", "tarefa", str(task_id), {"id": task_id, "title": titulo})
    return variar(
        f"Tarefa #{task_id} criada: {titulo}, {_formatar_quando(quando)}{_formatar_recorrencia(recorrencia)}.",
        f"Beleza, tarefa #{task_id} — {titulo}, {_formatar_quando(quando)}{_formatar_recorrencia(recorrencia)}.",
        f"Anotado: tarefa #{task_id} ({titulo}) {_formatar_quando(quando)}{_formatar_recorrencia(recorrencia)}.",
    )


# ── Lembrete diário implícito ("me lembre de tirar o lixo", sem data) ────
# Decidido com o Pedro: "me lembre DE/PRA/PARA X" sem NENHUMA data/hora
# reconhecida não é um pedido incompleto — é pra virar recorrente diária,
# começando já, até ele cancelar (mesma máquina de recorrência de
# resolver_criar_task, só que devolvendo o conteúdo direto tocando na
# criação, sem esperar horário nenhum). Conector "que" ("lembra QUE eu
# trabalho tal lugar") é diferente de propósito — isso é um FATO pra
# memória (memory.py, via tool-calling do Ollama), não uma ação recorrente,
# então _CONECTOR_ACAO_DIARIA só aceita de/pra/para, nunca "que".
_VERBO_LEMBRAR_DIARIO = re.compile(r"\b(me\s+)?lembr\w*\b", re.IGNORECASE)
_CONECTOR_ACAO_DIARIA = re.compile(r"^\s*(de|pra|para)\s+", re.IGNORECASE)


def interpretar_pedido_de_lembrete_diario(texto: str, agora: datetime | None = None) -> str | None:
    """Devolve o título ou None se: não tiver o verbo lembrar, JÁ tiver
    uma data/hora reconhecida (isso é lembretes.py normal, não aqui), ou
    o que vem logo depois do verbo não for "de/pra/para" (frase com "que"
    é fato pra memória, não ação — ou simplesmente não bate um padrão
    reconhecido)."""
    agora = agora or datetime.now()

    if not _VERBO_LEMBRAR_DIARIO.search(texto):
        return None
    if interpretar_pedido(texto, agora) is not None:
        return None  # já tem data/hora — fluxo normal de lembretes.py cuida disso

    sem_verbo = _VERBO_LEMBRAR_DIARIO.sub("", texto, count=1).strip(" ,.")
    m = _CONECTOR_ACAO_DIARIA.match(sem_verbo)
    if not m:
        return None

    titulo = re.sub(r"\s{2,}", " ", sem_verbo[m.end() :]).strip(" .,")
    return titulo or None


def eh_pedido_de_lembrete_diario(texto: str) -> bool:
    return interpretar_pedido_de_lembrete_diario(texto) is not None


def resolver_lembrete_diario(texto: str, source: str = "chat") -> str:
    titulo = interpretar_pedido_de_lembrete_diario(texto)
    if titulo is None:
        return "Não entendi o que devo lembrar."

    agora = datetime.now()
    recorrencia = {"tipo": "diaria"}
    task_id = _criar_tarefa_com_lembrete(
        titulo,
        "normal",
        prazo=None,
        due_at=agora.isoformat(),  # já vencida de propósito — dispara no próximo tick do scheduler
        recurrence=json.dumps(recorrencia),
        source=source,
    )
    return variar(
        f"Tarefa #{task_id} criada: {titulo}, todo dia a partir de agora (cancela quando quiser).",
        f"Beleza, tarefa #{task_id} — {titulo}, todo dia a partir de agora até você cancelar.",
        f"Anotado: tarefa #{task_id} ({titulo}), vou lembrar todo dia a partir de agora.",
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
        if t.get("trigger_type") == "event":
            dados = json.loads(t["trigger_data"] or "{}")
            gatilho = _formatar_gatilho_evento(
                dados.get("evento", "chegada"), dados.get("local", "casa"), datetime.fromisoformat(t["due_at"])
            )
            linhas.append(f"#{t.get('tarefa_id') or t['id']} {t['title']} — {gatilho}")
        else:
            quando = datetime.fromisoformat(t["due_at"])
            recorrencia = json.loads(t["recurrence"]) if t["recurrence"] else None
            linhas.append(
                f"#{t.get('tarefa_id') or t['id']} {t['title']} — {_formatar_quando(quando)}{_formatar_recorrencia(recorrencia)}"
            )
    if len(linhas) == 1:
        return f"Você tem 1 tarefa agendada: {linhas[0]}."
    return f"Você tem {len(linhas)} tarefas agendadas:\n" + "\n".join(linhas)


# ── Cancelar tarefa (chat) ────────────────────────────────────────────────
# Exige "tarefa" + um número junto do verbo de cancelar — sem isso ia
# colidir com tarefas_pessoais.py (que cancela/conclui por TÍTULO, não por
# número, e usa "concluir"/"terminei", verbos diferentes destes).
_GATILHO_CANCELAR_TASK = re.compile(
    r"\b(?:cancela|cancelar|cancele|apaga|apagar|apague|remove|remover|remova|"
    r"exclui|excluir|exclua|deleta|deletar|delete)\b"
    r"\s+(?:a\s+|essa\s+|aquela\s+)?tarefa\b\s*(?:agendada\s*)?(?:n[uú]mero\s+|#)?(\d+)",
    re.IGNORECASE,
)


def interpretar_pedido_de_cancelar_task(texto: str) -> int | None:
    m = _GATILHO_CANCELAR_TASK.search(texto)
    return int(m.group(1)) if m else None


def eh_pedido_de_cancelar_task(texto: str) -> bool:
    return interpretar_pedido_de_cancelar_task(texto) is not None


def resolver_cancelar_task(texto: str) -> str:
    numero = interpretar_pedido_de_cancelar_task(texto)
    if numero is None:
        return "Não entendi qual tarefa cancelar — diz o número, tipo 'cancela a tarefa 5'."
    # O número que aparece na tela e nas respostas do chat é o da tarefa da
    # lista (tarefas_store) — cancelar tira ela da lista junto com os avisos.
    tarefa = tarefas_store.obter_tarefa(numero)
    if tarefa is not None:
        tarefas_store.excluir_tarefa(numero)
        return f"Tarefa #{numero} ({tarefa['titulo']}) cancelada."
    return cancelar_task(numero)


# ── Tarefas por EVENTO ("quando eu chegar em casa...") ──────────────────
# Diferente do resto do módulo (gatilho = horário): aqui o gatilho é o
# usuário dizendo "cheguei"/"saí" depois. due_at continua existindo no
# schema (NOT NULL) mas vira só "não antes de" — usado pra "amanhã quando
# eu chegar em casa..." não disparar hoje — quem checa de verdade é
# resolver_evento_usuario, nunca o polling de tasks_vencidas (que já
# ignora trigger_type='event', ver db.py).
# Prefixos de local SEPARADOS por evento de propósito — "de/do/da" só faz
# sentido depois de "sair" ("sair DE casa", "sair DO trabalho"; "chegar
# DE" não é local nenhum em português, é outra coisa: "cheguei DE viagem").
# Visto ao vivo um bug real por causa disso: usando "de/do/da" também
# depois de "chegar", "quando eu chegar DE colocar autorização na mochila"
# (a intenção era "quando eu chegar [em casa], [de] colocar a autorização
# na mochila" — SEM local nenhum, "de colocar..." é o CONTEÚDO do lembrete)
# casava "colocar" como se fosse o LOCAL, virando lixo. Por isso o local
# depois de "chegar" é OPCIONAL (sem ele, assume "casa" — mesmo padrão já
# usado em _GATILHO_CHEGADA) e só aceita em/no/na/à/ao, nunca de/do/da.
# "eu" opcional de propósito — visto ao vivo o Whisper transcrevendo
# "quando chegar em casa" (sem o "eu", construção válida em português com
# sujeito implícito) e o gatilho não bater por causa disso, caindo no
# lembrete comum de horário fixo (virou "às 09:00" em vez de esperar o
# evento de chegada de verdade).
_GATILHO_EVENTO_CRIAR = re.compile(
    r"\b(quando|sempre\s+que|toda\s+vez\s+que)\s+(?:eu\s+)?"
    r"(?:(chegar)(?:\s+(?:em|no|na|à|ao)\s+([a-zà-ú]+))?"
    r"|(sair)\s+(?:de|do|da)\s+([a-zà-ú]+))",
    re.IGNORECASE,
)
# "chegue"/"chegou" além de "cheguei" de propósito — visto ao vivo o
# Whisper transcrevendo "Sofos, cheguei" como "Sofos, chegue" (dito por
# voz, ver escuta contínua em widget.py): "cheguei" é fácil de confundir
# nesse ditongo, então aceita as variações mais comuns em vez de exigir a
# forma verbal exata. Mesma ideia pro "saí"/"saiu" de _GATILHO_SAIDA.
_GATILHO_CHEGADA = re.compile(r"\bcheg(?:uei|ue|ou)\b(?:\s+(?:em|no|na|à|ao)\s+([a-zà-ú]+))?", re.IGNORECASE)
_GATILHO_SAIDA = re.compile(r"\bsa(?:í|i|iu)\b\s+(?:de|do|da)\s+([a-zà-ú]+)", re.IGNORECASE)

_VERBO_LEMBRAR_EVENTO = re.compile(r"\b(me\s+)?lembr\w*\b", re.IGNORECASE)
_CONECTOR_INICIAL_EVENTO = re.compile(r"^\s*(de|que|pra|para|sobre)\s+", re.IGNORECASE)


def _normalizar_local(local: str | None) -> str:
    """casa/trabalho/escola/etc — minúsculo e sem acento, pra "em casa" e
    "cheguei em casa" combinarem mesmo com sotaque de digitação diferente.
    Sem local dito, assume "casa" (o caso mais comum: "Sofos, cheguei")."""
    local = (local or "casa").strip().lower()
    return unicodedata.normalize("NFKD", local).encode("ascii", "ignore").decode("ascii")


def _limpar_conteudo_evento(restante: str) -> str:
    sem_verbo = _VERBO_LEMBRAR_EVENTO.sub("", restante, count=1).strip(" ,.")
    sem_conector = _CONECTOR_INICIAL_EVENTO.sub("", sem_verbo).strip()
    return re.sub(r"\s{2,}", " ", sem_conector).strip(" .,")


def _formatar_nao_antes(nao_antes: datetime) -> str:
    """Sufixo tipo " a partir de amanhã" — vazio se `nao_antes` já é
    hoje ou passado (ou seja, o evento vale a qualquer momento, sem
    precisar avisar nada). Existe pra corrigir um problema real de
    transparência: "amanhã quando eu chegar em casa..." já ERA respeitado
    de verdade (due_at some ficava com a data certa), mas a confirmação
    nunca dizia isso — o usuário não tinha como saber pela resposta se o
    "amanhã" tinha sido entendido ou ignorado."""
    hoje = datetime.now().date()
    if nao_antes.date() <= hoje:
        return ""
    if nao_antes.date() == hoje + timedelta(days=1):
        return " a partir de amanhã"
    return f" a partir de {_NOMES_DIA_SEMANA[nao_antes.weekday()]} ({nao_antes.strftime('%d/%m')})"


def _formatar_gatilho_evento(evento: str, local: str, nao_antes: datetime | None = None) -> str:
    gatilho = f"quando você chegar em {local}" if evento == "chegada" else f"quando você sair de {local}"
    if nao_antes is not None:
        gatilho += _formatar_nao_antes(nao_antes)
    return gatilho


def interpretar_pedido_de_task_evento(texto: str, agora: datetime | None = None):
    """Extrai (titulo, evento, local, nao_antes, prioridade, recorrente) de
    um pedido tipo 'quando eu chegar em casa, me lembre de X' ou 'sempre
    que eu sair do trabalho, me lembre de Y'. None se não achar o gatilho
    ou não sobrar título nenhum depois de tirar o gatilho."""
    agora = agora or datetime.now()

    m = _GATILHO_EVENTO_CRIAR.search(texto)
    if not m:
        return None
    recorrente = m.group(1).lower() != "quando"
    if m.group(2):  # ramo "chegar" — local opcional, grupo 3
        evento = "chegada"
        local = _normalizar_local(m.group(3))
    else:  # ramo "sair" — local obrigatório, grupo 5
        evento = "saida"
        local = _normalizar_local(m.group(5))
    restante = _remover_trecho(texto, m)

    prioridade, restante = _extrair_prioridade(restante)

    ref = resolver_referencia_de_dia(restante, agora)
    if ref is not None:
        data, restante = ref
        nao_antes = datetime.combine(data, datetime.min.time())
    else:
        nao_antes = agora

    titulo = _limpar_conteudo_evento(restante)
    if not titulo:
        return None
    return titulo, evento, local, nao_antes, prioridade, recorrente


def eh_pedido_de_criar_task_evento(texto: str) -> bool:
    return interpretar_pedido_de_task_evento(texto) is not None


def resolver_criar_task_evento(texto: str, source: str = "chat") -> str:
    resultado = interpretar_pedido_de_task_evento(texto)
    if resultado is None:
        return "Não entendi o que lembrar nem o evento — tenta algo tipo 'quando eu chegar em casa, me lembre de X'."
    titulo, evento, local, nao_antes, prioridade, recorrente = resultado

    trigger_data = json.dumps({"evento": evento, "local": local, "recorrente": recorrente})
    task_id = _criar_tarefa_com_lembrete(
        titulo,
        prioridade,
        prazo=None,
        due_at=nao_antes.isoformat(),
        source=source,
        trigger_type="event",
        trigger_data=trigger_data,
    )
    gatilho_desc = _formatar_gatilho_evento(evento, local, nao_antes)
    return variar(
        f"Tarefa #{task_id} criada: {titulo}, {gatilho_desc}.",
        f"Beleza, tarefa #{task_id} — {titulo}, {gatilho_desc}.",
        f"Anotado: tarefa #{task_id} ({titulo}) {gatilho_desc}.",
    )


def interpretar_evento_usuario(texto: str) -> tuple[str, str] | None:
    """"Cheguei"/"cheguei em casa"/"saí do trabalho" — devolve (evento,
    local) ou None se a frase não for um gatilho de evento reconhecido."""
    m = _GATILHO_CHEGADA.search(texto)
    if m:
        return "chegada", _normalizar_local(m.group(1))
    m = _GATILHO_SAIDA.search(texto)
    if m:
        return "saida", _normalizar_local(m.group(1))
    return None


def eh_pedido_de_evento_usuario(texto: str) -> bool:
    return interpretar_evento_usuario(texto) is not None


def _combina_evento(task: dict, evento: str, local: str) -> bool:
    dados = json.loads(task["trigger_data"] or "{}")
    return dados.get("evento") == evento and dados.get("local") == local


def resolver_evento_usuario(texto: str) -> str | None:
    """Chamado quando o usuário diz "cheguei"/"saí de X" — dispara toda
    tarefa por evento esperando esse evento+local, notifica e marca
    completed (ou volta a esperar, se `recorrente`). Só devolve None se a
    frase nem for um gatilho de evento — uma vez que o gatilho bateu,
    SEMPRE devolve alguma frase (mesmo sem tarefa pendente), pra quem
    chama (widget/mobile) nunca ficar mudo depois de interceptar a
    mensagem."""
    resultado = interpretar_evento_usuario(texto)
    if resultado is None:
        return None
    evento, local = resultado

    saudacao = "Bem-vindo de volta!" if evento == "chegada" else "Até mais!"

    agora = datetime.now()
    candidatas = [
        t for t in tasks_aguardando_evento(agora.isoformat()) if _combina_evento(t, evento, local)
    ]
    if not candidatas:
        return saudacao

    titulos = []
    for task in candidatas:
        marcar_task_executando(task["id"])
        try:
            _notificar_desktop(task)
        except Exception as exc:
            marcar_task_falhou(task["id"], str(exc))
            continue
        dados = json.loads(task["trigger_data"] or "{}")
        if dados.get("recorrente"):
            marcar_task_agendada_de_novo(task["id"], task["due_at"])
        else:
            marcar_task_concluida(task["id"], agora.isoformat())
        titulos.append(task["title"])

    if not titulos:
        return saudacao
    if len(titulos) == 1:
        return f"{saudacao} Você pediu pra eu te lembrar: {titulos[0]}."
    return f"{saudacao} Você pediu pra eu te lembrar de:\n" + "\n".join(f"- {t}" for t in titulos)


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
            # Vira um lembrete vencido agora em vez de toast direto: quem
            # dispara é o relógio do servidor (relogio.py, no notebook), onde
            # um toast não seria visto por ninguém. Como lembrete, sai push
            # pro celular pelo servidor e toast no PC pelo widget — mesma
            # ideia de agenda.py/financas.py.
            criar_lembrete(task["title"], datetime.now().isoformat(timespec="seconds"))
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
    """Chamado periodicamente pelo relógio do servidor (relogio.py) —
    dispara toda tarefa vencida, uma de cada vez, e decide o próximo estado dela (completed/scheduled/failed)."""
    agora = datetime.now()
    for task in tasks_vencidas(agora.isoformat()):
        marcar_task_executando(task["id"])
        try:
            _executar_acoes(task)
        except Exception as exc:
            marcar_task_falhou(task["id"], str(exc))
            continue
        if task.get("tarefa_id"):
            tarefas_store.registrar_evento(task["tarefa_id"], "Lembrete disparado", {"tipo": "lembrete_disparado"})

        recorrencia = json.loads(task["recurrence"]) if task["recurrence"] else None
        if recorrencia is None:
            marcar_task_concluida(task["id"], agora.isoformat())
        else:
            due_atual = datetime.fromisoformat(task["due_at"])
            proxima = _proxima_execucao(recorrencia, apos=due_atual)
            marcar_task_agendada_de_novo(task["id"], proxima.isoformat())
