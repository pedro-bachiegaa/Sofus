# ============================================================
#  VOZ.PY — Entrada e saída de voz do Sofos
#
#  O que esse arquivo faz:
#  - ENTRADA: grava o microfone (parando sozinho quando detecta
#             silêncio) e converte pra texto (STT) usando
#             faster-whisper (100% local, sem API)
#  - SAÍDA:   fala o texto usando edge-tts (gratuito), Piper
#             (neural, 100% local e gratuito) ou ElevenLabs
#             (premium, configurado no .env)
#
#  Dependências:
#    pip install faster-whisper sounddevice scipy pygame edge-tts piper-tts
#
#  Como funciona o STT (Speech-to-Text):
#    1. sounddevice grava o áudio do microfone em chunks, medindo o
#       volume (RMS) de cada um — para sozinho após alguns segundos
#       de silêncio consecutivo (ou ao atingir a duração máxima)
#    2. scipy salva em arquivo .wav temporário
#    3. faster-whisper transcreve o áudio para texto
#    4. o arquivo temporário é deletado
#
#  Como funciona o TTS (Text-to-Speech):
#    1. edge-tts/Piper gera um arquivo de áudio com a voz
#    2. pygame toca o áudio
#    3. o arquivo temporário é deletado
# ============================================================

import os
import asyncio
import contextlib
import queue
import re
import tempfile
import threading
from pathlib import Path

import numpy as np
import sounddevice as sd
import scipy.io.wavfile as wavfile
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent


def _log(texto: str = "") -> None:
    """print() seguro contra console não-UTF-8 (cp1252/cp437) — testado
    na prática: um emoji (→/✓/✗) nesses prints derrubava a THREAD de fala
    inteira com UnicodeEncodeError não tratado (widget.py._print_console
    já tinha essa proteção, esses prints internos do voz.py não tinham)."""
    try:
        print(texto)
    except UnicodeEncodeError:
        print(texto.encode("ascii", errors="replace").decode("ascii"))


def _escolher_microfone_se_faltar_padrao() -> None:
    """Windows sem microfone padrão de gravação (visto no notebook servidor:
    "Error querying device -1") — escolhe um que exista em vez de falhar.
    Só age nesse caso: com padrão definido não muda nada. Dá pra forçar um
    com SOFOS_MIC_DEVICE (trecho do nome, ex: "Microfone")."""
    try:
        forcado = os.getenv("SOFOS_MIC_DEVICE", "").strip().lower()
        if not forcado:
            sd.query_devices(kind="input")  # levanta se não há padrão
            return
    except Exception:
        forcado = ""
    try:
        entradas = [(i, d["name"]) for i, d in enumerate(sd.query_devices()) if d["max_input_channels"] > 0]
        escolhida = next((i for i, n in entradas if forcado and forcado in n.lower()), None)
        if escolhida is None:
            escolhida = next((i for i, n in entradas if "microfone" in n.lower() or "microphone" in n.lower()), None)
        if escolhida is None and entradas:
            escolhida = entradas[0][0]
        if escolhida is not None:
            sd.default.device = (escolhida, sd.default.device[1])
    except Exception as exc:
        print(f"[voz] não consegui escolher um microfone: {exc}")


_escolher_microfone_se_faltar_padrao()

# ── Configurações ─────────────────────────────────────────

# Tamanho do modelo Whisper:
# "tiny"   → rapidíssimo, menos preciso (~39MB)
# "base"   → rápido, ok para português (~74MB)
# "small"  → bom equilíbrio — RECOMENDADO (~244MB)
# "medium" → mais preciso, mais lento (~769MB)
WHISPER_TAMANHO = os.getenv("WHISPER_MODEL", "small")

# Taxa de amostragem do microfone (16000 Hz é o padrão do Whisper)
TAXA_AMOSTRAGEM = 16000

# Detecção de silêncio (grava até a pessoa parar de falar, em vez de
# duração fixa): volume abaixo de LIMIAR_SILENCIO por DURACAO_SILENCIO
# segundos seguidos encerra a gravação. DURACAO_MAXIMA é uma trava de
# segurança pra nunca gravar pra sempre se o mic captar ruído constante.
LIMIAR_SILENCIO  = int(os.getenv("VOZ_LIMIAR_SILENCIO", "500"))
DURACAO_SILENCIO = float(os.getenv("VOZ_DURACAO_SILENCIO", "1.5"))
DURACAO_MAXIMA   = int(os.getenv("VOZ_DURACAO_MAXIMA", "30"))

# Voz do edge-tts para português brasileiro
# Outras opções: "pt-BR-AntonioNeural" (masculina)
VOZ_EDGE = os.getenv("EDGE_VOICE", "pt-BR-FranciscaNeural")

# Modelo de voz do Piper TTS (só usado se SOFOS_TTS_PROVIDER=piper).
# Baixe o .onnx e o .onnx.json correspondente em
# https://github.com/rhasspy/piper/blob/master/VOICES.md (ex: voz
# "pt_BR-faber-medium") e aponte pro arquivo .onnx aqui. Caminho relativo
# é resolvido a partir da pasta deste arquivo (não do diretório de onde o
# processo foi iniciado — o widget pode ser aberto de qualquer lugar).
VOZ_PIPER_MODELO = str(BASE_DIR / os.getenv("PIPER_VOICE_PATH", "voices/pt_BR-faber-medium.onnx"))

# Voicebox (voz clonada, local — https://voicebox.sh, só usado se
# SOFOS_TTS_PROVIDER=voicebox). Ao contrário dos outros provedores, é um
# app separado rodando em segundo plano: o Sofos só dispara o pedido via
# HTTP, quem toca o áudio é o próprio Voicebox. Precisa estar aberto.
VOICEBOX_URL        = os.getenv("VOICEBOX_URL", "http://127.0.0.1:17493")
VOICEBOX_PERFIL     = os.getenv("VOICEBOX_PROFILE", "Jarvis")

# Configuração do ElevenLabs (se SOFOS_TTS_PROVIDER=elevenlabs)
ELEVENLABS_KEY     = os.getenv("SOFOS_ELEVENLABS_API_KEY", "")
TTS_PROVIDER       = os.getenv("SOFOS_TTS_PROVIDER", "edge")

# Velocidade da fala ao ler o login do Sala do Futuro (ver
# falar_login_sala_futuro) — mais devagar que o normal (1.0) pra dar
# tempo de anotar RA/Dígito/Senha de ouvido. Só tem efeito no edge-tts e
# no Piper; ElevenLabs e Voicebox não expõem controle de velocidade
# nessas APIs, então falam na velocidade normal mesmo.
VELOCIDADE_LOGIN_SALA_FUTURO = float(os.getenv("VOZ_VELOCIDADE_LOGIN", "0.7"))

# Resumo antes de falar: respostas curtas (confirmações, status) são
# faladas do jeito que vieram; respostas longas (parágrafos, listas)
# passam antes pelo modelo rápido do Ollama (o mesmo já usado pra
# planejar ferramentas de arquivo) pra virar 1-2 frases faladas — a
# versão em texto na tela continua completa, só a voz é resumida.
OLLAMA_HOST              = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")
MODELO_RESUMO_FALA       = os.getenv("OLLAMA_FILE_PLANNING_MODEL", "llama3.2:3b")
LIMIAR_RESUMO_FALA       = int(os.getenv("VOZ_LIMIAR_RESUMO", "220"))

# ── Modelo Whisper (carregado só quando necessário) ───────

_modelo_whisper = None


def _obter_modelo():
    """
    Carrega o modelo Whisper na primeira vez que for chamado.
    Nas próximas vezes, reutiliza o que já está na memória.
    Isso se chama "lazy loading" — carrega só quando precisa.
    """
    global _modelo_whisper

    if _modelo_whisper is None:
        from faster_whisper import WhisperModel
        _log(f"  → Carregando Whisper '{WHISPER_TAMANHO}' (primeira vez demora um pouco)...")
        _modelo_whisper = WhisperModel(
            WHISPER_TAMANHO,
            device="cpu",        # usa CPU (sem precisar de GPU)
            compute_type="int8"  # int8 é mais rápido e usa menos memória
        )
        _log("  ✓ Whisper carregado e pronto!")

    return _modelo_whisper


# Modelo MENOR só pra transcrição ao vivo (ouvir_ao_vivo): o "small" leva
# vários segundos por passada numa CPU sem GPU e o texto aparecia de uma
# vez só no fim. O "base" acompanha a fala. VOZ_MODELO_VIVO=small volta pro
# mesmo modelo (mais preciso, mais lento); VOZ_FINAL_PRECISA=true refaz o
# texto final com o modelo principal (melhor, mas espera mais no fim).
MODELO_VIVO_TAMANHO = os.getenv("VOZ_MODELO_VIVO", "base")
FINAL_PRECISA = os.getenv("VOZ_FINAL_PRECISA", "false").lower() == "true"
_modelo_vivo = None
_modelo_vivo_lock = threading.Lock()


def _obter_modelo_vivo():
    global _modelo_vivo
    with _modelo_vivo_lock:
        if _modelo_vivo is None:
            if MODELO_VIVO_TAMANHO == WHISPER_TAMANHO:
                _modelo_vivo = _obter_modelo()
            else:
                from faster_whisper import WhisperModel
                _log(f"  → Carregando Whisper '{MODELO_VIVO_TAMANHO}' (transcrição ao vivo)...")
                _modelo_vivo = WhisperModel(MODELO_VIVO_TAMANHO, device="cpu", compute_type="int8")
                _log("  ✓ Whisper ao vivo pronto!")
    return _modelo_vivo


def precarregar_vivo() -> None:
    """Carrega o modelo da transcrição ao vivo em segundo plano (na primeira
    vez também baixa), pra o primeiro clique no microfone não esperar."""
    threading.Thread(target=_obter_modelo_vivo, daemon=True, name="whisper-vivo").start()


def _transcrever_vivo(audio: np.ndarray) -> str:
    segmentos, _ = _obter_modelo_vivo().transcribe(
        audio.astype(np.float32, copy=False), language="pt", beam_size=1,
        condition_on_previous_text=False, temperature=0.0,
    )
    return " ".join(s.text for s in segmentos).strip()


# ── Funções de entrada (STT) ──────────────────────────────

def gravar_audio(segundos: int = None, duracao_maxima: float = None) -> np.ndarray:
    """
    Grava áudio do microfone.

    Parâmetros:
        segundos → se passado, grava por essa duração fixa (comportamento
                    antigo). Se None (padrão), grava até detectar que a
                    pessoa parou de falar (silêncio), até no máximo
                    DURACAO_MAXIMA segundos (ou `duracao_maxima`, se
                    passado — usado pela escuta contínua pra usar uma
                    janela bem mais curta que os 30s do push-to-talk).

    Retorna:
        Array numpy com os dados de áudio (float32, formato do Whisper)
    """
    if segundos is not None:
        return _gravar_duracao_fixa(segundos)
    audio, _houve_fala = _gravar_ate_silencio(duracao_maxima)
    return audio


def _gravar_duracao_fixa(segundos: int) -> np.ndarray:
    """Grava por uma duração fixa em segundos, sem detectar silêncio."""
    _log(f"  🎤 Gravando por {segundos} segundos... (fale agora!)")

    audio = sd.rec(
        int(segundos * TAXA_AMOSTRAGEM),
        samplerate=TAXA_AMOSTRAGEM,
        channels=1,       # mono (1 canal é suficiente)
        dtype="float32"   # formato float32 para o Whisper
    )
    sd.wait()  # aguarda terminar de gravar

    _log("  ✓ Gravação concluída!")
    return audio.flatten()  # transforma de [[val]] para [val]


def _ler_ate_silencio(stream, duracao_maxima: float = None, espera_maxima: float = None) -> tuple[np.ndarray, bool]:
    """
    Lê de um sd.InputStream JÁ ABERTO (passado por quem chama) em chunks
    de 0.5s, medindo o volume (RMS) de cada um. Só começa a contar
    silêncio DEPOIS de detectar que a pessoa falou algo — sem isso, a
    pausa natural antes de começar a falar já derrubaria a gravação. Para
    quando junta DURACAO_SILENCIO segundos de silêncio seguidos após a
    fala, ou ao atingir uma das travas de segurança:

    `espera_maxima` — quanto tempo esperar a fala COMEÇAR antes de
    desistir (nenhum chunk acima do limiar ainda). Usado pela escuta
    contínua pra não ficar "gravando" por 30s inteiros só ouvindo
    silêncio (ver ouvir_continuo). Se não passado, usa o mesmo
    valor de `duracao_maxima` — comportamento antigo do push-to-talk,
    onde as duas travas eram uma coisa só.

    `duracao_maxima` — depois que a fala JÁ COMEÇOU, quanto tempo no
    total ainda é permitido gravar (padrão DURACAO_MAXIMA, 30s) — trava
    de segurança contra ruído constante que nunca cala. Importante:
    diferente de `espera_maxima`, essa trava só existe pra evitar gravar
    pra sempre, não pra cortar frase no meio — foi visto ao vivo um
    `espera_maxima` curto (6s) sendo usado como teto ÚNICO cortando o
    usuário no meio de uma frase mais longa ("Sofos, me lembre amanhã
    quando eu chegar de tirar o lixo" virou lixo truncado) — por isso as
    duas travas existem separadas agora.

    Devolve (audio, houve_fala) — quem chama decide se vale a pena
    transcrever um trecho onde `houve_fala` nunca ficou True (ver
    ouvir_continuo, que pulam o Whisper nesse
    caso).
    """
    duracao_chunk = 0.5
    tamanho_chunk = int(TAXA_AMOSTRAGEM * duracao_chunk)
    chunks_silencio_max = max(1, round(DURACAO_SILENCIO / duracao_chunk))
    duracao_maxima_real = duracao_maxima if duracao_maxima is not None else DURACAO_MAXIMA
    chunks_max = max(1, round(duracao_maxima_real / duracao_chunk))
    chunks_espera_max = max(1, round((espera_maxima if espera_maxima is not None else duracao_maxima_real) / duracao_chunk))

    frames = []
    chunks_silencio = 0
    houve_fala = False
    indice_chunk = 0
    while True:
        teto = chunks_max if houve_fala else chunks_espera_max
        if indice_chunk >= teto:
            break

        chunk, _ = stream.read(tamanho_chunk)
        frames.append(chunk)
        indice_chunk += 1

        rms = np.sqrt(np.mean(np.square(chunk.astype(np.float32))))
        if rms >= LIMIAR_SILENCIO:
            houve_fala = True
            chunks_silencio = 0
        elif houve_fala:
            chunks_silencio += 1
            if chunks_silencio >= chunks_silencio_max:
                break

    _log("  ✓ Silêncio detectado, gravação concluída!" if houve_fala else "  ✓ Gravação concluída!")

    # int16 (-32768..32767) → float32 (-1.0..1.0), formato que o Whisper espera
    audio_int16 = np.concatenate(frames, axis=0).flatten()
    audio = audio_int16.astype(np.float32) / 32768.0
    return audio, houve_fala


def _gravar_ate_silencio(duracao_maxima: float = None, espera_maxima: float = None) -> tuple[np.ndarray, bool]:
    """Abre o mic, grava até silêncio (ver _ler_ate_silencio) e fecha —
    usado pelo push-to-talk (gravar_audio/ouvir), onde abrir/fechar o
    device uma vez por chamada não tem problema. A escuta contínua NÃO
    usa isso — usa stream_continuo() + escuta_continua.Captador, que mantêm
    o device aberto entre um ciclo e outro (ver motivo lá)."""
    _log("  🎤 Ouvindo... (fale seu comando)")
    with sd.InputStream(samplerate=TAXA_AMOSTRAGEM, channels=1, dtype="int16") as stream:
        return _ler_ate_silencio(stream, duracao_maxima, espera_maxima)


def transcrever(audio: np.ndarray, rapido: bool = False, registrar: bool = True) -> str:
    """
    Converte áudio (numpy float32, -1..1, 16 kHz) em texto usando Whisper.

    `rapido=True`: beam_size=1 (busca gulosa) — bem mais rápido e um
    pouco menos preciso. Usado pela escuta contínua só pra conferir se
    o começo de um trecho tem "Sofos"; o pedido em si é transcrito no
    modo normal (ver widget.py, _loop_escuta_continua).

    O faster-whisper aceita o array direto — antes isso passava por um
    .wav temporário em disco a cada trecho.
    """
    modelo = _obter_modelo()
    segmentos, _ = modelo.transcribe(
        audio.astype(np.float32, copy=False), language="pt", beam_size=1 if rapido else 5,
    )
    texto = " ".join(s.text for s in segmentos).strip()
    if registrar:
        _log(f"  ✓ Você disse: '{texto}'")
    return texto


def transcrever_arquivo(caminho: str) -> str:
    """Transcreve um arquivo de áudio já existente (webm/mp4/ogg/wav,
    qualquer formato que o ffmpeg entenda) — usado pelo /api/transcrever
    (voz no celular, ver app.py), que recebe o áudio já gravado do
    navegador em vez de captar do microfone local como transcrever()
    acima. faster-whisper aceita caminho de arquivo direto, sem precisar
    converter pra WAV/numpy primeiro como o fluxo do desktop faz."""
    modelo = _obter_modelo()
    segmentos, _ = modelo.transcribe(caminho, language="pt")
    texto = " ".join(s.text for s in segmentos).strip()
    _log(f"  ✓ Você disse (celular): '{texto}'")
    return texto


def ouvir(segundos: int = None) -> str:
    """
    Função principal: grava e transcreve em uma chamada só.

    Uso:
        texto = ouvir()         # grava até detectar silêncio (padrão)
        texto = ouvir(10)       # grava por 10 segundos fixos
    """
    audio = gravar_audio(segundos)
    return transcrever(audio)


def ouvir_continuo(espera_maxima: float = 6.0, duracao_maxima: float = None) -> str:
    """Pra escuta ambiente (sempre ligada, ver widget.py
    _loop_escuta_continua): só ESPERA a fala começar por `espera_maxima`
    (padrão 6s, bem mais curto que os 30s do push-to-talk) — se não
    detectar NENHUMA fala nesse tempo (silêncio/ruído de fundo, o caso
    mais comum quando ninguém tá falando com o Sofos), nem chama o
    Whisper, devolve "" na hora. Sem isso, escutar o dia inteiro rodaria
    transcrição a cada poucos segundos só pra ouvir silêncio.

    Uma vez que a fala JÁ COMEÇOU, porém, usa o mesmo teto generoso do
    push-to-talk (`duracao_maxima`, padrão DURACAO_MAXIMA/30s) — não o
    `espera_maxima` curto — pra não cortar o usuário no meio de uma frase
    mais longa (bug visto ao vivo: um teto único de 6s truncava pedidos
    tipo "Sofos, me lembre amanhã quando eu chegar de tirar o lixo" antes
    da frase terminar)."""
    audio, houve_fala = _gravar_ate_silencio(duracao_maxima=duracao_maxima, espera_maxima=espera_maxima)
    if not houve_fala:
        return ""
    return transcrever(audio)


def ouvir_ao_vivo(ao_parcial, espera_maxima: float = 8.0) -> str:
    """Push-to-talk com transcrição ao vivo: enquanto a pessoa fala, uma
    thread transcreve (modo rápido) tudo que já foi gravado e chama
    `ao_parcial(texto)` — a interface mostra o texto aparecendo. A gravação
    ainda termina no silêncio (mesmas regras de _ler_ate_silencio), e o
    texto FINAL sai de uma transcrição normal do áudio inteiro, mais
    precisa que as parciais. Devolve "" se ninguém falou em `espera_maxima`."""
    duracao_chunk = 0.25
    tamanho_chunk = int(TAXA_AMOSTRAGEM * duracao_chunk)
    chunks_silencio_max = max(1, round(DURACAO_SILENCIO / duracao_chunk))
    chunks_max = max(1, round(DURACAO_MAXIMA / duracao_chunk))
    chunks_espera_max = max(1, round(espera_maxima / duracao_chunk))

    frames = []
    estado = {"fala": False}
    parar = threading.Event()

    def parciais():
        feitos = 0
        while not parar.is_set():
            n = len(frames)
            if estado["fala"] and n - feitos >= 2:  # >= 0,5s de áudio novo
                audio = np.concatenate(frames[:n], axis=0).flatten().astype(np.float32) / 32768.0
                try:
                    texto = _transcrever_vivo(audio)
                except Exception as exc:
                    _log(f"[voz] parcial falhou: {exc}")
                    return
                feitos = n
                if not parar.is_set() and texto:
                    ao_parcial(texto)
            else:
                parar.wait(0.2)

    _log("  🎤 Ouvindo ao vivo... (fale seu comando)")
    thread = threading.Thread(target=parciais, daemon=True, name="voz-parciais")
    chunks_silencio = 0
    indice = 0
    try:
        with sd.InputStream(samplerate=TAXA_AMOSTRAGEM, channels=1, dtype="int16") as stream:
            thread.start()
            while indice < (chunks_max if estado["fala"] else chunks_espera_max):
                chunk, _ = stream.read(tamanho_chunk)
                frames.append(chunk)
                indice += 1
                rms = np.sqrt(np.mean(np.square(chunk.astype(np.float32))))
                if rms >= LIMIAR_SILENCIO:
                    estado["fala"] = True
                    chunks_silencio = 0
                elif estado["fala"]:
                    chunks_silencio += 1
                    if chunks_silencio >= chunks_silencio_max:
                        break
    finally:
        parar.set()
        if thread.is_alive():
            thread.join(timeout=15)  # termina a parcial em andamento antes da final

    audio = np.concatenate(frames, axis=0).flatten().astype(np.float32) / 32768.0
    if not estado["fala"]:
        # Pico de volume ouvido, pra ver se o problema é microfone mudo/baixo
        # (pico perto de 0) ou limiar alto demais (VOZ_LIMIAR_SILENCIO).
        pico = int(np.abs(audio).max() * 32768) if audio.size else 0
        _log(f"  (nenhuma fala detectada — pico de volume {pico}, limiar {LIMIAR_SILENCIO}, microfone: {sd.query_devices(sd.default.device[0])['name']})")
        return ""
    if FINAL_PRECISA:
        return transcrever(audio)
    texto = _transcrever_vivo(audio)  # modelo rápido: sem espera no fim
    _log(f"  ✓ Você disse: '{texto}'")
    return texto


@contextlib.contextmanager
def stream_continuo():
    """Abre o microfone UMA VEZ e mantém aberto pra escuta contínua (ver
    escuta_continua.Captador, que lê dele sem parar), em vez de
    abrir/fechar o device a cada leitura (era isso que
    ouvir_continuo/_gravar_ate_silencio faziam antes). Visto ao vivo: abrir o device de novo a cada ciclo tem
    um custo real (inicialização do driver de áudio) — o suficiente pra
    criar uma lacuna real em que o Sofos simplesmente não estava gravando
    nada, e o usuário falando bem nessa hora não era captado."""
    with sd.InputStream(samplerate=TAXA_AMOSTRAGEM, channels=1, dtype="int16") as stream:
        yield stream


# ── Funções de saída (TTS) ────────────────────────────────

_fila_falar = queue.Queue()
_worker_fala_lock = threading.Lock()
_worker_fala_rodando = False

# Setado (na hora, síncrono, na mesma thread de quem chama falar()) assim
# que uma fala é ENFILEIRADA, não só quando a thread de fala pega ela pra
# tocar — usado pela escuta contínua do widget (widget.py) pra pausar o
# mic o quanto antes. Sem isso existe uma corrida real (não só teórica,
# já vista ao vivo): entre falar() ser chamado e a thread de fala
# realmente pegar o item da fila e disparar o callback abaixo, pode passar
# tempo suficiente (ex: primeira carga do modelo Piper, alguns segundos)
# pra escuta contínua já ter voltado a gravar e captado o início do
# próprio áudio do Sofos saindo pela caixa de som.
_falando_ou_pendente = threading.Event()

# Callback opcional pra quem quiser saber quando a fala começa/termina (ex:
# widget.py, pra acender o estado "falando" do núcleo holográfico) — None
# por padrão, não afeta ninguém que não chamar definir_callback_estado_fala.
_callback_estado_fala = None


def esta_falando_ou_pendente() -> bool:
    """True desde o instante que falar() é chamado (mesmo antes do áudio
    começar a tocar de verdade) até a fila de fala esvaziar de vez.
    Diferente do callback de definir_callback_estado_fala (que só dispara
    quando a thread de fala já pegou o item da fila): ver o comentário em
    _falando_ou_pendente acima pra saber por que essa diferença importa."""
    return _falando_ou_pendente.is_set()


def definir_callback_estado_fala(callback) -> None:
    """callback(falando: bool) — chamado True logo antes de tocar o áudio
    de uma fala da fila, False logo depois. Passe None pra remover."""
    global _callback_estado_fala
    _callback_estado_fala = callback


def falar(texto: str, _pular_remocao_login: bool = False, velocidade: float = 1.0, resumir: bool = True):
    """
    Faz o Sofos falar o texto em voz alta — ENFILEIRADO: se chegar mais de
    uma fala rápido (ex: progresso passo a passo de uma tarefa, curso a
    curso), elas tocam uma de cada vez, em ordem, nunca sobrepostas (antes
    cada chamada virava sua própria thread e tocava ao mesmo tempo das
    outras, uma por cima da outra).

    Usa ElevenLabs, Piper ou Voicebox se configurado (SOFOS_TTS_PROVIDER),
    senão usa edge-tts (gratuito, padrão). Se o texto for longo, resume
    antes de falar (ver _resumir_para_fala). Não trava a interface — quem
    chama só põe na fila e segue, uma única thread de fundo consome.

    velocidade: 1.0 = normal, <1.0 = mais devagar (ex: 0.7 = 70% da
    velocidade). Só tem efeito no edge-tts e no Piper.

    resumir=False: fala o texto inteiro mesmo sendo longo — pra respostas
    com números calculados em código (ex: minutos do ônibus, onibus.py),
    que o resumo do modelo pode cortar ou trocar.

    _pular_remocao_login: uso interno de falar_login_sala_futuro() — o
    texto ali JÁ É o login que o Pedro pediu explicitamente pra ouvir,
    então não faz sentido filtrar ele de novo (senão nunca falaria nada).
    """
    if TTS_PROVIDER == "elevenlabs" and ELEVENLABS_KEY:
        alvo = _falar_elevenlabs
    elif TTS_PROVIDER == "piper":
        alvo = _falar_piper
    elif TTS_PROVIDER == "voicebox":
        alvo = _falar_voicebox
    else:
        alvo = _falar_edge

    _garantir_worker_fala()
    _falando_ou_pendente.set()
    _fila_falar.put((texto, alvo, _pular_remocao_login, velocidade, resumir))


def _garantir_worker_fala():
    """Inicia a thread que consome a fila de falas — uma vez só (lazy)."""
    global _worker_fala_rodando
    with _worker_fala_lock:
        if _worker_fala_rodando:
            return
        _worker_fala_rodando = True
        threading.Thread(target=_worker_fala, daemon=True).start()


def _worker_fala():
    """Consome a fila e fala uma mensagem de cada vez — cada _falar_*
    (edge/piper/elevenlabs) bloqueia até o áudio terminar de tocar
    (playsound é síncrono), então processar em série aqui garante que a
    próxima fala só começa depois da anterior acabar."""
    while True:
        texto, sintetizar, pular_login, velocidade, resumir = _fila_falar.get()
        if _callback_estado_fala:
            try:
                _callback_estado_fala(True)
            except Exception:
                pass
        try:
            _falar_um(texto, sintetizar, pular_login, velocidade, resumir)
        except Exception as e:
            _log(f"  ✗ Erro ao falar: {e}")
        finally:
            _fila_falar.task_done()
            # Só limpa se não sobrou mais nada na fila — outra fala pode
            # já ter sido enfileirada enquanto esta tocava (ver docstring
            # de falar()), e nesse caso ainda estamos "falando ou pendente"
            # de verdade.
            if _fila_falar.empty():
                _falando_ou_pendente.clear()
            if _callback_estado_fala:
                try:
                    _callback_estado_fala(False)
                except Exception:
                    pass


def _falar_um(texto: str, sintetizar, pular_remocao_login: bool = False, velocidade: float = 1.0,
             resumir: bool = True):
    """Remove URLs e o login do Sala do Futuro (nunca fazem sentido/são
    seguros falados em voz alta) e resume o texto se for longo, só então
    chama a síntese de voz."""
    texto = _remover_urls(texto)
    # "Fonte: <site>" do fim das pesquisas (pesquisa_web.py) fica só na tela.
    texto = re.sub(r"(?im)^\s*fonte:.*$", "", texto).strip()
    if not pular_remocao_login:
        texto = _remover_login_sala_futuro(texto)
    sintetizar(_resumir_para_fala(texto) if resumir else texto, velocidade)


# RA/Dígito/Senha (login do Sala do Futuro, ver tarefas.ler_login) nunca
# são falados por padrão — dado sensível, sem motivo pra sair pelas caixas
# de som. Formato exato gravado por _normalizar_login em tarefas.py: 3
# linhas, "RA: valor" / "Digito: valor" / "Senha: valor".
#
# De propósito restrito só a ESSE dado (não um mecanismo genérico de
# "qualquer coisa sensível") — falar_login_sala_futuro()/"fala pra mim"
# só deve valer pro login do Sala do Futuro por enquanto.
_BLOCO_LOGIN_SALA_FUTURO_PATTERN = re.compile(
    r"\n*R\.?A\.?:\s*\S+\s*\nD[ií]gito:\s*\S+\s*\nSenha:\s*\S+\s*",
    re.IGNORECASE,
)

# Guarda o último login do Sala do Futuro que ficou de fora da fala, pra
# "fala pra mim"/"diga pra mim" (ver widget.py) conseguir recuperar e
# falar só isso, quando pedido explicitamente logo em seguida.
_ultimo_login_sala_futuro = None


def _remover_login_sala_futuro(texto: str) -> str:
    global _ultimo_login_sala_futuro
    m = _BLOCO_LOGIN_SALA_FUTURO_PATTERN.search(texto)
    if not m:
        return texto
    _ultimo_login_sala_futuro = m.group(0).strip()
    return (texto[:m.start()] + texto[m.end():]).strip()


def _com_pausas_entre_campos(bloco: str) -> str:
    """Acrescenta um ponto final em cada linha (RA/Dígito/Senha) SÓ na
    versão que vai pra síntese — sem isso o TTS não pausa direito entre um
    campo e outro, saindo tudo colado ("...cento e trinta e quatro mil
    quatrocentos e oitenta e oito Digito X Senha..."). Não altera
    _ultimo_login_sala_futuro nem nada que apareça em texto na tela."""
    linhas = [l for l in bloco.splitlines() if l.strip()]
    return "\n".join(l if l.endswith((".", "!", "?")) else l + "." for l in linhas)


def falar_login_sala_futuro() -> bool:
    """Fala o último login do Sala do Futuro que ficou de fora da
    narração (ver _remover_login_sala_futuro) — usado quando o Pedro pede
    explicitamente "fala pra mim"/"diga pra mim" logo depois. Mais devagar
    que o normal (VELOCIDADE_LOGIN_SALA_FUTURO), com uma pausa entre
    RA/Dígito/Senha (ver _com_pausas_entre_campos), pra dar tempo de
    anotar de ouvido. Retorna False (e não fala nada) se não havia nenhum
    login guardado pra essa sessão."""
    if not _ultimo_login_sala_futuro:
        return False
    falar(
        _com_pausas_entre_campos(_ultimo_login_sala_futuro),
        _pular_remocao_login=True,
        velocidade=VELOCIDADE_LOGIN_SALA_FUTURO,
    )
    return True


# Cobre o padrão comum das respostas prontas ("Servidor aberto —
# http://..."), removendo a cláusula inteira (conector + URL) em vez de só
# a URL — senão sobraria um "—" ou ":" pendurado no fim da frase.
_URL_CLAUSULA_FINAL = re.compile(r"\s*[-–—:]\s*[^-–—:]*?https?://\S+\.?\s*$")
_URL_QUALQUER = re.compile(r"https?://\S+")


def _remover_urls(texto: str) -> str:
    """URL não serve pra nada falada em voz alta (o TTS soletra ou lê
    palavra por palavra) — removida antes de falar, mas continua normal
    no texto da tela pra quem quiser clicar/copiar."""
    sem_url = _URL_CLAUSULA_FINAL.sub(".", texto.rstrip())
    # Qualquer URL que sobrar fora desse padrão (não deveria, mas melhor
    # não arriscar) vira "o link" em vez de ser lida crua.
    sem_url = _URL_QUALQUER.sub("o link", sem_url)
    return sem_url.strip()


def _resumir_para_fala(texto: str) -> str:
    """
    Textos curtos (confirmações, status) são falados como vieram. Textos
    longos passam pelo modelo rápido do Ollama (o mesmo usado pra
    planejar ferramentas de arquivo) e viram um resumo de 1-2 frases,
    como se o Sofos estivesse explicando de viva voz o que entendeu —
    sem listas, sem formatação. Se o resumo falhar por qualquer motivo
    (Ollama fora do ar, etc.), fala o texto original em vez de ficar mudo.
    """
    texto = texto.strip()
    if len(texto) <= LIMIAR_RESUMO_FALA:
        return texto

    try:
        import ollama
        cliente = ollama.Client(host=OLLAMA_HOST)
        resposta = cliente.chat(
            model=MODELO_RESUMO_FALA,
            messages=[{
                "role": "user",
                "content": (
                    "Resuma a resposta abaixo em até duas frases curtas, "
                    "em português, como se estivesse explicando de viva voz "
                    "o que você entendeu — sem listas, sem formatação, só "
                    "o essencial:\n\n" + texto
                ),
            }],
        )
        resumo = resposta["message"]["content"].strip()
        return resumo or texto
    except Exception:
        return texto


def _velocidade_para_edge(velocidade: float) -> str:
    """Converte um multiplicador de velocidade (1.0 = normal) pro formato
    de porcentagem do edge-tts (ex: 0.7 -> "-30%")."""
    percent = round((velocidade - 1.0) * 100)
    sinal = "+" if percent >= 0 else ""
    return f"{sinal}{percent}%"


def _falar_edge(texto: str, velocidade: float = 1.0):
    """
    Síntese de voz usando edge-tts (voz neural Microsoft, qualidade boa).
    Toca o áudio com playsound3 (funciona no Python 3.14, sem pygame).
    """
    import asyncio
    import edge_tts
    from playsound3 import playsound

    async def _gerar():
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
            nome = f.name
        comunicador = edge_tts.Communicate(texto, VOZ_EDGE, rate=_velocidade_para_edge(velocidade))
        await comunicador.save(nome)
        return nome

    nome = asyncio.run(_gerar())

    try:
        playsound(nome)
    finally:
        try:
            os.unlink(nome)
        except Exception:
            pass


_voz_piper = None


def _obter_voz_piper():
    """Carrega o modelo Piper na primeira vez (lazy loading), como o Whisper."""
    global _voz_piper

    if _voz_piper is None:
        from piper import PiperVoice
        _log(f"  → Carregando voz Piper ({VOZ_PIPER_MODELO})...")
        _voz_piper = PiperVoice.load(VOZ_PIPER_MODELO)
        _log("  ✓ Voz Piper carregada!")

    return _voz_piper


def sintetizar_piper_bytes(texto: str, velocidade: float = 1.0) -> bytes:
    """Mesma síntese de _falar_piper, mas devolve os bytes do WAV em vez
    de tocar local — usado pelo /api/tts (voz no celular, ver tts.py),
    que precisa mandar o áudio pela rede, não tocar no alto-falante do
    PC. Levanta FileNotFoundError se o modelo Piper não estiver baixado
    (quem chama decide o fallback, diferente de _falar_piper que já cai
    pro edge-tts sozinho)."""
    import io
    import wave
    from piper import SynthesisConfig

    voz = _obter_voz_piper()

    syn_config = None
    if velocidade != 1.0:
        base = voz.config.length_scale or 1.0
        syn_config = SynthesisConfig(length_scale=base / velocidade)

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        voz.synthesize_wav(texto, wav_file, syn_config=syn_config)
    return buffer.getvalue()


def _falar_piper(texto: str, velocidade: float = 1.0):
    """
    Síntese de voz usando Piper TTS — neural e, ao contrário do edge-tts
    e do ElevenLabs, roda 100% localmente sem chamar API nenhuma (nem
    key, nem internet, nem custo por uso). Requer o modelo .onnx baixado
    manualmente (ver VOZ_PIPER_MODELO / PIPER_VOICE_PATH).

    velocidade < 1.0 fala mais devagar via length_scale (no Piper, quanto
    maior o length_scale, mais devagar — por isso é o valor base do
    próprio modelo dividido pela velocidade, não multiplicado).
    """
    import wave
    from piper import SynthesisConfig
    from playsound3 import playsound

    try:
        voz = _obter_voz_piper()
    except FileNotFoundError:
        _log(f"  ✗ Modelo Piper não encontrado em '{VOZ_PIPER_MODELO}', usando edge-tts...")
        _falar_edge(texto, velocidade)
        return

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        nome = f.name

    syn_config = None
    if velocidade != 1.0:
        base = voz.config.length_scale or 1.0
        syn_config = SynthesisConfig(length_scale=base / velocidade)

    with wave.open(nome, "wb") as wav_file:
        voz.synthesize_wav(texto, wav_file, syn_config=syn_config)

    try:
        playsound(nome)
    finally:
        try:
            os.unlink(nome)
        except Exception:
            pass


def _falar_voicebox(texto: str, velocidade: float = 1.0):
    """
    Síntese de voz usando o Voicebox (voz clonada, local, motor Qwen via
    o perfil configurado em VOICEBOX_PROFILE). Diferente dos outros
    provedores, quem toca o áudio é o próprio Voicebox — aqui só
    disparamos o pedido HTTP e retornamos; não baixa nem toca arquivo
    (depende de "autoplay_on_generate" estar ligado nas configurações
    do Voicebox — vem ligado por padrão).

    Usa /generate (não /speak) forçando language="pt" e engine="qwen"
    explicitamente: o endpoint /speak ignora o idioma configurado no
    perfil e sempre gera em inglês (bug do Voicebox), o que dá um
    sotaque pesado em texto português. /generate respeita o parâmetro.

    A geração é bem mais lenta que edge/Piper (dezenas de segundos numa
    CPU sem GPU). Se o Voicebox não estiver aberto, cai pro edge-tts.

    velocidade: ignorado — a API do Voicebox usada aqui não expõe
    controle de velocidade; existe só pra manter a assinatura igual à
    dos outros provedores (ver falar()).
    """
    import requests

    try:
        perfis = requests.get(f"{VOICEBOX_URL}/profiles", timeout=10).json()
        perfil = next(
            (p for p in perfis if p["name"].lower() == VOICEBOX_PERFIL.lower()), None
        )
        if perfil is None:
            raise ValueError(f"perfil '{VOICEBOX_PERFIL}' não encontrado no Voicebox")

        resposta = requests.post(
            f"{VOICEBOX_URL}/generate",
            json={
                "text": texto,
                "profile_id": perfil["id"],
                "language": "pt",
                "engine": "qwen",
            },
            timeout=10,
        )
        resposta.raise_for_status()
    except Exception as e:
        _log(f"  ✗ Voicebox indisponível ({e}), usando edge-tts...")
        _falar_edge(texto, velocidade)


def _falar_elevenlabs(texto: str, velocidade: float = 1.0):
    """
    Síntese de voz usando ElevenLabs (qualidade premium).
    Requer SOFOS_ELEVENLABS_API_KEY no .env

    velocidade: ignorado — o endpoint do ElevenLabs usado aqui não tem
    parâmetro de velocidade documentado (mesma limitação já anotada em
    tts.py).
    """
    try:
        from elevenlabs.client import ElevenLabs
        from elevenlabs import play

        cliente = ElevenLabs(api_key=ELEVENLABS_KEY)
        audio = cliente.text_to_speech.convert(
            text=texto,
            voice_id="pNInz6obpgDQGcFmaJgB",  # voz "Adam" (multilingual)
            model_id="eleven_multilingual_v2"
        )
        play(audio)

    except Exception as e:
        _log(f"  ✗ ElevenLabs falhou ({e}), usando edge-tts...")
        _falar_edge(texto, velocidade)


# ── Teste direto ──────────────────────────────────────────
# python voz.py

if __name__ == "__main__":
    _log("=" * 50)
    _log("  Teste de voz — Sofos")
    _log("=" * 50)
    _log()

    _log("Testando TTS (saída de voz)...")
    falar("Olá! Eu sou o Sofos. Estou funcionando perfeitamente.")
    import time
    time.sleep(4)  # aguarda a voz terminar

    _log()
    _log("Testando STT (entrada de voz, para sozinho no silêncio)...")
    texto = ouvir()
    _log(f"Você disse: {texto}")
