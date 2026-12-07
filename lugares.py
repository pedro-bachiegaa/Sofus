"""Lembretes de lugar — "quando eu estiver perto do mercado, me lembre de
comprar leite".

O lugar é procurado nesta ordem: "casa" (SOFOS_CASA_LAT/LON), um lugar que
o Pedro salvou ("salva esse lugar como mercado") e, por fim, o
OpenStreetMap perto de onde ele está — aí vale QUALQUER resultado ("uma
farmácia" dispara em qualquer farmácia por perto). O servidor principal
confere a cada minuto (relogio.py) e avisa uma vez só.

Tudo por regra, sem LLM.
"""

import json
import re
import time

import requests

import localizacao
import onibus
from db import get_connection, save_message

RAIO = 250  # metros
INTERVALO_ICLOUD = 2 * 60
_CAIXA = 0.05  # graus em volta do ponto de referência na busca (~5 km)
_NOMINATIM = "https://nominatim.openstreetmap.org/"
_AGENTE = {"User-Agent": "Sofos-assistente-pessoal"}

_GATILHO = (
    r"(?:quando|assim\s+que|se)\s+(?:eu\s+)?(?:"
    r"(?:estiver|tiver|t[oô]|chegar|passar)\s+(?:bem\s+)?(?:perto|pr[oó]ximo)\s+(?:de\s+|do\s+|da\s+|ao?\s+|à\s+)?"
    r"|passar\s+(?:pel[oa]\s+|n[oa]\s+|em\s+))"
)
_LEMBRA = r"(?:me\s+)?(?:lembr[ae]r?|avis[ae]r?)(?:\s+me)?\s+(?:de\s+|que\s+|pra\s+|para\s+)?"
_ANTES = re.compile(_GATILHO + r"(?P<lugar>.+?)\s*[,;]?\s+" + _LEMBRA + r"(?P<coisa>.+)", re.IGNORECASE)
_DEPOIS = re.compile(r"\b" + _LEMBRA + r"(?P<coisa>.+?)\s*[,;]?\s+" + _GATILHO + r"(?P<lugar>.+)", re.IGNORECASE)
_SALVAR = re.compile(r"\b(?:salva|guarda|marca|grava)r?\s+(?:esse|este)\s+(?:lugar|local)\s+como\s+(?P<nome>.+)",
                     re.IGNORECASE)
_LISTAR = re.compile(r"\b(?:quais|lista|mostra|que)\b.*\blembretes?\s+de\s+(?:lugar|local)", re.IGNORECASE)
_CANCELAR = re.compile(r"\b(?:cancela|apaga|tira|remove)r?\b.*\blembretes?\s+de\s+(?:lugar|localiza[cç][aã]o|local)"
                       r"(?:\s+(?:d[oea]\s+)?(?P<qual>.+))?", re.IGNORECASE)
_ONDE = re.compile(r"\bonde\s+(?:é\s+que\s+)?(?:eu\s+)?(?:estou|t[oô])\b", re.IGNORECASE)
_ARTIGO = re.compile(r"^(?:(?:o|a|os|as|um|uma|de|do|da)\s+)+", re.IGNORECASE)


def _conn():
    conn = get_connection()
    conn.execute("CREATE TABLE IF NOT EXISTS lugares (nome TEXT PRIMARY KEY, lat REAL, lon REAL)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS lembretes_lugar (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "lugar TEXT, coisa TEXT, pontos TEXT, criado_em REAL, feito_em REAL)"
    )
    return conn


def _limpar(texto: str) -> str:
    return _ARTIGO.sub("", texto.strip(" .,!?;:"))


def pedido(texto: str) -> tuple[str, str] | None:
    """(lugar, coisa) se a frase pede um lembrete de lugar."""
    m = _ANTES.search(texto) or _DEPOIS.search(texto)
    if m is None:
        return None
    lugar, coisa = _limpar(m["lugar"]), m["coisa"].strip(" .,!?;:")
    return (lugar, coisa) if lugar and coisa else None


def eh_assunto(texto: str) -> bool:
    return pedido(texto) is not None or any(r.search(texto) for r in (_SALVAR, _LISTAR, _CANCELAR, _ONDE))


def buscar_osm(nome: str, referencia: tuple[float, float]) -> list[tuple[float, float]]:
    lat, lon = referencia
    resposta = requests.get(
        _NOMINATIM + "search",
        params={"q": nome, "format": "json", "limit": 10, "bounded": 1,
                "viewbox": f"{lon - _CAIXA},{lat + _CAIXA},{lon + _CAIXA},{lat - _CAIXA}"},
        headers=_AGENTE, timeout=10,
    )
    resposta.raise_for_status()
    return [(float(r["lat"]), float(r["lon"])) for r in resposta.json()]


def _pontos_do_lugar(nome: str, referencia: tuple[float, float] | None) -> list[tuple[float, float]]:
    if nome.lower() in ("casa", "minha casa"):
        casa = onibus._casa()
        return [casa] if casa else []
    conn = _conn()
    salvo = conn.execute("SELECT lat, lon FROM lugares WHERE nome = ?", (nome.lower(),)).fetchone()
    conn.close()
    if salvo:
        return [(salvo["lat"], salvo["lon"])]
    return buscar_osm(nome, referencia) if referencia else []


def criar(lugar: str, coisa: str, referencia: tuple[float, float] | None) -> str:
    try:
        pontos = _pontos_do_lugar(lugar, referencia or onibus._casa())
    except requests.RequestException:
        return "Não consegui procurar esse lugar no mapa agora. Tenta de novo daqui a pouco."
    if not pontos:
        return (f"Não achei \"{lugar}\" no mapa por perto. Quando estiver lá, diga "
                f"\"salva esse lugar como {lugar}\" e depois peça o lembrete de novo.")
    conn = _conn()
    conn.execute("INSERT INTO lembretes_lugar (lugar, coisa, pontos, criado_em) VALUES (?, ?, ?, ?)",
                 (lugar, coisa, json.dumps(pontos), time.time()))
    conn.commit()
    conn.close()
    resposta = f"Combinado: quando você estiver perto de {lugar}, eu lembro de {coisa}."
    if len(pontos) > 1:
        resposta += f" Achei {len(pontos)} no mapa, vale qualquer um."
    if not localizacao.icloud_configurado():
        resposta += " Ainda sem o iCloud, só sei onde você está quando o celular me manda."
    return resposta


def _ativos() -> list[dict]:
    conn = _conn()
    linhas = conn.execute("SELECT * FROM lembretes_lugar WHERE feito_em IS NULL ORDER BY id").fetchall()
    conn.close()
    return [dict(l) for l in linhas]


def _marcar_feito(ids: list[int]) -> None:
    conn = _conn()
    conn.executemany("UPDATE lembretes_lugar SET feito_em = ? WHERE id = ?", [(time.time(), i) for i in ids])
    conn.commit()
    conn.close()


def responder(texto: str, lat: float | None = None, lon: float | None = None) -> str | None:
    """Entrada do chat/widget. None se a frase não é sobre lugar."""
    if not eh_assunto(texto):
        return None
    if lat is not None and lon is not None:
        localizacao.registrar(lat, lon)

    def aqui() -> tuple[float, float] | None:
        if lat is not None and lon is not None:
            return lat, lon
        atual = localizacao.ultima()
        if atual is None and localizacao.atualizar_pelo_icloud():
            atual = localizacao.ultima()
        return atual

    cancelamento = _CANCELAR.search(texto)
    if cancelamento:
        qual = _limpar(cancelamento["qual"] or "").lower()
        ids = [l["id"] for l in _ativos() if qual in l["lugar"].lower()]
        _marcar_feito(ids)
        return f"Cancelei {len(ids)} lembrete(s) de lugar." if ids else "Não achei lembrete de lugar pra cancelar."
    if _LISTAR.search(texto):
        ativos = _ativos()
        if not ativos:
            return "Você não tem nenhum lembrete de lugar."
        return "Lembretes de lugar: " + "; ".join(f"{l['coisa']} (perto de {l['lugar']})" for l in ativos) + "."

    novo = pedido(texto)
    if novo:
        return criar(*novo, aqui())

    posicao = aqui()
    if posicao is None:
        return "Não sei onde você está agora: não recebi a localização do seu celular."
    salvar = _SALVAR.search(texto)
    if salvar:
        nome = _limpar(salvar["nome"])
        conn = _conn()
        conn.execute("INSERT OR REPLACE INTO lugares (nome, lat, lon) VALUES (?, ?, ?)", (nome.lower(), *posicao))
        conn.commit()
        conn.close()
        return f"Salvei esse lugar como {nome}."
    try:
        resposta = requests.get(_NOMINATIM + "reverse",
                                params={"lat": posicao[0], "lon": posicao[1], "format": "json", "zoom": 17},
                                headers=_AGENTE, timeout=10)
        resposta.raise_for_status()
        endereco = resposta.json()["display_name"]
    except (requests.RequestException, KeyError, ValueError):
        return "Sei sua posição, mas não consegui descobrir o endereço agora."
    return f"Você está perto de: {', '.join(endereco.split(', ')[:3])}."


def _notificar(texto: str) -> None:
    save_message("assistant", texto)
    try:
        from push import enviar_push  # import tardio: pywebpush só existe onde o servidor roda
        enviar_push("📍 Lembrete de lugar", texto[:180])
    except Exception as e:
        print(f"[lugares] push falhou: {e}")


_ultima_consulta_icloud = 0.0


def checar() -> None:
    """Chamado pelo relogio.py. Sem lembrete ativo, nem consulta o iCloud."""
    global _ultima_consulta_icloud
    # criado_em no futuro = lembrete agendado, ainda não vale.
    ativos = [l for l in _ativos() if l["criado_em"] <= time.time()]
    if not ativos:
        return
    if time.time() - _ultima_consulta_icloud >= INTERVALO_ICLOUD:
        _ultima_consulta_icloud = time.time()
        localizacao.atualizar_pelo_icloud()
    posicao = localizacao.ultima()
    if posicao is None:
        return
    for l in ativos:
        # Ponto é [lat, lon] ou [lat, lon, raio] (lugar colado em casa pede raio menor).
        if any(onibus.distancia_metros(*posicao, *p[:2]) <= (p[2] if len(p) > 2 else RAIO)
               for p in json.loads(l["pontos"])):
            _marcar_feito([l["id"]])
            _notificar(f"📍 Você está perto de {l['lugar']}: lembre de {l['coisa']}.")
