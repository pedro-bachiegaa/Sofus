"""Perguntas analíticas sobre os próprios dados do Sofos (mensagens,
downloads, memórias, acessos) — Pedro pediu pra poder consultar isso em SQL
enquanto estuda.

O modelo só traduz a pergunta em português pra uma consulta SQL; quem
responde de verdade é o resultado real da query, formatado por código — o
modelo nunca "narra" o resultado. Mesma lição do historico.py: testado na
prática, deixar o modelo só narrar um resultado real (sem inventar) não é
confiável — ele já inventou data/fonte por cima de dado real antes.

Segurança em duas camadas: 1) só aceita texto que comece com SELECT e não
tenha palavra de escrita/anexação; 2) a conexão em si abre em modo
somente-leitura (URI mode=ro) — mesmo que a validação de texto falhe, o
SQLite recusa qualquer escrita nessa conexão."""

import re
import sqlite3

import ollama

from config import DB_PATH, OLLAMA_HOST, OLLAMA_MODEL

_VERBO_CONSULTA = re.compile(
    r"\bquant[ao]s?\b|\bm[eé]dia\b|\btotal\b|\bestat[íi]stic\w*\b|\bconta\w*\b",
    re.IGNORECASE,
)
_ALVO_CONSULTA = re.compile(
    r"\bmensage\w+\b|\bdownloads?\b|\bmem[oó]rias?\b|\blogins?\b|\bacess\w*\b|"
    r"\bbanco\b|\bdados\b|\bconversas?\b",
    re.IGNORECASE,
)


def eh_pergunta_sobre_dados(texto: str) -> bool:
    """Pré-filtro barato: verbo de quantidade/estatística E um alvo que
    exista de fato no banco — evita disparar em conversa normal."""
    return bool(_VERBO_CONSULTA.search(texto) and _ALVO_CONSULTA.search(texto))


_ESQUEMA = """Tabelas em sofos.db (SOMENTE LEITURA — só SELECT é permitido):

messages(id INTEGER, role TEXT ['user' ou 'assistant'], content TEXT, created_at TEXT ISO8601 UTC)
memories(id INTEGER, content TEXT, created_at TEXT ISO8601 UTC)
access_log(id INTEGER, occurred_at TEXT ISO8601 UTC, identity TEXT, source_ip TEXT, action TEXT, detail TEXT, success INTEGER [0 ou 1])
downloads(id INTEGER, tipo TEXT ['vídeo' ou 'galeria'], site TEXT, url TEXT, pasta TEXT, arquivos TEXT [nomes separados por quebra de linha], created_at TEXT ISO8601 UTC)
"""

_CONSULTAR_BANCO_TOOL = {
    "type": "function",
    "function": {
        "name": "consultar_banco",
        "description": "Roda uma consulta SQL (só SELECT) no banco do Sofos e devolve o resultado real.",
        "parameters": {
            "type": "object",
            "properties": {
                "sql": {
                    "type": "string",
                    "description": "Uma única instrução SELECT válida para SQLite.",
                },
            },
            "required": ["sql"],
        },
    },
}

_PLANEJAMENTO_SQL_SYSTEM = f"""Você traduz uma pergunta em português para UMA
consulta SQL (SELECT) contra o banco do Sofos.

{_ESQUEMA}
Regras: só SELECT, nunca INSERT/UPDATE/DELETE/DROP/ALTER/ATTACH/PRAGMA.
Sempre use parênteses em funções de agregação, ex: COUNT(*), nunca COUNT id.
Inclua LIMIT 50 se a pergunta não pedir uma contagem/agregação única (ex:
COUNT, AVG, SUM já retornam uma linha só, não precisam de LIMIT).

Exemplos:
Pergunta: "quantas mensagens eu mandei"
SQL: SELECT COUNT(*) FROM messages WHERE role = 'user'

Pergunta: "quantas vezes o login falhou"
SQL: SELECT COUNT(*) FROM access_log WHERE action = 'login' AND success = 0
(success é 0 ou 1 — falha/erro sempre é success = 0, nunca compare action
com o texto do que deu errado)

Pergunta: "qual a média de caracteres das respostas do sofos"
SQL: SELECT AVG(LENGTH(content)) FROM messages WHERE role = 'assistant'

Chame consultar_banco com o SQL agora — não explique nada, só chame a
ferramenta."""

_PALAVRAS_PROIBIDAS = re.compile(
    r"\b(insert|update|delete|drop|alter|attach|detach|pragma|vacuum|replace|create)\b",
    re.IGNORECASE,
)

_LIMITE_LINHAS = 50


def _sql_e_segura(sql: str) -> bool:
    limpo = sql.strip().rstrip(";")
    if not limpo or ";" in limpo:
        return False  # instrução vazia ou múltiplas instruções encadeadas
    if not re.match(r"^\s*select\b", limpo, re.IGNORECASE):
        return False
    if _PALAVRAS_PROIBIDAS.search(limpo):
        return False
    return True


def _executar_sql_somente_leitura(sql: str) -> tuple[list[str], list[dict], bool]:
    """Retorna (colunas, linhas, truncado). Conexão em modo mode=ro: o
    SQLite recusa qualquer escrita aqui mesmo que a validação de texto
    tenha deixado passar algo."""
    uri = f"file:{DB_PATH}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        cursor = conn.execute(sql)
        linhas = cursor.fetchmany(_LIMITE_LINHAS + 1)
        colunas = [d[0] for d in cursor.description] if cursor.description else []
        truncado = len(linhas) > _LIMITE_LINHAS
        linhas = linhas[:_LIMITE_LINHAS]
        dados = [
            {k: (round(v, 2) if isinstance(v, float) else v) for k, v in dict(row).items()}
            for row in linhas
        ]
        return colunas, dados, truncado
    finally:
        conn.close()


def _formatar_resultado(colunas: list[str], linhas: list[dict], truncado: bool) -> str:
    if not linhas:
        return "A consulta não retornou nenhum resultado."

    if len(colunas) == 1 and len(linhas) == 1:
        return f"{colunas[0]}: {linhas[0][colunas[0]]}"

    linhas_txt = [" | ".join(f"{c}={row[c]}" for c in colunas) for row in linhas]
    texto = "\n".join(linhas_txt)
    if truncado:
        texto += f"\n(mostrando as primeiras {_LIMITE_LINHAS} linhas)"
    return texto


def resolver_pergunta_dados(texto: str) -> str | None:
    """Se o texto é uma pergunta analítica sobre os dados do Sofos, traduz
    pra SQL, roda somente-leitura e devolve o resultado real já formatado
    — junto do SQL usado, pra você acompanhar a tradução enquanto estuda.
    Retorna None se não for esse tipo de pergunta."""
    if not eh_pergunta_sobre_dados(texto):
        return None

    cliente = ollama.Client(host=OLLAMA_HOST)
    mensagens = [
        {"role": "system", "content": _PLANEJAMENTO_SQL_SYSTEM},
        {"role": "user", "content": texto},
    ]

    # Usa o modelo GRANDE aqui, não o pequeno do FILE_PLANNING — testado na
    # prática: o llama3.2:3b corta a query no meio (JSON de tool call mal
    # fechado) cerca de metade das vezes nesse tipo de pergunta, e baixar a
    # temperature piorou em vez de ajudar (colapsa pro mesmo erro). O
    # qwen2.5:7b acertou 6/6 nos mesmos testes. Vale a latência extra aqui
    # porque essa pergunta é ocasional, não é o "bom dia" de toda hora.
    ultimo_erro = None
    for _tentativa in range(2):
        try:
            resposta = cliente.chat(
                model=OLLAMA_MODEL,
                messages=mensagens,
                tools=[_CONSULTAR_BANCO_TOOL],
                stream=False,
                keep_alive="30m",
                options={"num_thread": 12},
            )
        except Exception:
            ultimo_erro = "Tive um problema para consultar o banco agora."
            continue

        calls = resposta.message.tool_calls
        if not calls:
            ultimo_erro = "Não consegui montar uma consulta pra essa pergunta — pode reformular?"
            continue

        sql = calls[0].function.arguments.get("sql", "")
        if not _sql_e_segura(sql):
            ultimo_erro = f"SQL: {sql}\n\nEssa consulta não é permitida — só leitura (SELECT) é aceito."
            continue

        try:
            colunas, linhas, truncado = _executar_sql_somente_leitura(sql)
        except Exception as exc:
            ultimo_erro = f"SQL: {sql}\n\nA consulta deu erro: {exc}"
            continue

        resultado = _formatar_resultado(colunas, linhas, truncado)
        return f"SQL: {sql}\n\n{resultado}"

    return ultimo_erro
