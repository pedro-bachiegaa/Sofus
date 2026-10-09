"""Alarme de saída: arma quando o usuário avisa que está saindo ("Sofos,
estou saindo") e, a cada nova detecção de movimento do sensor PIR
(arduino.py) enquanto estiver armado, manda um Web Push pro celular,
grava um clipe de 15s da webcam do quarto (webcam.py) e guarda o evento
no histórico (db.py) — tudo atrás do mesmo cooldown entre disparos, pra
não virar spam de notificação/gravação se o PIR ficar disparando repetido
(alguém indo e voltando no mesmo cômodo, por exemplo). Desarma quando o
usuário diz "cheguei" (efeito colateral silencioso — ver widget.py/
llm_client.py no bloco de eh_pedido_de_evento_usuario, que já trata
"cheguei" pra tarefas por evento) ou pede explicitamente "desativa o
alarme".

O estado ligado/desligado (armado) é só em memória, sem persistir em
disco de propósito — um reinício do Sofos (widget ou servidor) já é um
sinal forte o bastante de "começar do zero" pra um alarme de segurança;
preferível a arriscar ficar armado sem o usuário saber depois de um
crash/restart não percebido. O HISTÓRICO de eventos (db.py) é a exceção —
esse sim persiste, porque é um registro do que já aconteceu, não um
estado de "modo atual"."""

import re
import threading
import time
from datetime import datetime
from pathlib import Path

import arduino
import webcam
from config import SOFOS_FILES_ROOT, SOFOS_GRAVACOES_ROOT, SOFOS_SERIAL_PORT
from db import (
    alarme_esta_armado,
    atualizar_video_evento_alarme,
    definir_alarme_armado,
    get_eventos_alarme_recentes,
    registrar_evento_alarme,
)
from push import enviar_push

_COOLDOWN_ALERTA_SEGUNDOS = 120
DURACAO_GRAVACAO_SEGUNDOS = 15

_lock = threading.Lock()
_armado = False
_ultimo_alerta: datetime | None = None


# Armado/desarmado mora no banco compartilhado (db.alarme_estado), não mais
# só em memória: o Arduino fica no notebook (quem detecta o movimento),
# mas o alarme é armado pelo widget no PC ou pelo celular. A regra de
# "reiniciou, começa do zero" continua valendo pra quem tem o sensor — ver
# desarmar_ao_iniciar, chamado pelo app.py da máquina com o Arduino.

def armado() -> bool:
    try:
        return alarme_esta_armado()
    except Exception as exc:
        print(f"[ALARME] não consegui ler o estado do alarme: {exc}")
        return False


def armar() -> None:
    definir_alarme_armado(True)


def desarmar() -> None:
    definir_alarme_armado(False)


def desarmar_ao_iniciar() -> None:
    """Na máquina com o Arduino, o alarme começa desarmado a cada início do
    servidor — preferível a ficar armado sem o Pedro saber depois de um
    crash/restart não percebido (mesmo motivo de quando era só memória)."""
    if SOFOS_SERIAL_PORT:
        desarmar()
        print("[ALARME] servidor iniciado — alarme desarmado")


def _gravar_apos_deteccao(evento_id: int, momento: datetime) -> None:
    """Roda em thread própria, disparada por _ao_detectar_movimento — 15s
    de câmera bloqueiam de verdade, e isso NUNCA pode rodar na thread que
    lê a serial do Arduino (travaria a leitura de novas linhas o tempo
    inteiro da gravação) nem no event loop do servidor."""
    nome_arquivo = f"movimento_{momento.strftime('%Y%m%d_%H%M%S')}.mp4"
    if webcam.SOFOS_WEBCAM_REMOTO_URL:
        # A webcam do quarto está no PC: ele grava e salva na pasta dele
        # (Documentos\Sofos-Alarme, que vai pro OneDrive) — ver
        # gravar_clipe_local e a rota /api/alarme/clipe do app.py.
        caminho_salvo = None
        for tentativa in range(_TENTATIVAS_CLIPE_REMOTO):
            if tentativa:
                # PC fora do ar por um instante (o agente da câmera já caiu
                # sem aviso; o vigia da tarefa sobe de novo em até 1 min) —
                # um clipe que começa atrasado é melhor que nenhum.
                time.sleep(_ESPERA_ENTRE_TENTATIVAS_CLIPE)
            caminho_salvo = webcam.pedir_clipe_remoto(nome_arquivo, DURACAO_GRAVACAO_SEGUNDOS)
            if caminho_salvo:
                break
    else:
        caminho_salvo = gravar_clipe_local(nome_arquivo)
    if caminho_salvo:
        atualizar_video_evento_alarme(evento_id, caminho_salvo)
        print(f"[ALARME] gravação de {DURACAO_GRAVACAO_SEGUNDOS}s salva: {caminho_salvo}")
    else:
        print("[ALARME] não consegui gravar o clipe (câmera indisponível, em uso ou PC desligado)")


_TENTATIVAS_CLIPE_REMOTO = 4
_ESPERA_ENTRE_TENTATIVAS_CLIPE = 25  # 3 esperas = 75 s, cobre o vigia de 1 min


_NOME_CLIPE = re.compile(r"^movimento_\d{8}_\d{6}\.mp4$")


def gravar_clipe_local(nome_arquivo: str) -> str | None:
    """Grava o clipe com a webcam DESTA máquina. Devolve o caminho salvo
    RELATIVO a SOFOS_FILES_ROOT (o que buscar_arquivo/enviar_arquivo_email/
    aba Arquivos do celular esperam — normal dar certo, SOFOS_GRAVACOES_ROOT
    mora dentro dele por padrão; só cai no absoluto se alguém configurar
    fora), ou None se não gravou. O nome vem de fora (rota do app.py),
    então só aceita o formato que _gravar_apos_deteccao gera."""
    if not _NOME_CLIPE.match(nome_arquivo):
        return None
    destino = SOFOS_GRAVACOES_ROOT / nome_arquivo
    if not webcam.gravar_clipe(DURACAO_GRAVACAO_SEGUNDOS, destino):
        return None
    try:
        return str(destino.relative_to(SOFOS_FILES_ROOT))
    except ValueError:
        return str(destino)


# Depois disso sem video_path, o clipe não vem mais (PC desligado, câmera
# em uso...) — a gravação leva DURACAO_GRAVACAO_SEGUNDOS + abrir a câmera.
_JANELA_GRAVACAO_SEGUNDOS = (
    DURACAO_GRAVACAO_SEGUNDOS + 45 + (_TENTATIVAS_CLIPE_REMOTO - 1) * (_ESPERA_ENTRE_TENTATIVAS_CLIPE + 15)
)


def situacao_evento(evento: dict, agora: datetime | None = None) -> str:
    """"pronto", "gravando" ou "indisponivel" — o que a tela do vídeo no
    celular mostra (vídeo ou a capivara esperando/sem vídeo)."""
    if evento.get("video_path"):
        return "pronto"
    passados = ((agora or datetime.now()) - datetime.fromisoformat(evento["detectado_em"])).total_seconds()
    return "gravando" if passados < _JANELA_GRAVACAO_SEGUNDOS else "indisponivel"


def caminho_clipe_local(nome_arquivo: str) -> Path | None:
    """O arquivo do clipe nesta máquina, se ele estiver aqui. Nome vem de
    fora (rota do app.py) — mesmo filtro do gravar_clipe_local."""
    if not _NOME_CLIPE.match(nome_arquivo):
        return None
    caminho = SOFOS_GRAVACOES_ROOT / nome_arquivo
    return caminho if caminho.is_file() else None


def _ao_detectar_movimento() -> None:
    """Registrado em arduino.py — chamado só na borda nenhum-movimento ->
    movimento, nunca a cada linha repetida do sketch."""
    global _ultimo_alerta
    if not armado():
        return  # movimento normal, sem alarme armado — não avisa/grava nada (evita spam)

    agora = datetime.now()
    with _lock:
        if _ultimo_alerta is not None and (agora - _ultimo_alerta).total_seconds() < _COOLDOWN_ALERTA_SEGUNDOS:
            print("[ALARME] movimento com alarme armado, mas dentro do cooldown — sem novo push/gravação")
            return
        _ultimo_alerta = agora

    evento_id = registrar_evento_alarme(agora.isoformat())
    threading.Thread(target=_gravar_apos_deteccao, args=(evento_id, agora), daemon=True).start()

    try:
        enviar_push(
            "Movimento detectado",
            "O sensor detectou movimento depois que você avisou que estava saindo. Toca aqui pra ver o vídeo.",
            url=f"/mobile?alarme={evento_id}",  # main.js abre a tela do vídeo desse evento
        )
        print("[ALARME] alarme armado + movimento detectado — push de alerta enviado, evento salvo no histórico")
    except Exception as exc:
        print(f"[ALARME] falha ao mandar o push de movimento: {exc}")


arduino.registrar_callback_movimento(_ao_detectar_movimento)


def _formatar_evento(evento: dict) -> str:
    quando = datetime.fromisoformat(evento["detectado_em"]).strftime("%d/%m %H:%M:%S")
    if evento["video_path"]:
        return f"{quando} — gravação salva ({evento['video_path']})"
    return f"{quando} — sem gravação (câmera indisponível na hora, ou ainda gravando)"


def _resposta_historico_alarme() -> str:
    eventos = get_eventos_alarme_recentes()
    if not eventos:
        return "O alarme ainda não detectou nenhum movimento armado."
    linhas = [_formatar_evento(e) for e in eventos]
    return "Últimos movimentos detectados com o alarme armado (mais recente primeiro):\n" + "\n".join(linhas)


_PALAVRA_HISTORICO_ALARME = re.compile(
    r"\bhist[oó]rico\s+d[oe]\s+alarme\b|\bo\s+que\s+o\s+alarme\s+(pegou|gravou|detectou|viu)\b|"
    r"\b(quando|que\s+horas?)\b.{0,25}\balarme\s+(disparou|detectou)\b",
    re.IGNORECASE,
)


def eh_pergunta_sobre_historico_alarme(texto: str) -> bool:
    return bool(_PALAVRA_HISTORICO_ALARME.search(texto))


def resolver_historico_alarme(texto: str) -> str | None:
    """Se o texto pergunta sobre o histórico de disparos do alarme,
    responde direto do banco. Retorna None se não for sobre isso."""
    if not eh_pergunta_sobre_historico_alarme(texto):
        return None
    return _resposta_historico_alarme()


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
    return _resposta_alarme_armado()


def _resposta_alarme_armado() -> str:
    """Confirmação de "alarme armado" olhando o sensor DE VERDADE — pelo
    banco compartilhado quando o Arduino está noutra máquina (visto ao
    vivo: o widget do PC dizia "sensor não configurado" porque olhava só
    a porta serial dele, com o Arduino funcionando no notebook)."""
    estado = arduino.estado_atual()
    if estado is None:
        return (
            "Ok, mas o sensor de movimento não está configurado em nenhuma máquina — "
            "não vou conseguir te avisar de nada."
        )
    if not estado["conectado"]:
        return "Alarme armado, mas o Arduino do sensor não está conectado agora — confere o notebook."
    if estado["sistema_ativo"] is False:
        return "Alarme armado, mas o sensor está desligado no botão do Arduino — liga ele pra eu conseguir te avisar."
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
    return _resposta_alarme_armado()


def desarmar_alarme_saida() -> str:
    if not armado():
        return "O alarme já estava desarmado."
    desarmar()
    return "Alarme desarmado."


HISTORICO_ALARME_TOOL = {
    "type": "function",
    "function": {
        "name": "consultar_historico_alarme",
        "description": (
            "Lista os últimos movimentos que o alarme de saída detectou "
            "(com o alarme armado), com data/hora e se ficou uma gravação "
            "de vídeo salva. Não recebe argumento nenhum. Use quando o "
            "usuário perguntar o que o alarme pegou/gravou/detectou."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


def consultar_historico_alarme() -> str:
    return _resposta_historico_alarme()
