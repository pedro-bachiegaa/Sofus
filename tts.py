import asyncio

import edge_tts
import requests

from config import ELEVENLABS_API_KEY, ELEVENLABS_VOICE_ID, TTS_PROVIDER, TTS_VOICE

ELEVENLABS_URL_TEMPLATE = "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"


def _rate_to_edge_format(rate: float) -> str:
    """Converts a playback-speed multiplier (1.0 = normal, matching the
    frontend's CONFIG.voice.rate) into edge-tts's percentage-offset string
    (e.g. 1.15 -> "+15%")."""
    percent = round((rate - 1.0) * 100)
    sign = "+" if percent >= 0 else ""
    return f"{sign}{percent}%"


async def _synthesize_edge(text: str, rate: float, voice: str) -> bytes:
    """Microsoft Edge's free neural voices (the same engine behind Edge's
    "Read aloud") — no API key, much more natural than the browser's
    built-in speechSynthesis voices."""
    communicate = edge_tts.Communicate(text, voice, rate=_rate_to_edge_format(rate))
    chunks = [chunk["data"] async for chunk in communicate.stream() if chunk["type"] == "audio"]
    return b"".join(chunks)


def _synthesize_elevenlabs_sync(text: str) -> bytes:
    response = requests.post(
        ELEVENLABS_URL_TEMPLATE.format(voice_id=ELEVENLABS_VOICE_ID),
        headers={
            "xi-api-key": ELEVENLABS_API_KEY,
            "Content-Type": "application/json",
        },
        json={
            "text": text,
            # Multilingual model — the default English-only model would
            # mangle Portuguese.
            "model_id": "eleven_multilingual_v2",
            "voice_settings": {"stability": 0.5, "similarity_boost": 0.75},
        },
        timeout=30,
    )
    response.raise_for_status()
    return response.content


async def _synthesize_elevenlabs(text: str) -> bytes:
    """ElevenLabs' paid API — noticeably more natural than edge-tts, at a
    per-character cost. Note: no playback-speed control here (ElevenLabs'
    voice_settings has no documented rate/speed knob for this endpoint),
    unlike the edge-tts path.
    """
    # requests is synchronous; run it off the event loop thread so this
    # doesn't block other requests (e.g. /api/chat) while it's in flight.
    return await asyncio.to_thread(_synthesize_elevenlabs_sync, text)


async def _synthesize_piper(text: str, rate: float) -> bytes:
    """Piper roda em CPU e é bloqueante (sem versão async própria) — via
    asyncio.to_thread pelo mesmo motivo do ElevenLabs acima: não travar
    outras requisições enquanto sintetiza. Import de voz.py fica aqui
    dentro (não no topo do arquivo) só por clareza — quem não usa Piper
    nunca paga o custo de carregar esse módulo mais pesado."""
    import voz

    return await asyncio.to_thread(voz.sintetizar_piper_bytes, text, rate)


async def synthesize_speech(text: str, rate: float = 1.0, voice: str = TTS_VOICE) -> bytes:
    if TTS_PROVIDER == "elevenlabs" and ELEVENLABS_API_KEY:
        return await _synthesize_elevenlabs(text)
    if TTS_PROVIDER == "piper":
        try:
            return await _synthesize_piper(text, rate)
        except FileNotFoundError:
            pass  # modelo Piper não baixado nessa máquina — cai pro edge-tts
    return await _synthesize_edge(text, rate, voice)
