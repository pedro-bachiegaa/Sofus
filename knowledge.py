import re
import sqlite3

import requests

from db import get_connection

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
    return f"Estudei a fundo sobre '{real_title}'{detail}."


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
