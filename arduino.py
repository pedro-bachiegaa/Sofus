"""Sensor de movimento (PIR) ligado por Arduino via serial. Sketch em
arduino/sensor_presenca/ (gravado com ferramentas/gravar_arduino.ps1), que
manda linhas de texto livre pela porta serial:

  "Sistema ATIVADO" / "Sistema DESATIVADO"          — botão físico ou comando
  "Sistema Desativado (Desligado manualmente)."     — repetida a cada ~500ms enquanto desligado
  "Movimento detectado" / "Nenhum movimento"         — leitura do PIR, só quando ligado

e aceita comandos, uma linha cada: LIGA, DESLIGA, ESTADO. Lembra
ligado/desligado na EEPROM. Com o alarme armado e o sensor desligado, este
módulo manda LIGA sozinho (_ligar_se_alarme_armado).

100% em código, sem passar pelo Ollama (mesmo motivo de historico.py):
estado de sensor em tempo real não pode virar algo que o modelo "lembra"
de uma janela de contexto — se o Arduino for desconectado no meio de uma
conversa, o modelo continuaria narrando o último estado que viu. Uma
thread de fundo lê a serial continuamente e guarda só o estado mais
recente em memória (sem histórico persistido — não pedido, e o sketch
não manda timestamp nenhum que desse pra confiar); toda pergunta consulta
esse estado ao vivo."""

import re
import threading
import time
from datetime import datetime, timezone
from typing import Callable

from config import SOFOS_SERIAL_BAUD_RATE, SOFOS_SERIAL_PORT

_RECONECTAR_SEGUNDOS = 5
_CONFERIR_ALARME_SEGUNDOS = 10

# O Arduino fica ligado numa máquina só (o notebook, desde 2026-10-04) —
# SOFOS_SERIAL_PORT existe só nela. Quem abre a porta grava o estado no
# banco compartilhado (db.salvar_estado_sensor) quando muda e manda um
# "sinal de vida" a cada SINAL_DE_VIDA_SEGUNDOS; as outras máquinas (o
# widget no PC) leem de lá. Sinal de vida velho = Arduino/servidor caiu:
# melhor dizer "desconectado" do que repetir uma leitura antiga.
SINAL_DE_VIDA_SEGUNDOS = 30
SINAL_DE_VIDA_VENCIDO = 90

_lock = threading.Lock()
_estado: dict = {
    "conectado": False,
    "sistema_ativo": None,  # None = ainda não recebeu nenhuma linha do Arduino
    "movimento": None,
    "ultima_deteccao_movimento": None,  # datetime da última "Movimento detectado"
}

# Callbacks chamados só na BORDA nenhum-movimento -> movimento (não em toda
# linha "Movimento detectado" repetida, que o sketch manda a cada ~500ms
# enquanto o movimento continua) — usado por alarme.py pra disparar um
# alerta sem arduino.py precisar saber nada sobre alarme/push. Lista em vez
# de um único slot pra deixar aberto a mais de um assinante no futuro.
_callbacks_movimento: list[Callable[[], None]] = []


def registrar_callback_movimento(callback: Callable[[], None]) -> None:
    _callbacks_movimento.append(callback)


_ultimo_salvo: tuple | None = None
_salvo_em = 0.0


def _salvar_no_banco(forcar: bool = False) -> None:
    """Grava o estado no banco compartilhado se mudou (ou se `forcar`,
    pro sinal de vida). Só quem abre a porta serial chama isso."""
    global _ultimo_salvo, _salvo_em
    with _lock:
        ultima = _estado["ultima_deteccao_movimento"]
        atual = (
            _estado["conectado"], _estado["sistema_ativo"], _estado["movimento"],
            ultima.isoformat() if ultima else None,
        )
    if atual == _ultimo_salvo and not forcar:
        return
    try:
        from db import salvar_estado_sensor
        salvar_estado_sensor(*atual)
        _ultimo_salvo, _salvo_em = atual, time.monotonic()
    except Exception as exc:
        print(f"[ARDUINO] não consegui gravar o estado no banco: {exc}")


def _atualizar(**campos) -> None:
    with _lock:
        _estado.update(campos)
    _salvar_no_banco()


def _processar_linha(linha: str) -> None:
    linha = linha.strip()
    if linha.startswith("Sistema ATIVADO"):
        _atualizar(sistema_ativo=True)
    elif linha.startswith("Sistema DESATIVADO") or linha.startswith("Sistema Desativado"):
        _atualizar(sistema_ativo=False, movimento=False)
    elif linha.startswith("Movimento detectado"):
        with _lock:
            eh_borda_de_subida = _estado["movimento"] is not True
            _estado["sistema_ativo"] = True
            _estado["movimento"] = True
            _estado["ultima_deteccao_movimento"] = datetime.now()
        _salvar_no_banco()
        if eh_borda_de_subida:
            print("[ARDUINO] movimento (borda nenhum->movimento) detectado")
            for callback in _callbacks_movimento:
                try:
                    callback()
                except Exception as exc:
                    print(f"[ARDUINO] callback de movimento falhou: {exc}")
    elif linha.startswith("Nenhum movimento"):
        _atualizar(sistema_ativo=True, movimento=False)
    # Qualquer outra linha (ruído de boot, print de debug futuro no sketch
    # etc.) é ignorada de propósito — só reage ao vocabulário exato do
    # sketch atual, nunca tenta adivinhar o significado de uma linha nova.


def _ligar_se_alarme_armado(porta) -> None:
    """Alarme armado (de qualquer máquina, ver db.alarme_esta_armado) com o
    sensor desligado = o alarme não ia ver nada: liga pelo comando. O
    sketch antigo ignora o comando — aí nada muda e o aviso de "sensor
    desligado no botão" continua valendo."""
    with _lock:
        desligado = _estado["sistema_ativo"] is False
    if not desligado:
        return
    try:
        from db import alarme_esta_armado
        if not alarme_esta_armado():
            return
        porta.write(b"LIGA\n")
        print("[ARDUINO] alarme armado com o sensor desligado — mandei LIGA")
    except Exception as exc:
        print(f"[ARDUINO] não consegui ligar o sensor: {exc}")


def _abrir_porta(serial):
    """Abre a serial SEM ligar o DTR. O Arduino Uno reinicia quando o DTR
    sobe, e o sketch volta com o sistema DESATIVADO (só o botão físico
    liga — ele não lê comando nenhum da serial): cada reinício do servidor
    desligava o sensor sem ninguém ver (visto em 05/10, com o alarme
    armado e o Pedro fora de casa). Sem o reset não chega o "Sistema ..."
    do boot, mas o sketch repete o estado a cada ~500 ms."""
    porta = serial.Serial()
    porta.port = SOFOS_SERIAL_PORT
    porta.baudrate = SOFOS_SERIAL_BAUD_RATE
    porta.timeout = 2
    porta.dtr = False
    porta.rts = False
    porta.open()
    return porta


def _loop_leitura() -> None:
    import serial  # pyserial — só importado se SOFOS_SERIAL_PORT estiver configurado

    # Só avisa de novo se o ERRO mudar (ou reconectar) — sem isso, dois
    # processos na mesma máquina com SOFOS_SERIAL_PORT configurado (ex:
    # widget.py + o servidor remoto aberto por cima, ver app.py) fazem o
    # segundo processo, que nunca consegue a porta (exclusiva de quem
    # abriu primeiro), imprimir a MESMA falha pra sempre a cada
    # _RECONECTAR_SEGUNDOS — visto ao vivo poluindo o console inteiro.
    ultimo_erro_avisado: str | None = None
    while True:
        try:
            with _abrir_porta(serial) as porta:
                _atualizar(conectado=True)
                print(f"[ARDUINO] conectado em {SOFOS_SERIAL_PORT} ({SOFOS_SERIAL_BAUD_RATE} baud)")
                ultimo_erro_avisado = None
                conferido_em = 0.0
                while True:
                    if time.monotonic() - _salvo_em >= SINAL_DE_VIDA_SEGUNDOS:
                        _salvar_no_banco(forcar=True)  # sinal de vida pras outras máquinas
                    if time.monotonic() - conferido_em >= _CONFERIR_ALARME_SEGUNDOS:
                        conferido_em = time.monotonic()
                        _ligar_se_alarme_armado(porta)
                    bruto = porta.readline()
                    if not bruto:
                        continue  # só timeout do readline, porta segue viva
                    _processar_linha(bruto.decode("utf-8", errors="ignore"))
        except Exception as exc:
            _atualizar(conectado=False)
            erro_atual = str(exc)
            if erro_atual != ultimo_erro_avisado:
                print(
                    f"[ARDUINO] porta {SOFOS_SERIAL_PORT} indisponível ({exc}) — "
                    f"tentando reconectar a cada {_RECONECTAR_SEGUNDOS}s em segundo plano "
                    "(só aviso de novo se o erro mudar ou reconectar)"
                )
                ultimo_erro_avisado = erro_atual
            time.sleep(_RECONECTAR_SEGUNDOS)


def iniciar() -> None:
    """Sobe a thread de leitura da serial, se SOFOS_SERIAL_PORT estiver
    configurado no .env. Sem porta definida, não tenta abrir nada — o
    sensor fica indisponível e resolver_pergunta_sensor avisa isso."""
    if not SOFOS_SERIAL_PORT:
        return
    threading.Thread(target=_loop_leitura, daemon=True).start()


def estado_atual() -> dict | None:
    """Estado do sensor: da memória se o Arduino está ligado NESTA máquina,
    senão do banco compartilhado. None = nenhuma máquina nunca leu o
    Arduino (não configurado)."""
    if SOFOS_SERIAL_PORT:
        with _lock:
            return dict(_estado)

    try:
        from db import ler_estado_sensor
        linha = ler_estado_sensor()
    except Exception:
        linha = None
    if linha is None:
        return None
    atualizado = datetime.fromisoformat(linha["atualizado_em"])
    vivo = (datetime.now(timezone.utc) - atualizado).total_seconds() <= SINAL_DE_VIDA_VENCIDO

    def _bool(v):
        return None if v is None else bool(v)

    return {
        "conectado": bool(linha["conectado"]) and vivo,
        "sistema_ativo": _bool(linha["sistema_ativo"]),
        "movimento": _bool(linha["movimento"]),
        "ultima_deteccao_movimento": (
            datetime.fromisoformat(linha["ultima_deteccao"]) if linha["ultima_deteccao"] else None
        ),
    }


def _formatar_ha_quanto_tempo(momento: datetime) -> str:
    segundos = (datetime.now() - momento).total_seconds()
    if segundos < 60:
        return "agora mesmo"
    minutos = int(segundos // 60)
    if minutos < 60:
        return f"há {minutos} minuto{'s' if minutos != 1 else ''}"
    horas = int(minutos // 60)
    return f"há {horas} hora{'s' if horas != 1 else ''}"


def _resposta_estado_sensor() -> str:
    estado = estado_atual()
    if estado is None:
        return (
            "O sensor de movimento não está configurado — o Arduino precisa de "
            "SOFOS_SERIAL_PORT na máquina em que estiver ligado."
        )
    if not estado["conectado"]:
        return "O Arduino do sensor de movimento não está conectado agora."
    if estado["sistema_ativo"] is None:
        return "Conectei no Arduino, mas ainda não recebi nenhuma leitura do sensor."
    if estado["sistema_ativo"] is False:
        return "O sensor de movimento está desligado no momento (desligado no botão físico)."

    if estado["movimento"]:
        return "Sim, tem movimento detectado agora."
    if estado["ultima_deteccao_movimento"] is None:
        return "Não, nenhum movimento detectado ainda desde que o sensor foi ligado."
    ha_quanto = _formatar_ha_quanto_tempo(estado["ultima_deteccao_movimento"])
    return f"Não, nenhum movimento agora — a última detecção foi {ha_quanto}."


# Vocabulário específico de propósito ("movimento"/"PIR"/"sensor... casa")
# — termos genéricos demais (ex: só "presença", só "alguém") ficam de fora
# pra não competir com perguntas sem nada a ver com o Arduino. As duas
# últimas linhas cobrem perguntas sobre o SISTEMA (ligado/desligado no
# botão físico) sem mencionar "movimento" nenhuma vez — visto ao vivo
# "o sensor tá ligado?"/"o sensor já ligou?" caindo direto no Ollama (que
# INVENTOU duas respostas contraditórias) por não bater em nenhuma
# variação anterior daqui.
_VERBOS_LIGAR_DESLIGAR = r"lig(ad[oa]|ou)|deslig(ad[oa]|ou)|ativ(ad[oa]|ou)|desativ(ad[oa]|ou)|funcionando"
_PALAVRA_MOVIMENTO = re.compile(
    r"\bmovimento\b|\bsensor\s+(de\s+)?(movimento|presen[çc]a|pir)\b|\bpir\b|"
    r"\bdetectou\s+(algo|algu[ée]m|movimento)\b|"
    rf"\bsensor\b.{{0,25}}\b({_VERBOS_LIGAR_DESLIGAR})\b|"
    rf"\b({_VERBOS_LIGAR_DESLIGAR})\b.{{0,25}}\bsensor\b",
    re.IGNORECASE,
)


def eh_pergunta_sobre_movimento(texto: str) -> bool:
    return bool(_PALAVRA_MOVIMENTO.search(texto))


def resolver_pergunta_sensor(texto: str) -> str | None:
    """Se o texto pergunta sobre o sensor de movimento, responde direto do
    estado em memória. Retorna None se não for sobre isso."""
    if not eh_pergunta_sobre_movimento(texto):
        return None
    resposta = _resposta_estado_sensor()
    # "tá ligado?" pede um sim/não sobre o SISTEMA antes do movimento —
    # visto ao vivo respondendo só "nenhum movimento agora".
    perguntou_se_liga = re.search(rf"\b({_VERBOS_LIGAR_DESLIGAR})\b", texto, re.IGNORECASE)
    estado = estado_atual()
    if perguntou_se_liga and estado and estado["conectado"] and estado["sistema_ativo"]:
        resposta = "Sim, o sensor está ligado. " + resposta[0].upper() + resposta[1:] if resposta else resposta
    return resposta


# ── Tool (tool-calling explícito do LLM, ver tools_registry.py) ───────────
# Mesmo estado do resolver acima — só existe pra cobrir uma frase que fuja
# do vocabulário fixo do regex mas que o modelo ainda reconheça como
# pergunta sobre o sensor (ex: "tem alguém rondando o quarto?").
CONSULTAR_SENSOR_MOVIMENTO_TOOL = {
    "type": "function",
    "function": {
        "name": "consultar_sensor_movimento",
        "description": (
            "Consulta o estado atual do sensor de movimento (PIR) conectado "
            "por Arduino: se está ligado/desligado e se detectou movimento "
            "recentemente. Não recebe nenhum argumento. Use quando o "
            "usuário perguntar sobre movimento, presença ou o sensor em si."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


def consultar_sensor_movimento() -> str:
    return _resposta_estado_sensor()
