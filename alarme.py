"""Alarme de saída: arma quando o usuário avisa que está saindo ("Sofos,
estou saindo") e manda um Web Push pro celular a cada nova detecção de
movimento do sensor PIR (arduino.py) enquanto estiver armado — com um
cooldown entre alertas pra não virar spam de notificação se o PIR ficar
disparando repetido (alguém indo e voltando no mesmo cômodo, por exemplo).
Desarma quando o usuário diz "cheguei" (efeito colateral silencioso —
ver widget.py/llm_client.py no bloco de eh_pedido_de_evento_usuario, que
já trata "cheguei" pra tarefas por evento) ou pede explicitamente
"desativa o alarme".

100% em memória, sem persistir em disco de propósito — um reinício do
Sofos (widget ou servidor) já é um sinal forte o bastante de "começar do
zero" pra um alarme de segurança; preferível a arriscar ficar armado sem
o usuário saber depois de um crash/restart não percebido."""

import re
import threading
from datetime import datetime

import arduino
from config import SOFOS_SERIAL_PORT
from push import enviar_push

_COOLDOWN_ALERTA_SEGUNDOS = 120

_lock = threading.Lock()
_armado = False
_ultimo_alerta: datetime | None = None


def armado() -> bool:
    with _lock:
        return _armado


def armar() -> None:
    global _armado
    with _lock:
        _armado = True


def desarmar() -> None:
    global _armado
    with _lock:
        _armado = False


def _ao_detectar_movimento() -> None:
    """Registrado em arduino.py — chamado só na borda nenhum-movimento ->
    movimento, nunca a cada linha repetida do sketch."""
    global _ultimo_alerta
    if not armado():
        return  # movimento normal, sem alarme armado — não avisa nada (evita spam)

    agora = datetime.now()
    with _lock:
        if _ultimo_alerta is not None and (agora - _ultimo_alerta).total_seconds() < _COOLDOWN_ALERTA_SEGUNDOS:
            print("[ALARME] movimento com alarme armado, mas dentro do cooldown — sem novo push")
            return
        _ultimo_alerta = agora

    try:
        enviar_push(
            "Movimento detectado",
            "O sensor detectou movimento depois que você avisou que estava saindo.",
        )
        print("[ALARME] alarme armado + movimento detectado — push de alerta enviado")
    except Exception as exc:
        print(f"[ALARME] falha ao mandar o push de movimento: {exc}")


arduino.registrar_callback_movimento(_ao_detectar_movimento)


# "saindo"/"sair" sem exigir lugar nenhum de propósito — diferente do
# gatilho de evento em tasks.py (_GATILHO_SAIDA, que exige "de/do/da
# <lugar>"), aqui o caso comum é só "Sofos, estou saindo" sem dizer de
# onde, então o lugar fica implícito (assume "saindo de casa").
_PEDIDO_ARMAR = re.compile(
    r"\best(?:ou|á)\s+sa(?:indo|í)\b|\bt[oô]\s+sa(?:indo|í)\b|\bvou\s+sair\b|\bsaindo\s+de\s+casa\b|"
    r"\b(ativa|arma|liga)\s+o\s+alarme\b|\bativa\s+a\s+(vigil[âa]ncia|seguran[çc]a)\b",
    re.IGNORECASE,
)
# Só a forma explícita ("desativa o alarme") — de propósito SEM "cheguei"/
# "estou em casa" aqui: esses já são o gatilho de chegada de tasks.py
# (interpretar_evento_usuario), que widget.py/llm_client.py usam pra
# desarmar como efeito colateral, sem duplicar o regex nem competir com o
# fluxo de tarefas por evento que "cheguei" já dispara.
_PEDIDO_DESARMAR = re.compile(
    r"\b(desativa|desarma|para)\s+o\s+alarme\b",
    re.IGNORECASE,
)


def eh_pedido_de_armar_alarme(texto: str) -> bool:
    return bool(_PEDIDO_ARMAR.search(texto))


def eh_pedido_de_desarmar_alarme(texto: str) -> bool:
    return bool(_PEDIDO_DESARMAR.search(texto))


def resolver_armar_alarme(texto: str) -> str | None:
    if not eh_pedido_de_armar_alarme(texto):
        return None
    armar()
    if not SOFOS_SERIAL_PORT:
        return (
            "Ok, mas o sensor de movimento não está configurado (falta "
            "SOFOS_SERIAL_PORT no .env) — não vou conseguir te avisar de nada."
        )
    if not arduino.estado_atual()["conectado"]:
        return "Alarme armado, mas o Arduino do sensor não está conectado agora — confere a porta serial."
    return "Beleza, alarme armado — se o sensor detectar movimento, te aviso no celular."


def resolver_desarmar_alarme(texto: str) -> str | None:
    if not eh_pedido_de_desarmar_alarme(texto):
        return None
    if not armado():
        return "O alarme já estava desarmado."
    desarmar()
    return "Alarme desarmado."


# ── Tools (tool-calling explícito do LLM, ver tools_registry.py) ──────────
# Mesmo motivo do CONSULTAR_SENSOR_MOVIMENTO_TOOL em arduino.py — só cobre
# frases que fujam do vocabulário fixo dos regexes acima.
ARMAR_ALARME_TOOL = {
    "type": "function",
    "function": {
        "name": "armar_alarme_saida",
        "description": (
            "Arma o alarme de saída: a partir de agora, qualquer movimento "
            "novo detectado pelo sensor PIR (Arduino) manda um alerta pro "
            "celular do usuário. Não recebe argumento nenhum. Use quando o "
            "usuário avisar que está saindo/vai sair de casa."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

DESARMAR_ALARME_TOOL = {
    "type": "function",
    "function": {
        "name": "desarmar_alarme_saida",
        "description": (
            "Desarma o alarme de saída — para de mandar alerta de movimento "
            "pro celular. Não recebe argumento nenhum. Use quando o usuário "
            "pedir explicitamente pra desligar/cancelar o alarme (diferente "
            "de 'cheguei', que já desarma sozinho)."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


def armar_alarme_saida() -> str:
    armar()
    if not SOFOS_SERIAL_PORT:
        return (
            "Ok, mas o sensor de movimento não está configurado (falta "
            "SOFOS_SERIAL_PORT no .env) — não vou conseguir te avisar de nada."
        )
    return "Beleza, alarme armado — se o sensor detectar movimento, te aviso no celular."


def desarmar_alarme_saida() -> str:
    if not armado():
        return "O alarme já estava desarmado."
    desarmar()
    return "Alarme desarmado."
