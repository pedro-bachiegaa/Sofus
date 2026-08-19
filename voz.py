# ============================================================
#  VOZ.PY — Entrada e saída de voz do Sofos
#
#  O que esse arquivo faz:
#  - ENTRADA: grava o microfone e converte pra texto (STT)
#             usando faster-whisper (100% local, sem API)
#  - SAÍDA:   fala o texto usando edge-tts (gratuito)
#             ou ElevenLabs (premium, configurado no .env)
#
#  Dependências:
#    pip install faster-whisper sounddevice scipy pygame edge-tts
#
#  Como funciona o STT (Speech-to-Text):
#    1. sounddevice grava o áudio do microfone
#    2. scipy salva em arquivo .wav temporário
#    3. faster-whisper transcreve o áudio para texto
#    4. o arquivo temporário é deletado
#
#  Como funciona o TTS (Text-to-Speech):
#    1. edge-tts gera um arquivo .mp3 com a voz
#    2. pygame toca o áudio
#    3. o arquivo temporário é deletado
# ============================================================

import os
import asyncio
import tempfile
import threading

import numpy as np
import sounddevice as sd
import scipy.io.wavfile as wavfile
from dotenv import load_dotenv

load_dotenv()

# ── Configurações ─────────────────────────────────────────

# Tamanho do modelo Whisper:
# "tiny"   → rapidíssimo, menos preciso (~39MB)
# "base"   → rápido, ok para português (~74MB)
# "small"  → bom equilíbrio — RECOMENDADO (~244MB)
# "medium" → mais preciso, mais lento (~769MB)
WHISPER_TAMANHO = os.getenv("WHISPER_MODEL", "small")

# Taxa de amostragem do microfone (16000 Hz é o padrão do Whisper)
TAXA_AMOSTRAGEM = 16000

# Duração padrão da gravação em segundos
# (o usuário fala por esse tempo quando pressiona o botão)
DURACAO_GRAVACAO = int(os.getenv("VOZ_DURACAO_GRAVACAO", "5"))

# Voz do edge-tts para português brasileiro
# Outras opções: "pt-BR-AntonioNeural" (masculina)
VOZ_EDGE = os.getenv("EDGE_VOICE", "pt-BR-FranciscaNeural")

# Configuração do ElevenLabs (se SOFOS_TTS_PROVIDER=elevenlabs)
ELEVENLABS_KEY     = os.getenv("SOFOS_ELEVENLABS_API_KEY", "")
TTS_PROVIDER       = os.getenv("SOFOS_TTS_PROVIDER", "edge")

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
        print(f"  → Carregando Whisper '{WHISPER_TAMANHO}' (primeira vez demora um pouco)...")
        _modelo_whisper = WhisperModel(
            WHISPER_TAMANHO,
            device="cpu",        # usa CPU (sem precisar de GPU)
            compute_type="int8"  # int8 é mais rápido e usa menos memória
        )
        print("  ✓ Whisper carregado e pronto!")

    return _modelo_whisper


# ── Funções de entrada (STT) ──────────────────────────────

def gravar_audio(segundos: int = None) -> np.ndarray:
    """
    Grava áudio do microfone por um tempo determinado.

    Parâmetros:
        segundos → duração da gravação (usa DURACAO_GRAVACAO se None)

    Retorna:
        Array numpy com os dados de áudio
    """
    dur = segundos or DURACAO_GRAVACAO
    print(f"  🎤 Gravando por {dur} segundos... (fale agora!)")

    # sd.rec grava o áudio do microfone
    # int(dur * TAXA_AMOSTRAGEM) = número total de amostras
    audio = sd.rec(
        int(dur * TAXA_AMOSTRAGEM),
        samplerate=TAXA_AMOSTRAGEM,
        channels=1,       # mono (1 canal é suficiente)
        dtype="float32"   # formato float32 para o Whisper
    )
    sd.wait()  # aguarda terminar de gravar

    print("  ✓ Gravação concluída!")
    return audio.flatten()  # transforma de [[val]] para [val]


def transcrever(audio: np.ndarray) -> str:
    """
    Converte áudio (numpy array) em texto usando Whisper.

    Parâmetros:
        audio → array de áudio gravado pelo gravar_audio()

    Retorna:
        Texto transcrito como string
    """
    modelo = _obter_modelo()

    # Salva o áudio em um arquivo .wav temporário
    # (o Whisper precisa de um arquivo, não aceita array direto)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        nome_arquivo = f.name
        # Converte float32 (-1.0 a 1.0) para int16 (-32768 a 32767)
        audio_int16 = (audio * 32768).astype(np.int16)
        wavfile.write(f.name, TAXA_AMOSTRAGEM, audio_int16)

    try:
        # Transcreve! language="pt" força português
        segmentos, _ = modelo.transcribe(nome_arquivo, language="pt")
        texto = " ".join(s.text for s in segmentos).strip()
    finally:
        # Sempre deleta o arquivo temporário
        os.unlink(nome_arquivo)

    print(f"  ✓ Você disse: '{texto}'")
    return texto


def ouvir(segundos: int = None) -> str:
    """
    Função principal: grava e transcreve em uma chamada só.

    Uso:
        texto = ouvir()         # grava por DURACAO_GRAVACAO segundos
        texto = ouvir(10)       # grava por 10 segundos
    """
    audio = gravar_audio(segundos)
    return transcrever(audio)


# ── Funções de saída (TTS) ────────────────────────────────

def falar(texto: str):
    """
    Faz o Sofos falar o texto em voz alta.

    Usa ElevenLabs se configurado, senão usa edge-tts (gratuito).
    Roda em thread separada pra não travar a interface.
    """
    if TTS_PROVIDER == "elevenlabs" and ELEVENLABS_KEY:
        threading.Thread(target=_falar_elevenlabs, args=(texto,), daemon=True).start()
    else:
        threading.Thread(target=_falar_edge, args=(texto,), daemon=True).start()


def _falar_edge(texto: str):
    """
    Síntese de voz usando edge-tts (voz neural Microsoft, qualidade boa).
    Toca o áudio com playsound3 (funciona no Python 3.14, sem pygame).
    """
    import asyncio
    import edge_tts
    from playsound import playsound

    async def _gerar():
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
            nome = f.name
        comunicador = edge_tts.Communicate(texto, VOZ_EDGE)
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


def _falar_elevenlabs(texto: str):
    """
    Síntese de voz usando ElevenLabs (qualidade premium).
    Requer SOFOS_ELEVENLABS_API_KEY no .env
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
        print(f"  ✗ ElevenLabs falhou ({e}), usando edge-tts...")
        _falar_edge(texto)


# ── Teste direto ──────────────────────────────────────────
# python voz.py

if __name__ == "__main__":
    print("=" * 50)
    print("  Teste de voz — Sofos")
    print("=" * 50)
    print()

    print("Testando TTS (saída de voz)...")
    falar("Olá! Eu sou o Sofos. Estou funcionando perfeitamente.")
    import time
    time.sleep(4)  # aguarda a voz terminar

    print()
    print("Testando STT (entrada de voz)...")
    texto = ouvir(5)
    print(f"Você disse: {texto}")
