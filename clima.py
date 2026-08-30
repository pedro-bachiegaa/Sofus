"""Previsão do tempo — Open-Meteo (https://open-meteo.com), API gratuita
e sem chave. Geocodifica a cidade uma vez (cacheada em memória, não muda
durante a execução) e consulta a previsão do dia — usado tanto por
pergunta direta ("vai chover hoje") quanto pelo resumo do dia (resumo.py).
"""

import re

import requests

from config import SOFOS_CLIMA_CIDADE

_coords_cache: tuple[float, float] | None = None

_CODIGOS_TEMPO = {
    0: "céu limpo", 1: "poucas nuvens", 2: "parcialmente nublado", 3: "nublado",
    45: "neblina", 48: "neblina com geada",
    51: "garoa fraca", 53: "garoa", 55: "garoa forte",
    56: "garoa congelante", 57: "garoa congelante forte",
    61: "chuva fraca", 63: "chuva", 65: "chuva forte",
    66: "chuva congelante fraca", 67: "chuva congelante forte",
    71: "neve fraca", 73: "neve", 75: "neve forte", 77: "granizo fino",
    80: "pancada de chuva fraca", 81: "pancada de chuva", 82: "pancada de chuva forte",
    85: "pancada de neve fraca", 86: "pancada de neve forte",
    95: "trovoada", 96: "trovoada com granizo fraco", 99: "trovoada com granizo forte",
}


def _descricao_tempo(codigo: int) -> str:
    return _CODIGOS_TEMPO.get(codigo, "tempo indefinido")


def _coordenadas() -> tuple[float, float]:
    global _coords_cache
    if _coords_cache is None:
        resp = requests.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": SOFOS_CLIMA_CIDADE, "count": 1, "language": "pt", "format": "json"},
            timeout=10,
        )
        resp.raise_for_status()
        resultados = resp.json().get("results")
        if not resultados:
            raise RuntimeError(f"não achei a cidade '{SOFOS_CLIMA_CIDADE}' no geocoder")
        r = resultados[0]
        _coords_cache = (r["latitude"], r["longitude"])
    return _coords_cache


def previsao_hoje() -> dict | None:
    try:
        lat, lon = _coordenadas()
        resp = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "timezone": "America/Sao_Paulo",
                "forecast_days": 1,
            },
            timeout=10,
        )
        resp.raise_for_status()
        dados = resp.json()["daily"]
        return {
            "codigo": dados["weather_code"][0],
            "max": dados["temperature_2m_max"][0],
            "min": dados["temperature_2m_min"][0],
            "chuva_pct": dados["precipitation_probability_max"][0],
        }
    except Exception:
        return None


def previsao_tempo_frase() -> str | None:
    """None se a consulta falhar (sem internet, API fora do ar) — quem
    chama decide o que fazer (resumo.py só omite a frase, o resolver
    direto avisa que não conseguiu)."""
    p = previsao_hoje()
    if p is None:
        return None
    descricao = _descricao_tempo(p["codigo"])
    frase = f"Hoje em {SOFOS_CLIMA_CIDADE}: {descricao}, entre {p['min']:.0f}°C e {p['max']:.0f}°C"
    if p["chuva_pct"] >= 30:
        frase += f", {p['chuva_pct']:.0f}% de chance de chuva — leva guarda-chuva."
    else:
        frase += "."
    return frase


def resolver_previsao_tempo() -> str:
    frase = previsao_tempo_frase()
    if frase is None:
        return "Não consegui consultar a previsão do tempo agora."
    return frase


# "tempo" sozinho é palavra genérica demais ("há quanto tempo", "não
# tenho tempo") — exige um marcador mais específico de clima/chuva.
_PALAVRA_CLIMA = re.compile(
    r"\bclima\b|\bprevis[aã]o\s+d[oa]\s+tempo\b|\bvai\s+chover\b|\bt[áa]\s+chovendo\b|"
    r"\bchance\s+de\s+chuva\b|\btemperatura\s+(hoje|agora|l[áa]\s+fora)\b|"
    r"\bfrio\s+hoje\b|\bcalor\s+hoje\b|\bguarda-chuva\b",
    re.IGNORECASE,
)


def eh_pedido_de_previsao_tempo(texto: str) -> bool:
    return bool(_PALAVRA_CLIMA.search(texto))
