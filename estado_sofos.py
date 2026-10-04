"""State Manager do Sofos — o estado interno do agente, sem nada de
interface.

    Estado interno (widget.py: _atualizar_status, fala, ...)
            ↓  definir() / definir_por_status()
    GerenciadorEstado
            ↓  observar(callback)
    Interface: widget principal (núcleo) e mascote flutuante (mascote.py)

Quem produz estado só chama definir(); quem desenha só observa. As
transições por tempo também moram aqui, não na interface: sucesso e erro
voltam sozinhos pra idle, pensar/trabalhar demais vira "processamento
longo", e idle parado por muito tempo vira "dormindo".
"""

import threading
import time
from enum import Enum


class Estado(str, Enum):
    IDLE = "idle"
    THINKING = "thinking"
    WORKING = "working"
    WAITING = "waiting"      # esperando o usuário (ex: confirmação)
    SUCCESS = "success"
    ERROR = "error"
    SLEEPING = "sleeping"
    LONG = "long"            # processamento longo
    LISTENING = "listening"  # ouviu a palavra de ativação, gravando o pedido
    SPEAKING = "speaking"    # falando a resposta em voz alta
    STUDYING = "studying"    # estudando um assunto (Wikipédia -> base de conhecimento)
    MORNING = "morning"      # falando o resumo do dia (primeira abertura do dia)
    MOBILE = "mobile"        # chegou conversa pelo celular
    ALERT = "alert"          # venceu um lembrete
    CONFUSED = "confused"    # não entendeu o pedido
    BLOCKED = "blocked"      # Permission Manager bloqueou uma ação
    EXCITED = "excited"      # começou a tocar música


_OCUPADO = (Estado.THINKING, Estado.WORKING, Estado.LONG, Estado.STUDYING)
# Reações que duram uns segundos e voltam sozinhas pra idle — um "Pronto."
# chegando logo depois (o fluxo normal de quase todo pedido) não as apaga.
_MOMENTANEOS = (Estado.ALERT, Estado.MOBILE, Estado.CONFUSED, Estado.BLOCKED, Estado.EXCITED)
# Estados em que dá pra mostrar uma reação que veio "de fora" (lembrete,
# celular) sem atropelar algo que o Sofos está fazendo.
_LIVRE = (Estado.IDLE, Estado.SLEEPING, Estado.SUCCESS) + _MOMENTANEOS


def estado_do_status(texto: str, atual: Estado) -> Estado:
    """Traduz o texto de status que o widget já usa ("Pensando...",
    "Erro ao ...", "Pronto.") pro estado — as 144 chamadas de
    _atualizar_status continuam iguais, só ganham um significado."""
    if texto == "Pronto.":
        if atual is Estado.ERROR or atual in _MOMENTANEOS:
            return atual  # "Pronto." logo depois não apaga o erro/a reação
        return Estado.SUCCESS if atual in _OCUPADO else Estado.IDLE
    if texto.startswith("🎤"):
        return Estado.LISTENING
    if texto.startswith("Erro"):
        return Estado.ERROR
    if texto.startswith("Aguardando"):
        return Estado.WAITING
    if texto.startswith("Pensando"):
        return Estado.THINKING
    return Estado.WORKING


class GerenciadorEstado:
    def __init__(
        self,
        sucesso_segundos: float = 3.0,
        erro_segundos: float = 6.0,
        longo_apos_segundos: float = 20.0,
        dormir_apos_segundos: float = 10 * 60,
    ):
        self._lock = threading.Lock()
        self._estado = Estado.IDLE
        self._detalhe = ""
        self._desde = time.monotonic()
        self._observadores = []
        self._duracoes = {
            Estado.SUCCESS: (sucesso_segundos, Estado.IDLE),
            Estado.ERROR: (erro_segundos, Estado.IDLE),
            Estado.THINKING: (longo_apos_segundos, Estado.LONG),
            Estado.WORKING: (longo_apos_segundos, Estado.LONG),
            Estado.IDLE: (dormir_apos_segundos, Estado.SLEEPING),
            Estado.ALERT: (8.0, Estado.IDLE),
            Estado.MOBILE: (4.0, Estado.IDLE),
            Estado.CONFUSED: (5.0, Estado.IDLE),
            Estado.BLOCKED: (6.0, Estado.IDLE),
            Estado.EXCITED: (5.0, Estado.IDLE),
            # Termina quando a fala do resumo acaba (widget.py); isto é só
            # a trava pra não ficar no café pra sempre (ex: sem voz).
            Estado.MORNING: (60.0, Estado.IDLE),  # o resumo falado pode ser longo
        }
        threading.Thread(target=self._relogio, daemon=True, name="estado-relogio").start()

    @property
    def atual(self) -> Estado:
        return self._estado

    def observar(self, callback) -> None:
        """callback(estado, detalhe) — chamado já com o estado atual e
        depois a cada mudança, de qualquer thread (o observador que se
        vire pra voltar pra thread da UI dele)."""
        with self._lock:
            self._observadores.append(callback)
            estado, detalhe = self._estado, self._detalhe
        self._avisar([callback], estado, detalhe)

    def definir(self, estado: Estado, detalhe: str = "") -> None:
        with self._lock:
            # Processamento longo continua longo enquanto o trabalho segue
            # (cada passo novo de "Executando..." não volta pra "working").
            if estado in (Estado.THINKING, Estado.WORKING) and self._estado is Estado.LONG:
                estado = Estado.LONG
            observadores = self._aplicar(estado, detalhe)
        if observadores:
            self._avisar(observadores, estado, detalhe)

    def _aplicar(self, estado: Estado, detalhe: str):
        """Troca o estado (com o lock já pego). Devolve quem avisar, ou
        None se nada mudou."""
        if estado is self._estado and detalhe == self._detalhe:
            return None
        if estado is not self._estado:
            self._desde = time.monotonic()
        self._estado, self._detalhe = estado, detalhe
        return list(self._observadores)

    def definir_por_status(self, texto: str) -> None:
        self.definir(estado_do_status(texto, self._estado), texto)

    def definir_se_livre(self, estado: Estado, detalhe: str = "") -> None:
        """Pra reações que vêm "de fora" do pedido atual (lembrete
        vencendo, conversa chegando pelo celular): só aparecem se o Sofos
        não estiver no meio de alguma coisa — pensando, trabalhando,
        ouvindo ou falando continuam na tela."""
        with self._lock:
            livre = self._estado in _LIVRE
        if livre:
            self.definir(estado, detalhe)

    def acordar(self) -> None:
        """Qualquer atividade do usuário tira do sono."""
        if self._estado is Estado.SLEEPING:
            self.definir(Estado.IDLE)

    def _relogio(self) -> None:
        while True:
            time.sleep(0.5)
            with self._lock:
                regra = self._duracoes.get(self._estado)
                if not regra or time.monotonic() - self._desde < regra[0]:
                    continue
                novo = regra[1]
                # Mantém o detalhe ao virar "longo" (ex: "Falando com o
                # Spotify..." continua aparecendo no núcleo).
                detalhe = self._detalhe if novo is Estado.LONG else ""
                observadores = self._aplicar(novo, detalhe)
            if observadores:
                self._avisar(observadores, novo, detalhe)

    @staticmethod
    def _avisar(observadores, estado, detalhe) -> None:
        for callback in observadores:
            try:
                callback(estado, detalhe)
            except Exception as exc:
                print(f"[estado] observador falhou: {exc}")
