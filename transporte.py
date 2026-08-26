"""Metrô/CPTM de São Paulo — rotas entre estações.

Topologia (LINHAS abaixo) transcrita à mão do mapa oficial atualizado que o
Pedro mandou (Mapa do Transporte Metropolitano, GOVERNO DO ESTADO DE SP,
julho/2026) — cobre por enquanto só as linhas do trajeto real dele (casa/
trabalho): Linha 4-Amarela, Linha 5-Lilás, Linha 8-Diamante, Linha 9-
Esmeralda. Outras linhas entram depois, com o mesmo cuidado.

Cálculo de rota é 100% em código (busca em grafo, não modelo) — mesma
lição do resto do projeto: number/caminho errado aqui faz o Pedro chegar
atrasado de verdade, não é só uma trivia errada.

Tempo por trecho: por enquanto conta por Número de estações + baldeações
(proxy razoável), não minutos reais — o Pedro prefere ensinar o tempo real
aos poucos, pela experiência dele, em vez de eu estimar. Ver
ensinar_tempo_trecho()."""

import heapq
import re
import unicodedata

from db import get_connection
from tarefas import variar


def init_transporte_db() -> None:
    conn = get_connection()
    conn.execute(
        "CREATE TABLE IF NOT EXISTS transporte_preferencias (chave TEXT PRIMARY KEY, valor TEXT NOT NULL)"
    )
    conn.commit()
    conn.close()


def definir_estacoes_casa(estacoes: list[str]) -> str:
    """Guarda uma ou mais estações "de casa" — quando você pede uma rota
    sem dizer a origem, calcular_rota_de_casa() testa a partir de TODAS
    elas e usa a que der o caminho mais rápido (ex: Campo Limpo e Vila
    Sônia, se as duas ficam perto de você em direções diferentes)."""
    nomes = [e.strip() for e in estacoes if e.strip()]
    init_transporte_db()
    conn = get_connection()
    conn.execute(
        "INSERT INTO transporte_preferencias (chave, valor) VALUES ('estacoes_casa', ?) "
        "ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor",
        (", ".join(nomes),),
    )
    conn.commit()
    conn.close()
    return variar(
        f"Guardei suas estações de casa: {', '.join(nomes)}.",
        f"Anotado — suas estações de casa são {', '.join(nomes)}.",
        f"Pronto, salvei {', '.join(nomes)} como suas estações de casa.",
    )


def obter_estacoes_casa() -> list[str]:
    init_transporte_db()
    conn = get_connection()
    row = conn.execute(
        "SELECT valor FROM transporte_preferencias WHERE chave = 'estacoes_casa'"
    ).fetchone()
    conn.close()
    if not row or not row["valor"]:
        return []
    return [nome.strip() for nome in row["valor"].split(",") if nome.strip()]

LINHAS: dict[str, list[str]] = {
    "Linha 4-Amarela": [
        "Vila Sônia", "São Paulo-Morumbi", "Butantã", "Faria Lima", "Pinheiros",
        "Fradique Coutinho", "Oscar Freire", "Paulista", "Higienópolis-Mackenzie",
        "República", "Luz",
    ],
    "Linha 5-Lilás": [
        "Capão Redondo", "Campo Limpo", "Vila das Belezas", "Giovanni Gronchi",
        "Santo Amaro", "Largo Treze", "Adolfo Pinheiro", "Alto da Boa Vista",
        "Borba Gato", "Brooklin", "Campo Belo", "Eucaliptos", "Moema",
        "AACD-Servidor", "Hospital São Paulo", "Santa Cruz", "Praça da Árvore",
        "Saúde", "São Judas", "Conceição", "Jabaquara", "Chácara Klabin",
    ],
    "Linha 8-Diamante": [
        "Júlio Prestes", "Palmeiras-Barra Funda", "Lapa", "Domingos de Moraes",
        "Imperatriz Leopoldina", "Presidente Altino", "Osasco", "Comandante Sampaio",
        "Km 18", "Quitaúna", "General Miguel Costa", "Antônio João", "Carapicuíba",
        "Santa Terezinha", "Barueri", "Jardim Silveira", "Jardim Belval", "Jandira",
        "Sagrado Coração", "Engenheiro Cardoso", "Itapevi",
    ],
    "Linha 9-Esmeralda": [
        "Osasco", "Presidente Altino", "Villa-Lobos-Jaguaré", "Cidade Universitária",
        "Pinheiros", "Hebraica-Rebouças", "Cidade Jardim", "Vila Olímpia", "Berrini",
        "Morumbi", "Granja Julieta", "João Dias", "Santo Amaro", "Socorro",
        "Jurubatuba", "Autódromo", "Primavera-Interlagos", "Grajaú",
        "Mendes-Vila Natal", "Varginha",
    ],
}

# Custo de trocar de linha na mesma estação — maior que um trecho comum
# (peso 1) pra Dijkstra preferir menos baldeações quando o número de
# estações empata.
CUSTO_BALDEACAO = 2.0
CUSTO_TRECHO_PADRAO = 1.0


def _normalizar(nome: str) -> str:
    """minúsculo, sem acento — pra "sao paulo-morumbi" bater com
    "São Paulo-Morumbi" sem o usuário precisar acentuar certo."""
    sem_acento = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", sem_acento).strip().lower()


# ── Grafo (nó = estação+linha, "plataforma") ─────────────────

def _construir_grafo() -> dict[str, list[tuple[str, float, str]]]:
    """Nó: "linha|estação" (a plataforma). Aresta: (destino, custo, linha
    usada nesse trecho — None quando é baldeação)."""
    grafo: dict[str, list[tuple[str, float, str]]] = {}

    def _add_aresta(a: str, b: str, custo: float, linha: str | None):
        grafo.setdefault(a, []).append((b, custo, linha))
        grafo.setdefault(b, []).append((a, custo, linha))

    for linha, estacoes in LINHAS.items():
        for i in range(len(estacoes) - 1):
            no_a = f"{linha}|{estacoes[i]}"
            no_b = f"{linha}|{estacoes[i + 1]}"
            _add_aresta(no_a, no_b, CUSTO_TRECHO_PADRAO, linha)

    # Baldeação: mesma estação (nome normalizado) em linhas diferentes.
    por_estacao: dict[str, list[str]] = {}
    for linha, estacoes in LINHAS.items():
        for estacao in estacoes:
            por_estacao.setdefault(_normalizar(estacao), []).append(f"{linha}|{estacao}")
    for nos in por_estacao.values():
        for i in range(len(nos)):
            for j in range(i + 1, len(nos)):
                _add_aresta(nos[i], nos[j], CUSTO_BALDEACAO, None)

    return grafo


_GRAFO = _construir_grafo()
_ESTACOES_POR_NOME_NORMALIZADO: dict[str, list[str]] = {}
for _linha, _estacoes in LINHAS.items():
    for _estacao in _estacoes:
        _ESTACOES_POR_NOME_NORMALIZADO.setdefault(_normalizar(_estacao), []).append(
            f"{_linha}|{_estacao}"
        )


def _encontrar_estacao(nome_usuario: str) -> str | None:
    """Casa um nome digitado (sem acento, com typo leve) com uma estação
    real conhecida. Tenta igual primeiro, depois "contém"."""
    alvo = _normalizar(nome_usuario)
    if alvo in _ESTACOES_POR_NOME_NORMALIZADO:
        return alvo
    candidatos = [nome for nome in _ESTACOES_POR_NOME_NORMALIZADO if alvo in nome or nome in alvo]
    if len(candidatos) == 1:
        return candidatos[0]
    return None


def estacoes_conhecidas() -> list[str]:
    """Nomes reais (não normalizados) de todas as estações já carregadas —
    útil pra mensagem de erro mostrar o que existe de verdade."""
    vistos = set()
    nomes = []
    for estacoes in LINHAS.values():
        for estacao in estacoes:
            if estacao not in vistos:
                vistos.add(estacao)
                nomes.append(estacao)
    return sorted(nomes)


def _dijkstra(origens: list[str], destinos: set[str]) -> tuple[list[str], float] | None:
    dist: dict[str, float] = {no: 0.0 for no in origens}
    anterior: dict[str, str | None] = {no: None for no in origens}
    fila = [(0.0, no) for no in origens]
    heapq.heapify(fila)
    visitado: set[str] = set()

    while fila:
        custo, no = heapq.heappop(fila)
        if no in visitado:
            continue
        visitado.add(no)
        if no in destinos:
            caminho = [no]
            while anterior[caminho[-1]] is not None:
                caminho.append(anterior[caminho[-1]])
            caminho.reverse()
            return caminho, custo
        for vizinho, peso, _linha in _GRAFO.get(no, []):
            if vizinho in visitado:
                continue
            novo_custo = custo + peso
            if novo_custo < dist.get(vizinho, float("inf")):
                dist[vizinho] = novo_custo
                anterior[vizinho] = no
                heapq.heappush(fila, (novo_custo, vizinho))
    return None


def _sentido(linha: str, estacao_entrada: str, proxima_estacao_mesma_linha: str) -> str:
    """Nome do terminal pra onde o trem vai, olhando a ordem real das
    estações na linha — "sentido Varginha" é o que você vê escrito no
    letreiro do trem/plataforma, não um detalhe cosmético."""
    ordem = LINHAS[linha]
    i_entrada = ordem.index(estacao_entrada)
    i_proxima = ordem.index(proxima_estacao_mesma_linha)
    return ordem[-1] if i_proxima > i_entrada else ordem[0]


def _formatar_caminho(caminho: list[str]) -> str:
    passos = [no.split("|", 1) for no in caminho]  # [(linha, estacao), ...]

    def _rotulo_sentido(indice: int) -> str:
        """"sentido <terminal>" pro trecho que começa em passos[indice] —
        vazio se não houver próximo passo na mesma linha (não deveria
        acontecer: Dijkstra não pagaria o custo de uma baldeação sem
        continuar de verdade nessa linha logo depois)."""
        linha, estacao = passos[indice]
        if indice + 1 < len(passos) and passos[indice + 1][0] == linha:
            return _sentido(linha, estacao, passos[indice + 1][1])
        return ""

    linha_inicial, estacao_inicial = passos[0]
    partes = [f"Embarque na {linha_inicial} em {estacao_inicial}, sentido {_rotulo_sentido(0)}."]
    linha_atual = linha_inicial
    for i in range(1, len(passos)):
        linha, estacao = passos[i]
        if linha != linha_atual:
            partes.append(
                f"Baldeação em {estacao}: troque para a {linha}, sentido {_rotulo_sentido(i)}."
            )
            linha_atual = linha
    partes.append(f"Desça em {passos[-1][1]}.")
    n_estacoes = len(caminho) - 1
    n_baldeacoes = len(set(p[0] for p in passos)) - 1
    partes.append(
        f"({n_estacoes} trecho(s) entre estações, {n_baldeacoes} baldeação(ões) — "
        "tempo real ainda não ensinado, essa é só a contagem de estações/trocas.)"
    )
    return " ".join(partes)


def calcular_rota(origem: str | list[str], destino: str) -> str:
    """origem pode ser uma estação só ou uma lista (ex: suas estações de
    casa) — nesse caso testa a partir de todas e usa a que der o caminho
    mais rápido, sem você precisar dizer qual das duas usar."""
    origens_texto = [origem] if isinstance(origem, str) else list(origem)

    destino_norm = _encontrar_estacao(destino)
    if destino_norm is None:
        return f"Não conheço a estação de destino '{destino}' ainda — só tenho as linhas do seu trajeto (4-Amarela, 5-Lilás, 8-Diamante, 9-Esmeralda) carregadas por enquanto."
    destinos = set(_ESTACOES_POR_NOME_NORMALIZADO[destino_norm])

    origens: list[str] = []
    desconhecidas = []
    for nome in origens_texto:
        norm = _encontrar_estacao(nome)
        if norm is None:
            desconhecidas.append(nome)
            continue
        origens.extend(_ESTACOES_POR_NOME_NORMALIZADO[norm])
    if not origens:
        lista = " / ".join(desconhecidas) if desconhecidas else str(origem)
        return f"Não conheço a estação de origem '{lista}' ainda — só tenho as linhas do seu trajeto (4-Amarela, 5-Lilás, 8-Diamante, 9-Esmeralda) carregadas por enquanto."

    if set(origens) & destinos:
        return "Origem e destino são a mesma estação."

    resultado = _dijkstra(origens, destinos)
    if resultado is None:
        return f"Não achei uma rota entre '{' / '.join(origens_texto)}' e '{destino}' com as linhas que já carreguei."
    caminho, _custo = resultado
    return _formatar_caminho(caminho)


# ── Detecção determinística ("qual o caminho de X até Y", "quero ir
# para X") ─────────────────────────────────────────────────
# Duas formas aceitas: com origem explícita ("de X para Y") ou só destino
# ("quero ir para X") — nesse segundo caso usa a estação de casa
# (definir_estacao_casa) como origem; se não tiver casa definida, pede
# pra você dizer de onde está saindo em vez de cair no Ollama genérico
# (que já inventou instrução de carro numa mensagem sem essa checagem).
_GATILHO_ROTA = re.compile(
    r"\b(caminho|rota|trajeto|como (?:eu )?cheg\w*|como (?:eu )?vou|menor via|"
    r"(?:quero|gostaria de|preciso|posso) ir|vou (?:pra|para))\b",
    re.IGNORECASE,
)
_ROTA_ORIGEM_DESTINO = re.compile(
    r"\bde\s+(.+?)\s+(?:para|at[eé]|pra)\s+(.+?)(?:[.?!]|$)", re.IGNORECASE
)
# "chegar/chego/cheguei" (cheg\w*, não só o infinitivo) + "para/até/pra/em"
# — "como eu CHEGO até Osasco" usa a forma conjugada, não "chegar". "vou"
# também entra ("como VOU até Osasco") — é "ir" conjugado, não contém "ir".
_ROTA_SO_DESTINO = re.compile(
    r"\b(?:ir|vou|cheg\w*|caminho|rota|trajeto)\s+(?:para|at[eé]|pra|em)\s+(.+?)(?:[.?!]|$)",
    re.IGNORECASE,
)

_ESTACAO_CASA_PATTERN = re.compile(
    r"\b(?:minh[ao]s? esta[çc][ãaõo][oe]s? de casa (?:[ée]s?|s[ãa]o)|"
    r"minh[ao]s? esta[çc][ãaõo][oe]s? mais perto (?:de mim|de casa)\s+(?:s[ãa]o|[ée]s?)|"
    r"moro perto d[ae]s? esta[çc][ãaõo][oe]s?)\s+(.+?)(?:[.?!]|$)",
    re.IGNORECASE,
)
_SEPARADOR_LISTA = re.compile(r"\s*(?:,|\be\b)\s*", re.IGNORECASE)


def eh_pedido_de_rota(texto: str) -> bool:
    if not _GATILHO_ROTA.search(texto):
        return False
    return bool(_ROTA_ORIGEM_DESTINO.search(texto) or _ROTA_SO_DESTINO.search(texto))


def eh_pedido_de_estacao_casa(texto: str) -> bool:
    return bool(_ESTACAO_CASA_PATTERN.search(texto))


def resolver_pedido_de_estacao_casa(texto: str) -> str | None:
    match = _ESTACAO_CASA_PATTERN.search(texto)
    if not match:
        return None
    bruto = match.group(1).strip()
    if not bruto:
        return None
    nomes = [n.strip() for n in _SEPARADOR_LISTA.split(bruto) if n.strip()]
    if not nomes:
        return None
    return definir_estacoes_casa(nomes)


def resolver_pedido_de_rota(texto: str) -> str | None:
    """None se não for um pedido de rota. Aceita 'caminho/rota de <origem>
    para <destino>' ou, sem origem, 'quero ir para <destino>' — nesse caso
    usa as estações de casa (se já definidas), testando todas e ficando
    com a rota mais rápida."""
    if not eh_pedido_de_rota(texto):
        return None

    # "gostaria DE um caminho até Osasco" também bate em "de X para/até Y"
    # (X="um caminho") sem X ser estação nenhuma — só confia nessa origem
    # se ela bater com uma estação real conhecida; senão cai pro caminho
    # "só destino" abaixo, que usa a estação de casa.
    match_completo = _ROTA_ORIGEM_DESTINO.search(texto)
    if match_completo:
        origem, destino = match_completo.group(1).strip(), match_completo.group(2).strip()
        if origem and destino and _encontrar_estacao(origem) is not None:
            return calcular_rota(origem, destino)

    match_destino = _ROTA_SO_DESTINO.search(texto)
    if match_destino:
        destino = match_destino.group(1).strip()
        if not destino:
            return None
        origens_casa = obter_estacoes_casa()
        if not origens_casa:
            return (
                "Ainda não sei de onde você costuma sair — me diga com "
                "'minha estação de casa é <nome>' (ou várias: 'minhas "
                "estações de casa são <A> e <B>'), ou peça a rota já dizendo "
                "a origem: 'caminho de <origem> para <destino>'."
            )
        return calcular_rota(origens_casa, destino)

    return None
