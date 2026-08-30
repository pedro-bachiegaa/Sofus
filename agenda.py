"""Agenda (Google Calendar) — leitura pessoal + trabalho, mesma conta de
serviço já usada pelo Nexo (secrets/financas-firebase-adminsdk.json).
Cada uma das duas agendas foi compartilhada manualmente com essa conta de
serviço (calendar.google.com → Configurações → Compartilhar com pessoas
específicas → "Ver todos os detalhes do evento") — nada aqui cria ou
edita evento, só lê.
"""

import re
from datetime import datetime, timedelta

from google.oauth2 import service_account
from googleapiclient.discovery import build

from config import AGENDA_ANTECEDENCIA_MINUTOS, AGENDA_TRABALHO_EMAIL, BASE_DIR, NEXO_GOOGLE_EMAIL
from lembretes import resolver_referencia_de_dia

_CRED_PATH = BASE_DIR / "secrets" / "financas-firebase-adminsdk.json"
_ESCOPO = ["https://www.googleapis.com/auth/calendar.readonly"]

_servico = None


def agenda_configurada() -> bool:
    return _CRED_PATH.exists() and bool(NEXO_GOOGLE_EMAIL)


def _servico_calendar():
    global _servico
    if _servico is None:
        credenciais = service_account.Credentials.from_service_account_file(str(_CRED_PATH), scopes=_ESCOPO)
        _servico = build("calendar", "v3", credentials=credenciais, cache_discovery=False)
    return _servico


def _eventos_do_dia(calendar_id: str, dia) -> list[dict]:
    inicio = datetime.combine(dia, datetime.min.time()).astimezone()
    fim = inicio + timedelta(days=1)
    resultado = (
        _servico_calendar()
        .events()
        .list(
            calendarId=calendar_id,
            timeMin=inicio.isoformat(),
            timeMax=fim.isoformat(),
            singleEvents=True,
            orderBy="startTime",
        )
        .execute()
    )
    return resultado.get("items", [])


def _titulo_evento(evento: dict) -> str:
    titulo = evento.get("summary")
    if titulo is None:
        # Evento marcado como "Privado" no Calendar — o Google esconde o
        # título de quem não é organizador/convidado, mesmo com a
        # permissão máxima de compartilhamento ("Ver todos os detalhes").
        # Não tem workaround por API; "(sem título)" parecia bug, isso
        # aqui deixa claro que é escolha de privacidade do próprio evento.
        titulo = "compromisso privado" if evento.get("visibility") == "private" else "(sem título)"
    return titulo


def _formatar_evento(evento: dict) -> str:
    inicio = evento.get("start", {})
    titulo = _titulo_evento(evento)
    if "dateTime" in inicio:
        hora = datetime.fromisoformat(inicio["dateTime"]).strftime("%H:%M")
        return f"{hora}: {titulo}"
    return f"dia todo: {titulo}"


def _eventos_do_dia_estruturados(dia) -> list[dict]:
    """Cada item: {"inicio": datetime com timezone (None se for evento de
    dia inteiro, que não tem hora pra comparar), "titulo": só o título
    bruto (sem hora/rótulo), "texto": já formatado pra exibir}. `dia` é um
    date qualquer, não só hoje — base tanto pra listar o dia inteiro
    quanto pra achar só o próximo que ainda não passou (quando `dia` é
    hoje) quanto pro lembrete automático antes de cada compromisso."""
    if not agenda_configurada():
        return []
    itens = []
    for calendar_id, rotulo in ((NEXO_GOOGLE_EMAIL, None), (AGENDA_TRABALHO_EMAIL, "trabalho")):
        if not calendar_id:
            continue
        try:
            eventos = _eventos_do_dia(calendar_id, dia)
        except Exception:
            continue
        for ev in eventos:
            inicio_raw = ev.get("start", {}).get("dateTime")
            inicio = datetime.fromisoformat(inicio_raw) if inicio_raw else None
            titulo = _titulo_evento(ev)
            texto = _formatar_evento(ev)
            itens.append({
                "inicio": inicio,
                "titulo": f"{titulo} ({rotulo})" if rotulo else titulo,
                "texto": f"{texto} ({rotulo})" if rotulo else texto,
            })
    return itens


def _eventos_de_hoje_estruturados() -> list[dict]:
    return _eventos_do_dia_estruturados(datetime.now().date())


def eventos_de_hoje_texto() -> list[str]:
    """Lista formatada ("HH:MM: Título", ou "(trabalho)" no final quando
    vier da agenda do trabalho) de TODOS os eventos de hoje, passados e
    futuros — usado pelo resumo.py e por resolver_agenda_hoje."""
    return [e["texto"] for e in _eventos_de_hoje_estruturados()]


def proximo_compromisso_texto() -> str | None:
    """Só o próximo evento com horário que ainda NÃO começou, comparando
    com a hora atual — None se não sobrar nenhum hoje. Eventos de dia
    inteiro (sem hora) ficam de fora dessa comparação, já que não dá pra
    dizer se "já passaram"."""
    agora = datetime.now().astimezone()
    futuros = [e for e in _eventos_de_hoje_estruturados() if e["inicio"] is not None and e["inicio"] > agora]
    if not futuros:
        return None
    return min(futuros, key=lambda e: e["inicio"])["texto"]


_PALAVRA_AGENDA = re.compile(r"\bagenda\b|\bcompromissos?\b|\breuni(ão|ao|ões|oes)\b", re.IGNORECASE)
_PALAVRA_PROXIMO_COMPROMISSO = re.compile(
    r"\bpr[oó]xim[oa]\s+(compromisso|evento|reuni[aã]o)\b", re.IGNORECASE
)
# "amanhã"/"depois de amanhã"/dia da semana — NÃO inclui "hoje" de
# propósito, esse continua caindo em eh_pedido_de_agenda_hoje (mais
# simples, sem precisar resolver data nenhuma).
_PALAVRA_DIA_ESPECIFICO = re.compile(
    r"\bamanh[ãa]\b|\bdepois\s+de\s+amanh[ãa]\b|"
    r"\b(domingo|segunda(?:-feira)?|ter[çc]a(?:-feira)?|quarta(?:-feira)?|"
    r"quinta(?:-feira)?|sexta(?:-feira)?|s[áa]bado)\b",
    re.IGNORECASE,
)


def eh_pedido_de_agenda_hoje(texto: str) -> bool:
    return bool(_PALAVRA_AGENDA.search(texto))


def eh_pedido_de_proximo_compromisso(texto: str) -> bool:
    return bool(_PALAVRA_PROXIMO_COMPROMISSO.search(texto))


def eh_pedido_de_compromisso_em_dia(texto: str) -> bool:
    """"Que horas é meu compromisso segunda", "o que eu tenho amanhã" —
    diferente de eh_pedido_de_agenda_hoje (que é só pra "hoje"/sem data
    nenhuma), exige uma referência de dia explícita."""
    return bool(_PALAVRA_AGENDA.search(texto)) and bool(_PALAVRA_DIA_ESPECIFICO.search(texto))


def resolver_agenda_hoje() -> str:
    if not agenda_configurada():
        return "A integração com a agenda ainda não está configurada."
    itens = eventos_de_hoje_texto()
    if not itens:
        return "Você não tem nada marcado na agenda hoje."
    if len(itens) == 1:
        return f"Você tem 1 compromisso hoje — {itens[0]}."
    return f"Você tem {len(itens)} compromissos hoje: " + "; ".join(itens) + "."


def resolver_proximo_compromisso() -> str:
    if not agenda_configurada():
        return "A integração com a agenda ainda não está configurada."
    proximo = proximo_compromisso_texto()
    if proximo is None:
        return "Você não tem mais nenhum compromisso hoje."
    return f"Seu próximo compromisso é: {proximo}."


def sincronizar_lembretes_agenda() -> None:
    """Cria um lembrete comum (toast + push, ver lembretes.py) pra cada
    compromisso de hoje que está entrando na janela de antecedência —
    mesma ideia do financas.py's sincronizar_lembretes_contas_fixas,
    reaproveitando o sistema de lembretes que já existe em vez de
    inventar um segundo mecanismo de aviso. Chamado pela mesma thread de
    fundo que já confere lembretes/contas fixas a cada minuto (ver
    widget.py's _checar_lembretes). Eventos de dia inteiro (sem hora)
    ficam de fora — não tem um "antes" bem definido pra eles."""
    if not agenda_configurada():
        return

    from db import criar_lembrete, listar_lembretes_pendentes

    agora = datetime.now().astimezone()
    ja_lembrados = {l["texto"] for l in listar_lembretes_pendentes(limite=200)}

    for evento in _eventos_de_hoje_estruturados():
        inicio = evento["inicio"]
        if inicio is None:
            continue
        gatilho = inicio - timedelta(minutes=AGENDA_ANTECEDENCIA_MINUTOS)
        if not (gatilho <= agora < inicio):
            continue
        texto = evento["titulo"]
        if texto in ja_lembrados:
            continue  # já criado numa checagem anterior, não duplica
        criar_lembrete(texto, agora.replace(tzinfo=None).isoformat())


def resolver_compromisso_em_dia(texto: str) -> str:
    if not agenda_configurada():
        return "A integração com a agenda ainda não está configurada."
    resultado = resolver_referencia_de_dia(texto)
    if resultado is None:
        return resolver_agenda_hoje()
    dia, _ = resultado
    itens = [e["texto"] for e in _eventos_do_dia_estruturados(dia)]
    rotulo_dia = dia.strftime("%d/%m")
    if not itens:
        return f"Você não tem nada marcado pro dia {rotulo_dia}."
    if len(itens) == 1:
        return f"No dia {rotulo_dia} você tem 1 compromisso — {itens[0]}."
    return f"No dia {rotulo_dia} você tem {len(itens)} compromissos: " + "; ".join(itens) + "."
