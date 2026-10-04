"""Tira markdown das respostas que vêm dos modelos em nuvem (Groq).

O widget mostra texto cru (não renderiza markdown) e a voz lê o texto em
voz alta — "**Faça backup**" e listas com "-" ficam ruins nos dois. Pedir
pro modelo não usar markdown não basta: visto ao vivo, o gpt-oss do Groq
ignorou a instrução (ver groq_client._INSTRUCAO_FORMATO) e mandou negrito,
listas e títulos. Então a limpeza é feita aqui, no código, sempre.

Só mexe na marcação: o texto, os números de passos ("1.") e as quebras de
linha ficam.
"""

import re

_CERCA_CODIGO = re.compile(r"^\s*```[^\n]*$", re.MULTILINE)
_TITULO = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_NEGRITO = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1", re.DOTALL)
_ITALICO = re.compile(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])")
_CODIGO_EM_LINHA = re.compile(r"`([^`\n]+)`")
_MARCADOR_LISTA = re.compile(r"^(\s*)[-*•]\s+", re.MULTILINE)
# [ \t] e não \s nas regras de linha: \s também casa a quebra de linha e
# juntava linhas vizinhas da tabela ("PreçoBásico").
_LINHA_SEPARADORA_TABELA = re.compile(
    r"^[ \t]*\|?[ \t]*:?-{3,}:?[ \t]*(\|[ \t]*:?-{3,}:?[ \t]*)*\|?[ \t]*(\n|$)", re.MULTILINE
)
_LINHA_TABELA = re.compile(r"^[ \t]*\|(.+)\|[ \t]*$", re.MULTILINE)
_LINHA_HORIZONTAL = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$", re.MULTILINE)


def sem_markdown(texto: str) -> str:
    if not texto:
        return texto
    t = _CERCA_CODIGO.sub("", texto)
    t = _LINHA_SEPARADORA_TABELA.sub("", t)
    t = _LINHA_HORIZONTAL.sub("", t)
    t = _TITULO.sub("", t)
    t = _NEGRITO.sub(r"\2", t)
    t = _ITALICO.sub(r"\1", t)
    t = _CODIGO_EM_LINHA.sub(r"\1", t)
    t = _MARCADOR_LISTA.sub(r"\1", t)
    # Linha de tabela "| a | b |" vira "a, b".
    t = _LINHA_TABELA.sub(lambda m: ", ".join(c.strip() for c in m.group(1).split("|") if c.strip()), t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()
