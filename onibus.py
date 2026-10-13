"""Ônibus em tempo real — "quanto falta pro Circular 4?" — pelo Moovit.

Funciona pra QUALQUER linha e em qualquer lugar: quem chama passa a
localização do Pedro (lat/lon), o módulo acha os pontos perto, fica só com
os que atendem a linha pedida e escolhe o melhor considerando a caminhada
até o ponto e quando o ônibus passa. Ver docs/ideias_servidor.md.

De onde vêm os dados: a API interna do app do Moovit (descoberta com
mitmproxy em 13/10/2026 — o Cittamobi cifra o conteúdo, o Moovit não). Não
é oficial: pode quebrar se o Moovit mudar o app. Fala Thrift binário, sem
schema público, por isso os campos aqui são números (ex: campo 3 = horário).
As chaves (api_key/user_key da instalação do Pedro) ficam em
secrets/moovit.json, fora do git. Exemplos reais de cada resposta em
tests/fixtures/moovit/; scripts/thrift_dump.py mostra qualquer resposta
nova de forma legível.

Pedidos usados (metroAreaId 242 = Grande São Paulo):
- V4/MetroInfo/MetroRevisionNumber → revisão dos dados (vai nas URLs abaixo)
- V4/StopMapItems?x=&y= → ids dos pontos num quadrado de 0,01° do mapa
- V5/Entities/EntitiesPage tipo 3 → pontos (nome, lat/lon, linhas), de 100
  em 100 ids; tipo 4 → linhas (C4) com os sentidos (1517581 = → Largo do
  Taboão, 1517582 = → Jd. Saint Moritz)
- V4/StopsArrivals → próximas passagens de cada linha num ponto

Como sempre no Sofos: distância, caminhada e minutos são calculados aqui
em código, nunca pela IA.
"""

import json
import math
import os
import re
import shutil
import struct
import threading
import time
import unicodedata
from pathlib import Path

import requests

from config import BASE_DIR

METRO_AREA = 242  # Grande São Paulo no Moovit
_SEGREDO = BASE_DIR / "secrets" / "moovit.json"
_CACHE_DIR = BASE_DIR / "data" / "moovit"
_URL_APP = "https://app5.moovitapp.com/services-app/services/"
_URL_CDN = "https://app4cdn.moovitapp.com/services-app/services/"

RAIO_METROS = 800
_VELOCIDADE_A_PE = 75  # metros por minuto (~4,5 km/h)
_FATOR_RUAS = 1.3  # linha reta → caminho real pelas ruas
_VALIDADE_CHEGADAS = 20  # segundos — o próprio app consulta de 20 em 20
_VALIDADE_REVISAO = 6 * 3600


# ---------------------------------------------------------------------------
# Thrift binário (só o necessário)
# ---------------------------------------------------------------------------

_BOOL, _BYTE, _DOUBLE, _I16, _I32, _I64, _STRING, _STRUCT, _MAP, _SET, _LIST = (
    2, 3, 4, 6, 8, 10, 11, 12, 13, 14, 15,
)


def decodificar(dados: bytes) -> dict:
    """Thrift binário → dict {número do campo: valor}, sem schema."""
    valor, _ = _ler_struct(dados, 0)
    return valor


def _ler_struct(b: bytes, i: int) -> tuple[dict, int]:
    campos = {}
    while True:
        tipo = b[i]
        i += 1
        if tipo == 0:
            return campos, i
        fid = struct.unpack_from(">h", b, i)[0]
        campos[fid], i = _ler(b, i + 2, tipo)


def _ler(b: bytes, i: int, tipo: int):
    if tipo in (_BOOL, _BYTE):
        v = b[i] if tipo == _BYTE else b[i] != 0
        return v, i + 1
    if tipo == _DOUBLE:
        return struct.unpack_from(">d", b, i)[0], i + 8
    if tipo == _I16:
        return struct.unpack_from(">h", b, i)[0], i + 2
    if tipo == _I32:
        return struct.unpack_from(">i", b, i)[0], i + 4
    if tipo == _I64:
        return struct.unpack_from(">q", b, i)[0], i + 8
    if tipo == _STRING:
        n = struct.unpack_from(">i", b, i)[0]
        return b[i + 4 : i + 4 + n].decode("utf-8", "replace"), i + 4 + n
    if tipo == _STRUCT:
        return _ler_struct(b, i)
    if tipo in (_LIST, _SET):
        tipo_item, n = b[i], struct.unpack_from(">i", b, i + 1)[0]
        i += 5
        itens = []
        for _ in range(n):
            v, i = _ler(b, i, tipo_item)
            itens.append(v)
        return itens, i
    if tipo == _MAP:
        tk, tv, n = b[i], b[i + 1], struct.unpack_from(">i", b, i + 2)[0]
        i += 6
        mapa = {}
        for _ in range(n):
            k, i = _ler(b, i, tk)
            mapa[k], i = _ler(b, i, tv)
        return mapa, i
    raise ValueError(f"tipo Thrift desconhecido {tipo} na posição {i}")


def codificar(campos: list[tuple]) -> bytes:
    """[(campo, tipo, valor), ...] → Thrift binário. Struct = outra lista de
    campos; lista = (tipo dos itens, [itens])."""
    saida = bytearray()
    for fid, tipo, valor in campos:
        saida += struct.pack(">bh", tipo, fid)
        saida += _escrever(tipo, valor)
    return bytes(saida + b"\x00")


def _escrever(tipo: int, valor) -> bytes:
    if tipo == _BOOL:
        return b"\x01" if valor else b"\x00"
    if tipo == _I32:
        return struct.pack(">i", valor)
    if tipo == _I64:
        return struct.pack(">q", valor)
    if tipo == _STRING:
        b = valor.encode("utf-8")
        return struct.pack(">i", len(b)) + b
    if tipo == _STRUCT:
        return codificar(valor)
    if tipo == _LIST:
        tipo_item, itens = valor
        return struct.pack(">bi", tipo_item, len(itens)) + b"".join(
            _escrever(tipo_item, v) for v in itens
        )
    raise ValueError(f"tipo Thrift não suportado na escrita: {tipo}")


def pedido_chegadas_pontos(ids_pontos: list[int]) -> bytes:
    """Corpo do V4/StopsArrivals, igual ao que o app manda."""
    return codificar([
        (1, _LIST, (_I32, list(ids_pontos))),
        (2, _STRUCT, [(2, _BOOL, True), (4, _BOOL, True), (6, _BOOL, False)]),
    ])


# ---------------------------------------------------------------------------
# Leitura das respostas
# ---------------------------------------------------------------------------

def ler_chegadas(resposta: dict) -> dict[int, list[dict]]:
    """Resposta do StopsArrivals (um ponto) → {id da linha: [chegadas]}.
    Cada chegada: {"quando": epoch em segundos, "tempo_real": bool}.

    Campo 3 é o horário da TABELA naquele ponto. Quando o ônibus está com
    GPS ligado vêm também o campo 4 (previsão de verdade — pode estar bem
    longe da tabela, ex: tabela 10:17, previsão 10:42) e o 11 (posição do
    ônibus e id do veículo)."""
    linhas = {}
    for linha in resposta.get(3, []):
        chegadas = []
        for c in linha.get(2, []):
            quando = c.get(4) or c.get(3)
            if not quando:
                continue
            chegadas.append({"quando": quando / 1000, "tempo_real": 4 in c,
                             "itinerario": c.get(1), "viagem": c.get(2)})
        linhas[linha[1]] = sorted(chegadas, key=lambda c: c["quando"])
    return linhas


def ler_ids_pontos_do_quadrado(resposta: dict) -> list[int]:
    """Resposta do V4/StopMapItems → ids dos pontos daquele quadrado."""
    return [p[1] for grupo in resposta.get(1, []) for p in grupo.get(2, [])]


def ler_pontos(resposta: dict) -> dict[int, dict]:
    """Página de EntitiesPage tipo 3 → {id: {nome, lat, lon, linhas}}."""
    pontos = {}
    for item in resposta.get(1, []):
        p = item.get(1, {}).get(5)
        if not p:
            continue
        pontos[p[1]] = {
            "nome": p.get(2, ""),
            "lat": p[3][1] / 1e6,
            "lon": p[3][2] / 1e6,
            "linhas": [lid for bloco in p.get(6, []) for lid in bloco.get(2, [])],
        }
    return pontos


def ler_linhas(resposta: dict) -> dict[int, dict]:
    """Página de EntitiesPage tipo 4 → {id do sentido: {nome, descricao,
    sentido}}. Ex: 1517581 → C4 "Jardim Saint Moritz - Largo do Taboão",
    sentido "Largo do Taboão (via BR-116)"."""
    linhas = {}
    for item in resposta.get(1, []):
        g = item.get(1, {}).get(8)
        if not g:
            continue
        for sentido in g.get(6, []):
            linhas[sentido[1]] = {
                "nome": g.get(2, ""),
                "descricao": g.get(8, ""),
                "sentido": sentido.get(3, ""),
            }
    return linhas


def ler_itinerarios(resposta: dict) -> dict[int, list[int]]:
    """Página de EntitiesPage tipo 13 → {id do itinerário: [ids dos pontos
    em ordem]}. O id do itinerário vem em cada chegada (campo 1)."""
    itinerarios = {}
    for item in resposta.get(1, []):
        it = item.get(1, {}).get(9)
        if it:
            itinerarios[it[1]] = list(it.get(2, []))
    return itinerarios


# ---------------------------------------------------------------------------
# Rede (com cache)
# ---------------------------------------------------------------------------

_trava = threading.Lock()
_revisao = {"valor": None, "em": 0.0}
_chegadas_cache: dict[int, tuple[float, dict]] = {}


class MoovitIndisponivel(Exception):
    pass


def _cabecalhos() -> dict:
    try:
        h = dict(json.loads(_SEGREDO.read_text(encoding="utf-8"))["headers"])
    except (OSError, KeyError, ValueError) as e:
        raise MoovitIndisponivel(f"sem secrets/moovit.json válido ({e})") from e
    h.update({"content-type": "application/octet", "accept": "application/octet"})
    return h


def _pedir(metodo: str, url: str, **kw) -> requests.Response:
    try:
        r = requests.request(metodo, url, headers=_cabecalhos(), timeout=10, **kw)
    except requests.RequestException as e:
        raise MoovitIndisponivel(str(e)) from e
    if r.status_code != 200:
        raise MoovitIndisponivel(f"{url.split('services/')[-1]} → HTTP {r.status_code}")
    rev = r.headers.get("metro-revision-number")
    if rev:
        _revisao.update(valor=int(rev), em=time.time())
    return r


def _revisao_atual() -> int:
    if _revisao["valor"] and time.time() - _revisao["em"] < _VALIDADE_REVISAO:
        return _revisao["valor"]
    r = _pedir("GET", _URL_CDN + "V4/MetroInfo/MetroRevisionNumber",
               params={"protocolVersionId": 1, "metroId": METRO_AREA})
    rev = decodificar(r.content).get(1)
    if not rev:
        raise MoovitIndisponivel("Moovit não informou a revisão dos dados")
    _revisao.update(valor=rev, em=time.time())
    return rev


def _cache_disco(nome: str, buscar) -> dict:
    """Pontos/linhas/quadrados mudam só quando muda a revisão do Moovit —
    guarda em data/moovit/<revisão>/ pra não baixar de novo."""
    caminho = _CACHE_DIR / str(_revisao_atual()) / f"{nome}.json"
    try:
        return {int(k): v for k, v in json.loads(caminho.read_text(encoding="utf-8")).items()}
    except (OSError, ValueError):
        pass
    dados = buscar()
    if not caminho.parent.exists() and _CACHE_DIR.exists():
        for velha in _CACHE_DIR.iterdir():  # revisão nova: o resto não serve mais
            shutil.rmtree(velha, ignore_errors=True)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
    return dados


def _pagina_entidades(tipo: int, inicio: int) -> dict:
    r = _pedir("GET", _URL_CDN + "V5/Entities/EntitiesPage", params={
        "entities_count": 100, "entity_type": tipo, "from_entity_id": inicio,
        "metro_area_id": METRO_AREA, "metro_revision": _revisao_atual(),
        "protocol_version": 1, "resolve_references": "false",
    })
    return decodificar(r.content)


def _quadrado(x: int, y: int) -> list[int]:
    def buscar():
        r = _pedir("GET", _URL_CDN + "V4/StopMapItems", params={
            "metroAreaId": METRO_AREA, "metroRevisionNumber": _revisao_atual(),
            "protocolVersionId": 1, "x": x, "y": y,
        })
        return {0: ler_ids_pontos_do_quadrado(decodificar(r.content))}
    return _cache_disco(f"quadrado_{x}_{y}", buscar)[0]


def _dados_pontos(ids: list[int]) -> dict[int, dict]:
    pontos = {}
    for inicio in sorted({i // 100 * 100 for i in ids}):
        pontos.update(_cache_disco(f"pontos_{inicio}", lambda: ler_pontos(_pagina_entidades(3, inicio))))
    return {i: pontos[i] for i in ids if i in pontos}


def _dados_linhas(ids: list[int]) -> dict[int, dict]:
    linhas = {}
    for inicio in sorted({i // 100 * 100 for i in ids}):
        linhas.update(_cache_disco(f"linhas_{inicio}", lambda: ler_linhas(_pagina_entidades(4, inicio))))
    return {i: linhas[i] for i in ids if i in linhas}


def _itinerario(id_itinerario: int) -> list[int]:
    inicio = id_itinerario // 100 * 100
    pagina = _cache_disco(f"itinerarios_{inicio}", lambda: ler_itinerarios(_pagina_entidades(13, inicio)))
    return pagina.get(id_itinerario, [])


def _chegadas(id_ponto: int) -> dict[int, list[dict]]:
    agora = time.time()
    em_cache = _chegadas_cache.get(id_ponto)
    if em_cache and agora - em_cache[0] < _VALIDADE_CHEGADAS:
        return em_cache[1]
    r = _pedir("POST", _URL_APP + "V4/StopsArrivals", data=pedido_chegadas_pontos([id_ponto]))
    chegadas = ler_chegadas(decodificar(r.content))
    _chegadas_cache[id_ponto] = (agora, chegadas)
    return chegadas


# ---------------------------------------------------------------------------
# Geografia e escolha do ponto
# ---------------------------------------------------------------------------

def distancia_metros(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def minutos_a_pe(metros: float) -> int:
    return max(1, math.ceil(metros * _FATOR_RUAS / _VELOCIDADE_A_PE))


def quadrados_em_volta(lat: float, lon: float, raio: float = RAIO_METROS) -> list[tuple[int, int]]:
    """Quadrados do mapa do Moovit (0,01° de lado: x = lon×100, y = lat×100,
    arredondados pra baixo) que cobrem o círculo do raio em volta do ponto."""
    dlat = raio / 111_320
    dlon = raio / (111_320 * math.cos(math.radians(lat)))
    xs = range(math.floor((lon - dlon) * 100), math.floor((lon + dlon) * 100) + 1)
    ys = range(math.floor((lat - dlat) * 100), math.floor((lat + dlat) * 100) + 1)
    return [(x, y) for x in xs for y in ys]


def _normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFD", texto.lower())
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", texto)).strip()


def nome_bate(pedido: str, linha: dict) -> bool:
    """"circular 4" / "c4" / "C4" batem com a linha C4; um trecho de duas
    palavras ou mais do nome comprido ("saint moritz") também bate — uma
    palavra só ("taboão") pegaria dezenas de linhas."""
    p = _normalizar(pedido)
    p_curto = re.sub(r"^circular\s*", "c", p).replace(" ", "")
    nome = _normalizar(linha["nome"]).replace(" ", "")
    if p_curto == nome or p.replace(" ", "") == nome:
        return True
    return " " in p and p in _normalizar(linha["descricao"])


def escolher(pontos: dict[int, dict], chegadas_por_ponto: dict[int, dict],
             linhas: dict[int, dict], lat: float, lon: float, agora: float) -> list[dict]:
    """Por sentido da linha, o ponto onde dá pra pegar o ônibus mais cedo
    (chegando lá a pé antes dele); empate fica com a menor caminhada."""
    melhores: dict[int, dict] = {}
    for id_ponto, ponto in pontos.items():
        metros = distancia_metros(lat, lon, ponto["lat"], ponto["lon"])
        andar = minutos_a_pe(metros)
        for id_linha, chegadas in chegadas_por_ponto.get(id_ponto, {}).items():
            if id_linha not in linhas:
                continue
            futuras = [
                {"minutos": max(0, round((c["quando"] - agora) / 60)), "tempo_real": c["tempo_real"],
                 "viagem": c.get("viagem")}
                for c in chegadas if c["quando"] >= agora - 30
            ]
            if not futuras:
                continue
            alcancaveis = [c for c in futuras if c["minutos"] >= andar]
            opcao = {
                "linha": linhas[id_linha], "id_linha": id_linha,
                "ponto": ponto["nome"], "id_ponto": id_ponto,
                "metros": round(metros), "minutos_a_pe": andar,
                "chegadas": futuras,
                "alcancavel": alcancaveis,
                "itinerario": next((c.get("itinerario") for c in chegadas if c.get("itinerario")), None),
            }
            chave = (alcancaveis[0]["minutos"] if alcancaveis else 10_000, metros)
            atual = melhores.get(id_linha)
            if atual is None or chave < atual["_chave"]:
                opcao["_chave"] = chave
                melhores[id_linha] = opcao
    opcoes = sorted(melhores.values(), key=lambda o: o.pop("_chave"))
    return opcoes


RAIO_CASA = 600  # metros — "estou em casa" / "esse ônibus passa em casa"


def passa_perto_de_casa_depois(itinerario: list[int], id_ponto: int,
                               pontos: dict[int, dict], casa: tuple[float, float]) -> bool:
    """Depois do ponto onde o Pedro vai embarcar, esse sentido ainda passa
    a até RAIO_CASA de casa? É isso que faz um sentido ser "pra casa": o C4
    passa perto de casa no MEIO do caminho, então do lado do Largo do
    Taboão o sentido pra casa é Jd. Saint Moritz, e do lado do Jardim é o
    contrário."""
    depois = itinerario[itinerario.index(id_ponto) + 1:] if id_ponto in itinerario else itinerario
    return any(
        distancia_metros(casa[0], casa[1], pontos[i]["lat"], pontos[i]["lon"]) <= RAIO_CASA
        for i in depois if i in pontos
    )


def filtrar_sentido(opcoes: list[dict], sentido_pedido: str | None, longe_de_casa: bool) -> list[dict]:
    """Qual(is) sentido(s) responder:
    - "sentido Largo do Taboão" na pergunta → esse, se existir;
    - longe de casa → só o(s) que ainda passa(m) perto de casa;
    - em casa, ou se nenhum serve → todos (como antes)."""
    if sentido_pedido:
        p = _normalizar(sentido_pedido)
        pedidos = [o for o in opcoes if p and p in _normalizar(o["linha"]["sentido"])]
        if pedidos:
            return pedidos
    if longe_de_casa:
        pra_casa = [o for o in opcoes if o.get("pra_casa")]
        if pra_casa:
            return pra_casa
    return opcoes


# ---------------------------------------------------------------------------
# Entrada principal
# ---------------------------------------------------------------------------

def consultar(nome_linha: str, lat: float, lon: float, raio: float = RAIO_METROS,
              casa: tuple[float, float] | None = None, sentido: str | None = None) -> dict:
    """{"linhas": [nomes que bateram], "opcoes": [...]} — "opcoes" vazia
    quando a linha não passa em nenhum ponto do raio. Com `casa`, marca em
    cada opção se é o sentido "pra casa" e, longe de casa, só fica com ele
    (ver filtrar_sentido)."""
    with _trava:
        ids_pontos = []
        for x, y in quadrados_em_volta(lat, lon, raio):
            ids_pontos += _quadrado(x, y)
        pontos = {
            i: p for i, p in _dados_pontos(ids_pontos).items()
            if distancia_metros(lat, lon, p["lat"], p["lon"]) <= raio
        }
        todas_linhas = _dados_linhas(sorted({l for p in pontos.values() for l in p["linhas"]}))
        linhas = {i: l for i, l in todas_linhas.items() if nome_bate(nome_linha, l)}
        pontos = {i: p for i, p in pontos.items() if set(p["linhas"]) & linhas.keys()}
        chegadas = {i: _chegadas(i) for i in pontos}
        opcoes = escolher(pontos, chegadas, linhas, lat, lon, time.time())
        longe_de_casa = False
        if casa:
            longe_de_casa = distancia_metros(lat, lon, casa[0], casa[1]) > RAIO_CASA
            for o in opcoes:
                itinerario = _itinerario(o["itinerario"]) if o["itinerario"] else []
                o["pra_casa"] = passa_perto_de_casa_depois(
                    itinerario, o["id_ponto"], _dados_pontos(itinerario), casa)
        opcoes = filtrar_sentido(opcoes, sentido, longe_de_casa)
    return {"linhas": sorted({l["nome"] for l in linhas.values()}), "opcoes": opcoes,
            "longe_de_casa": longe_de_casa}


def _min(n: int) -> str:
    return "agora" if n <= 0 else ("em 1 minuto" if n == 1 else f"em {n} minutos")


def _sem_via(sentido: str) -> str:
    """"Largo do Taboão (via BR-116)" → "Largo do Taboão" — o "via" só
    alonga a fala."""
    return re.sub(r"\s*\(via [^)]*\)", "", sentido).strip()


def _primeiro(o: dict) -> dict:
    return o["alcancavel"][0] if o["alcancavel"] else o["chegadas"][0]


def frase_opcao(o: dict, avisar_tabela: bool = True) -> str:
    """Curta de propósito — também é falada pelo widget."""
    l = o["linha"]
    sentido = _sem_via(l["sentido"])
    inicio = f"{l['nome']} sentido {sentido}:" if sentido else f"{l['nome']}:"
    if o.get("rotulo_casa"):
        inicio = f"{l['nome']} pra casa (sentido {sentido}):" if sentido else f"{l['nome']} pra casa:"
    ponto = f"no ponto {o['ponto']}, a {o['metros']} m" if o["ponto"] else f"num ponto a {o['metros']} m"
    alcancaveis = o["alcancavel"]
    primeiro = _primeiro(o)
    if not alcancaveis:
        texto = (f"{inicio} passa {_min(primeiro['minutos'])} {ponto}, mas são "
                 f"{o['minutos_a_pe']} minutos a pé, não dá tempo.")
    elif o["chegadas"][0] is not primeiro:
        texto = (f"{inicio} o de {o['chegadas'][0]['minutos']} minutos não dá tempo; "
                 f"o próximo passa {_min(primeiro['minutos'])} {ponto}.")
    else:
        texto = f"{inicio} passa {_min(primeiro['minutos'])} {ponto}."
        if len(alcancaveis) > 1:
            texto += f" Depois, {_min(alcancaveis[1]['minutos'])}."
    if avisar_tabela and not primeiro["tempo_real"]:
        texto += " (pela tabela)"
    return texto


def responder(nome_linha: str, lat: float, lon: float, sentido: str | None = None) -> str:
    try:
        r = consultar(nome_linha, lat, lon, casa=_casa(), sentido=sentido)
    except MoovitIndisponivel:
        return "Não consegui falar com o Moovit agora pra ver o ônibus."
    if not r["linhas"]:
        return f"Não achei a linha {nome_linha} em nenhum ponto até {RAIO_METROS} m de você."
    if not r["opcoes"]:
        return f"O {', '.join(r['linhas'])} passa perto de você, mas o Moovit não tem nenhuma previsão agora."
    opcoes = r["opcoes"][:2]
    for o in opcoes:
        # "pra casa" só faz sentido dito quando ele está longe de casa e
        # não pediu um sentido específico.
        o["rotulo_casa"] = r["longe_de_casa"] and not sentido and o.get("pra_casa")
    tudo_tabela = not any(_primeiro(o)["tempo_real"] for o in opcoes)
    texto = " ".join(frase_opcao(o, avisar_tabela=not tudo_tabela) for o in opcoes)
    if tudo_tabela:
        texto += " Tudo pela tabela, sem GPS do ônibus agora."
    return texto


# ---------------------------------------------------------------------------
# Pergunta do Pedro → linha + localização
# ---------------------------------------------------------------------------

# Sem número ("cadê o ônibus?", "quando passa o circular?") = a linha que o
# Pedro pega no dia a dia.
LINHA_PADRAO = os.getenv("SOFOS_ONIBUS_LINHA_PADRAO", "Circular 4")

_PERGUNTA = re.compile(
    r"\b(quanto\s+(tempo|falta)|quando\s+(passa|chega|vem|sai)|que\s+horas\s+(passa|chega|vem)"
    r"|cad[eê]|t[aá]\s+(vindo|chegando|perto|longe)|j[aá]\s+passou|vai\s+demorar|demora|falta\s+muito)\b",
    re.IGNORECASE,
)
_LINHA = re.compile(
    r"\b(circular\s*\d{1,3}|c\s?\d{1,2}(?!\d)"
    r"|(?:linha|[oô]nibus|bus[aã]o)\s+([a-z]?\d{1,4}[a-z]?(?:-\d{1,2})?))\b",
    re.IGNORECASE,
)
_ONIBUS = re.compile(r"\b([oô]nibus|bus[aã]o|circular)\b", re.IGNORECASE)
_SENTIDO = re.compile(
    r"\bsentido\s+(?:d[oa]s?\s+)?(.+?)"
    r"(?=\s+(?:estiver|tiver|est[aá]|for|ficar|chegar|quando|a\s+\d|em\s+\d)\b|\s*[?.!,]*$)",
    re.IGNORECASE,
)


def sentido_pedido(texto: str) -> str | None:
    """"…circular 4 sentido Largo do Taboão?" → "Largo do Taboão"."""
    m = _SENTIDO.search(texto)
    return m.group(1).strip() if m else None


def linha_pedida(texto: str) -> str | None:
    """None se não for pergunta de quando o ônibus passa; senão o nome da
    linha ("Circular 4", "c9", "8700-10"…), ou LINHA_PADRAO se ele não
    disse qual. Só pergunta conta: "peguei o ônibus" (resposta da rotina)
    não é."""
    if not _PERGUNTA.search(texto):
        return None
    m = _LINHA.search(texto)
    if m:
        return (m.group(2) or m.group(1)).strip()
    if _ONIBUS.search(texto):
        return LINHA_PADRAO
    return None


def _casa() -> tuple[float, float] | None:
    try:
        return float(os.environ["SOFOS_CASA_LAT"]), float(os.environ["SOFOS_CASA_LON"])
    except (KeyError, ValueError):
        return None


# Última pergunta de ônibus respondida — pra "me avisa quando ELE estiver
# a 4 minutos" logo em seguida saber de que linha/sentido se trata (ver
# onibus_aviso.pedido_de_aviso).
_ultima_consulta = {"em": 0.0, "linha": None, "sentido": None}
VALIDADE_CONSULTA = 10 * 60


def lembrar_consulta(linha: str, sentido: str | None) -> None:
    _ultima_consulta.update(em=time.time(), linha=linha, sentido=sentido)


def consulta_recente() -> dict | None:
    if _ultima_consulta["linha"] and time.time() - _ultima_consulta["em"] <= VALIDADE_CONSULTA:
        return {"linha": _ultima_consulta["linha"], "sentido": _ultima_consulta["sentido"]}
    return None


def responder_pergunta(texto: str, lat: float | None = None, lon: float | None = None) -> str | None:
    """Entrada do chat/widget. Sem localização (widget no PC, ou o celular
    não conseguiu pegar), usa a de casa — SOFOS_CASA_LAT/LON no .env."""
    nome = linha_pedida(texto)
    if nome is None:
        return None
    if lat is None or lon is None:
        casa = _casa()
        if casa is None:
            return "Não sei onde você está: o celular não mandou a localização e não tenho a de casa configurada."
        lat, lon = casa
    sentido = sentido_pedido(texto)
    lembrar_consulta(nome, sentido)
    return responder(nome, lat, lon, sentido)
