import re
import sqlite3

import lxml.html
import requests

from db import get_connection
from tarefas import variar

WIKI_API_URL = "https://pt.wikipedia.org/w/api.php"
WIKI_HEADERS = {
    "User-Agent": "Sofos-Personal-Agent/0.1 (agente pessoal de uso local)"
}
CHUNK_MAX_LEN = 800

# Wikipedia's old date-autolinking convention means articles link almost
# every date mentioned to its calendar page ("11 de abril", "1804") — those
# are incidental, not topically related, and would otherwise flood a
# learn_topic_deeply crawl with noise instead of substantive related articles.
_DATE_TITLE_PATTERN = re.compile(
    r"^\d{1,2}\s+de\s+(janeiro|fevereiro|março|abril|maio|junho|julho|agosto|"
    r"setembro|outubro|novembro|dezembro)$|^\d{1,4}(\s+a\.C\.)?$|^Século\s+[IVXLCDM]+",
    re.IGNORECASE,
)


def _is_date_page(title: str) -> bool:
    return bool(_DATE_TITLE_PATTERN.match(title.strip()))

LEARN_WIKIPEDIA_TOOL = {
    "type": "function",
    "function": {
        "name": "learn_from_wikipedia",
        "description": (
            "Busca um artigo da Wikipédia em português sobre um tópico e guarda o "
            "conteúdo na base de conhecimento permanente do Sofos, para consulta "
            "em conversas futuras. Use quando o usuário pedir para 'estudar', "
            "'aprender sobre' ou 'ler sobre' algum assunto."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "topic": {
                    "type": "string",
                    "description": "O título do artigo da Wikipédia, ex: 'Antigo Egito'.",
                }
            },
            "required": ["topic"],
        },
    },
}

LEARN_TOPIC_DEEPLY_TOOL = {
    "type": "function",
    "function": {
        "name": "learn_topic_deeply",
        "description": (
            "Estuda um tópico da Wikipédia em profundidade: busca o artigo principal "
            "e também artigos diretamente relacionados (linkados a partir dele), "
            "guardando todos na base de conhecimento permanente. Use quando o usuário "
            "pedir para 'estudar a fundo', 'se aprofundar' ou 'aprender tudo sobre' um "
            "assunto — para um único artigo, sem se aprofundar, use learn_from_wikipedia."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "topic": {
                    "type": "string",
                    "description": "O título do artigo semente da Wikipédia, ex: 'Napoleão'.",
                },
                "max_articles": {
                    "type": "integer",
                    "description": "Quantos artigos estudar no total, incluindo o principal. Padrão 10.",
                },
            },
            "required": ["topic"],
        },
    },
}

SEARCH_KNOWLEDGE_TOOL = {
    "type": "function",
    "function": {
        "name": "search_knowledge",
        "description": (
            "Busca dentro do que o Sofos já estudou e guardou anteriormente "
            "(via learn_from_wikipedia). Use antes de responder perguntas sobre "
            "tópicos que você pode já ter estudado, em vez de chutar."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "O que buscar no conhecimento já guardado.",
                }
            },
            "required": ["query"],
        },
    },
}


def init_knowledge_db() -> None:
    conn = get_connection()
    conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS knowledge USING fts5(topic, chunk)")
    conn.commit()
    conn.close()


def _chunk_text(text: str, max_len: int = CHUNK_MAX_LEN) -> list[str]:
    paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
    chunks = []
    for paragraph in paragraphs:
        if len(paragraph) <= max_len:
            chunks.append(paragraph)
        else:
            for i in range(0, len(paragraph), max_len):
                chunks.append(paragraph[i : i + max_len])
    return chunks


def _fetch_article(topic: str) -> tuple[str, str] | None:
    """Fetches one article's plain-text extract from the live Wikipedia API.
    Returns (real_title, extract), or None if no article was found."""
    try:
        response = requests.get(
            WIKI_API_URL,
            params={
                "action": "query",
                "format": "json",
                "prop": "extracts",
                "explaintext": 1,
                "redirects": 1,
                "titles": topic,
            },
            headers=WIKI_HEADERS,
            timeout=20,
        )
        response.raise_for_status()
        pages = response.json().get("query", {}).get("pages", {})
        page = next(iter(pages.values()), None)
    except Exception:
        return None

    if not page or "extract" not in page or not page["extract"] or "missing" in page:
        return None

    return page.get("title", topic), page["extract"]


def _fetch_related_titles(title: str, limit: int) -> list[str]:
    """Outgoing wikilinks from `title`, restricted to the main article
    namespace (plnamespace=0) — this alone filters out Categoria:/
    Wikipédia:/Ficheiro:/Ajuda: and similar non-article pages."""
    try:
        response = requests.get(
            WIKI_API_URL,
            params={
                "action": "query",
                "format": "json",
                "prop": "links",
                "titles": title,
                "pllimit": limit,
                "plnamespace": 0,
            },
            headers=WIKI_HEADERS,
            timeout=20,
        )
        response.raise_for_status()
        pages = response.json().get("query", {}).get("pages", {})
        page = next(iter(pages.values()), None)
    except Exception:
        return []

    if not page:
        return []
    return [link["title"] for link in page.get("links", [])]


def learn_from_wikipedia(topic: str) -> str:
    fetched = _fetch_article(topic)
    if fetched is None:
        return f"Não encontrei um artigo da Wikipédia para '{topic}'."
    real_title, extract = fetched

    chunks = _chunk_text(extract)

    conn = get_connection()
    conn.executemany(
        "INSERT INTO knowledge (topic, chunk) VALUES (?, ?)",
        [(real_title, chunk) for chunk in chunks],
    )
    conn.commit()
    conn.close()

    return (
        f"Estudei o artigo '{real_title}' da Wikipédia e guardei {len(chunks)} "
        "trechos na minha base de conhecimento."
    )


def _fetch_pagina(url: str) -> str | None:
    """Busca uma página web comum (não precisa ser Wikipedia) e extrai o
    texto visível. Remove script/style/nav/header/footer quando a página
    usa essas tags semânticas — sites que fazem o menu com <div> comum
    passam batido, então um pouco de ruído de navegação no início do
    texto é esperado (aceitável: os chunks de menu não batem em nenhuma
    busca de verdade, só ocupam espaço)."""
    try:
        response = requests.get(url, headers=WIKI_HEADERS, timeout=20)
        response.raise_for_status()
    except Exception:
        return None
    try:
        arvore = lxml.html.fromstring(response.content)
    except Exception:
        return None
    for tag in arvore.xpath("//script | //style | //nav | //header | //footer | //noscript"):
        tag.drop_tree()
    linhas = [linha.strip() for linha in arvore.text_content().splitlines()]
    # Menu/rodapé vira uma linha por item ("2016", "Início", "Facebook"...)
    # — nenhuma frase de verdade tem só um número ou menos de 4 palavras,
    # então isso filtra a maior parte sem arriscar cortar conteúdo real.
    texto = "\n".join(
        linha for linha in linhas
        if linha and not linha.isdigit() and len(linha.split()) >= 4
    )
    return texto or None


def ensinar_de_url(url: str, topico: str) -> str:
    """Busca uma página qualquer (não Wikipedia) e guarda o texto extraído
    na base de conhecimento sob `topico` — mesma tabela/busca de
    learn_from_wikipedia, só que a fonte é uma URL escolhida na mão em vez
    do artigo da Wikipédia sobre o tópico."""
    texto = _fetch_pagina(url)
    if texto is None:
        return f"Não consegui acessar {url}."

    chunks = _chunk_text(texto)

    conn = get_connection()
    conn.executemany(
        "INSERT INTO knowledge (topic, chunk) VALUES (?, ?)",
        [(topico, chunk) for chunk in chunks],
    )
    conn.commit()
    conn.close()

    return variar(
        f"Estudei a página sobre '{topico}' e guardei {len(chunks)} trechos na base de conhecimento.",
        f"Aprendi sobre '{topico}' — {len(chunks)} trechos guardados na base de conhecimento.",
        f"Pronto, li sobre '{topico}' e salvei {len(chunks)} trechos.",
    )


def learn_topic_deeply(topic: str, max_articles: int = 10) -> str:
    """Breadth-first crawl starting from `topic`: learns the seed article,
    then follows its outgoing links to learn related articles too, up to
    max_articles total. Skips articles already in the knowledge base (a
    plain equality check is fine at this scale — dozens of articles, not
    the millions a full Wikipedia dump would involve)."""
    seed = _fetch_article(topic)
    if seed is None:
        return f"Não encontrei um artigo da Wikipédia para '{topic}'."
    real_title, seed_extract = seed

    conn = get_connection()
    to_visit = [(real_title, seed_extract)]
    visited: set[str] = set()
    learned: list[str] = []

    while to_visit and len(learned) < max_articles:
        title, extract = to_visit.pop(0)
        if title in visited:
            continue
        visited.add(title)

        already_known = conn.execute(
            "SELECT 1 FROM knowledge WHERE topic = ? LIMIT 1", (title,)
        ).fetchone()
        if not already_known:
            chunks = _chunk_text(extract)
            conn.executemany(
                "INSERT INTO knowledge (topic, chunk) VALUES (?, ?)",
                [(title, chunk) for chunk in chunks],
            )
        learned.append(title)

        if len(learned) < max_articles and not to_visit:
            related_titles = _fetch_related_titles(title, limit=max_articles * 4)
            for related_title in related_titles:
                if related_title in visited or _is_date_page(related_title):
                    continue
                related = _fetch_article(related_title)
                if related is not None:
                    to_visit.append(related)

    conn.commit()
    conn.close()

    related_learned = learned[1:]
    if related_learned:
        detail = f" e mais {len(related_learned)} artigo(s) relacionado(s) ({', '.join(related_learned)})"
    else:
        detail = ", sem artigos relacionados encontrados"
    return variar(
        f"Estudei a fundo sobre '{real_title}'{detail}.",
        f"Aprofundei em '{real_title}'{detail}.",
        f"Pronto, mergulhei em '{real_title}'{detail}.",
    )


def search_knowledge(query: str, max_results: int = 5) -> str:
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT topic, chunk FROM knowledge WHERE knowledge MATCH ? ORDER BY rank LIMIT ?",
            (query, max_results),
        ).fetchall()
    except sqlite3.OperationalError:
        rows = conn.execute(
            "SELECT topic, chunk FROM knowledge WHERE chunk LIKE ? LIMIT ?",
            (f"%{query}%", max_results),
        ).fetchall()
    conn.close()

    if not rows:
        return "Nada encontrado na base de conhecimento sobre isso."

    return "\n\n".join(f"[{row['topic']}] {row['chunk']}" for row in rows)


def count_knowledge_chunks() -> int:
    conn = get_connection()
    count = conn.execute("SELECT COUNT(*) FROM knowledge").fetchone()[0]
    conn.close()
    return count


# ── Ensino manual ("aprende sobre X que Y") ──────────────────
# Diferente de extrair_aprendizado em tarefas.py (fatos sobre o Pedro,
# escritos em aprendizados/pedro.md): isso é conhecimento geral sobre um
# tópico qualquer (ex: video game), guardado na mesma tabela FTS5 que
# learn_from_wikipedia usa — Pedro ensina na mão, sem precisar de artigo da
# Wikipédia pra cada coisa pequena que quer que o Sofos saiba.
_ENSINAR_PATTERN = re.compile(
    r"\b(?:aprend\w*|ensin\w*|anot\w*)\s+sobre\s+(.+?)\s+que\s+(.+)",
    re.IGNORECASE,
)


def extrair_ensinamento(texto: str) -> tuple[str, str] | None:
    """'aprende/ensina/anota sobre <tópico> que <fato>' -> (tópico, fato),
    ou None se o texto não é esse tipo de pedido."""
    match = _ENSINAR_PATTERN.search(texto)
    if not match:
        return None
    topico, conteudo = match.group(1).strip(), match.group(2).strip()
    if not topico or not conteudo:
        return None
    return topico, conteudo


def ensinar_conhecimento(topico: str, conteudo: str) -> str:
    """Guarda um fato ensinado na mão na mesma base de conhecimento de
    learn_from_wikipedia — depois disso, buscar_conhecimento_relevante()
    consegue achar e trazer pro contexto de conversas futuras."""
    conn = get_connection()
    conn.execute("INSERT INTO knowledge (topic, chunk) VALUES (?, ?)", (topico, conteudo))
    conn.commit()
    conn.close()
    return f"Aprendi: {topico} — {conteudo}"


# ── Recuperação automática pra conversa comum ────────────────
# Busca leve e 100% local (sem chamar modelo nenhum) por conhecimento
# relevante pra mensagem atual. Se achar algo, quem usa o resultado é o
# modelo principal — aqui é o oposto do padrão "nunca deixa o modelo
# narrar" usado pra números/fatos exatos (banco.py/historico.py): o
# objetivo aqui É o modelo conversar sobre o assunto com naturalidade, não
# repetir um valor exato, então injetar o trecho no contexto e deixar o
# modelo compor a resposta é o comportamento certo.
_STOPWORDS = {
    "a", "o", "as", "os", "de", "da", "do", "das", "dos", "que", "e", "é",
    "um", "uma", "uns", "umas", "em", "no", "na", "nos", "nas", "pra",
    "para", "por", "com", "sobre", "quem", "qual", "quais", "quando",
    "onde", "como", "porque", "se", "ele", "ela", "eles", "elas", "eu",
    "voce", "você", "seu", "sua", "me", "te", "lhe", "ser", "estar", "ter",
    "muito", "mais", "menos", "tambem", "também", "ja", "já", "isso",
    "esse", "essa", "aquilo",
    # Saudação/conversa fiada — sem isso "bom dia" virava uma busca real
    # ("bom" OR "dia") que batia em centenas de trechos irrelevantes já
    # ensinados (Nintendo etc.), inflando o prompt e a demora à toa.
    "bom", "boa", "bem", "dia", "dias", "noite", "noites", "tarde",
    "tardes", "oi", "ola", "olá", "tudo", "obrigado", "obrigada", "valeu",
    "tchau", "ei", "opa", "beleza",
}


def _palavras_chave(texto: str) -> list[str]:
    palavras = re.findall(r"\w+", texto.lower())
    return [p for p in palavras if p not in _STOPWORDS and len(p) > 2]


def buscar_conhecimento_relevante(texto: str, max_results: int = 3) -> str | None:
    """None se não achar nada relevante (ou não tiver palavra-chave útil
    pra buscar) — nesse caso a conversa segue normal, sem custo extra
    nenhum (é só uma consulta FTS local, não uma chamada de modelo)."""
    palavras = _palavras_chave(texto)
    if not palavras:
        return None
    query = " OR ".join(palavras[:8])
    resultado = search_knowledge(query, max_results=max_results)
    if resultado.startswith("Nada encontrado"):
        return None
    return resultado
