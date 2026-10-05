"""Captura de áudio da escuta contínua, separada da transcrição.

Antes, um loop só fazia tudo em sequência: gravava até o silêncio (até
30 s com conversa no fundo), PARAVA de ler o microfone, transcrevia com o
Whisper (10-20 s pra 30 s de áudio na CPU) e só então voltava a ouvir — o
que o Pedro falasse nesse meio tempo se perdia, e com conversa no fundo
dava quase um minuto de surdez sem sinal nenhum na tela.

Agora o Captador só lê o microfone, numa thread própria, sem nunca parar:
corta os trechos de fala por volume e os põe numa fila. Quem transcreve
(widget.py, _loop_escuta_continua) consome a fila no ritmo dele — se
atrasar, a fala nova espera na fila em vez de sumir.

Também acabou o stop()/start() do microfone enquanto o Sofos fala:
enquanto `pausado()` for verdade, o áudio continua sendo lido e só é
descartado. Parar e religar o stream do PortAudio bem na hora em que o
playsound abre o som pra tocar (as duas coisas no mesmo driver MME) é a
causa provável das quedas registradas dentro de wdmaud.drv e
libportaudio64bit.dll.
"""

import queue
import threading
import time
from collections import deque
from dataclasses import dataclass

import numpy as np

import voz

DURACAO_BLOCO = 0.25     # s por leitura do microfone
PRE_FALA = 0.5           # s guardados antes do início da fala (não cortar o "So-" de "Sofos")
FILA_MAXIMA = 50         # trava de segurança — quem consome já descarta atraso antes disso


# Quanto esperar a continuação de um pedido que parece ter parado no meio
# (ver parece_incompleta) antes de mandar o que já tem.
ESPERA_CONTINUACAO = 3.0

# Palavras que ninguém usa pra terminar um pedido: se a fala acaba numa
# delas, a pessoa só parou pra pensar.
_TERMINA_PENDURADO = {
    "e", "mas", "que", "pra", "para", "porque", "então", "tipo", "com", "de", "do", "da",
    "no", "na", "em", "o", "a", "os", "as", "um", "uma", "ou", "se", "quando", "como", "sobre",
}


def parece_incompleta(texto: str) -> bool:
    """A fala parou no meio? Visto ao vivo: "...estou querendo formatar..."
    (o Whisper marca a pausa com reticências) foi respondido só pela
    metade, sem esperar o resto da pergunta."""
    t = texto.strip()
    if not t:
        return False
    if t.endswith(("...", "…", ",", ";", ":")):
        return True
    ultima = t.rstrip(".!?").split()[-1].lower() if t.rstrip(".!?").split() else ""
    return ultima in _TERMINA_PENDURADO and not t.endswith(("?", "!"))


@dataclass
class Trecho:
    audio: np.ndarray    # float32, -1..1, 16 kHz — o formato que o Whisper usa direto
    inicio: float        # time.monotonic() do começo da fala
    fim: float

    @property
    def duracao(self) -> float:
        return len(self.audio) / voz.TAXA_AMOSTRAGEM


def _recarregar_dispositivos() -> None:
    """O PortAudio guarda a lista de aparelhos de quando iniciou: se o
    microfone sumir e voltar (o da webcam caiu junto com a câmera em
    04/10), reabrir sem isso dá "There is no driver installed" pra sempre.
    Seguro aqui porque o microfone está fechado e a fala do Sofos sai pelo
    pygame, não pelo PortAudio."""
    try:
        voz.sd._terminate()
        voz.sd._initialize()
    except Exception:
        pass


class Captador:
    def __init__(self, pausado, parar: threading.Event, ao_erro=print):
        """`pausado()`: quando verdade, o áudio é lido e descartado (Sofos
        falando, mudo...). `parar`: encerra a thread (fechando o microfone
        de forma limpa)."""
        self.fila: "queue.Queue[Trecho]" = queue.Queue(maxsize=FILA_MAXIMA)
        self.nivel = 0.0  # volume atual, 0..1 — pro indicador na tela
        self._pausado = pausado
        self._parar = parar
        self._ao_erro = ao_erro
        self._thread = threading.Thread(target=self._rodar, daemon=True, name="escuta-captador")

    def iniciar(self) -> None:
        self._thread.start()

    def esperar_fim(self, timeout: float) -> None:
        self._thread.join(timeout)

    def _rodar(self) -> None:
        falhas = 0
        while not self._parar.is_set():
            try:
                if falhas >= 2:
                    _recarregar_dispositivos()
                with voz.stream_continuo() as stream:
                    if falhas:
                        self._ao_erro("[voz] microfone da escuta contínua voltou.")
                    falhas = 0
                    self._ler(stream)
            except Exception as exc:
                if falhas == 0:
                    self._ao_erro(f"[voz] microfone da escuta contínua caiu, tentando reabrir: {exc}")
                falhas += 1
                self.nivel = 0.0
                time.sleep(2)

    def _ler(self, stream) -> None:
        taxa = voz.TAXA_AMOSTRAGEM
        tamanho_bloco = int(taxa * DURACAO_BLOCO)
        blocos_silencio_max = max(1, round(voz.DURACAO_SILENCIO / DURACAO_BLOCO))
        blocos_max = max(1, round(voz.DURACAO_MAXIMA / DURACAO_BLOCO))
        antes = deque(maxlen=max(1, round(PRE_FALA / DURACAO_BLOCO)))

        falando = []        # blocos do trecho em andamento
        silencio = 0
        inicio = 0.0
        while not self._parar.is_set():
            bloco, _ = stream.read(tamanho_bloco)
            rms = float(np.sqrt(np.mean(np.square(bloco.astype(np.float32)))))
            # Escala pro indicador: o limiar de fala fica em ~1/3 da barra.
            self.nivel = min(1.0, rms / (voz.LIMIAR_SILENCIO * 3))

            if self._pausado():
                falando, silencio = [], 0
                antes.clear()
                continue

            if not falando:
                if rms >= voz.LIMIAR_SILENCIO:
                    falando = list(antes) + [bloco]
                    inicio = time.monotonic() - DURACAO_BLOCO * len(falando)
                    silencio = 0
                else:
                    antes.append(bloco)
                continue

            falando.append(bloco)
            silencio = 0 if rms >= voz.LIMIAR_SILENCIO else silencio + 1
            # Fim da fala, ou ruído que nunca cala (trava de 30 s — o
            # resto continua num trecho novo, nada é jogado fora).
            if silencio >= blocos_silencio_max or len(falando) >= blocos_max:
                self._entregar(falando, inicio)
                falando, silencio = [], 0
                antes.clear()

    def _entregar(self, blocos, inicio: float) -> None:
        audio = np.concatenate(blocos, axis=0).flatten().astype(np.float32) / 32768.0
        try:
            self.fila.put_nowait(Trecho(audio, inicio, time.monotonic()))
        except queue.Full:
            pass  # quem consome travou de vez — não vale segurar o microfone por isso
