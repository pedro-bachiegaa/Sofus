"""Reconhece a palavra de ativação ("Sofos") pelo SOM, não pela grafia.

O Whisper escreve o nome de vários jeitos dependendo do dia/microfone —
"Sophos", "Sofus", "Sophus", "Sófos", "Zofos", "Soffos", "só fos"... A
regra antiga (regex de grafia, em widget.py) só aceitava as variações já
vistas ao vivo, e cada grafia nova virava um "chamei e ele não ouviu".

Aqui cada palavra é reduzida a uma forma fonética simples antes de
comparar, então todas essas grafias caem na mesma forma. Palavras de
verdade parecidas continuam de fora porque NÃO caem nela: "sofá" (vogal
a), "sofro"/"sofre" (sem o s final), "fofos" (começa com f), "sopa(s)"
(p sozinho, não ph), "sócios", "solos".
"""

import re
import unicodedata

# Formas fonéticas aceitas (depois de _normalizar). "sofros": visto ao
# vivo o Whisper ouvindo um "r" a mais ("Sofros"); exige o s final pra
# não pegar "sofro" (verbo sofrer). "sofres": é como o Whisper transcreveu
# "Sofos" dito pela própria voz Piper do Sofos, até emendado no meio de
# uma conversa — "tu sofres" quase não se usa no Brasil; "sofre"/"sofro"
# (que se usam) continuam de fora.
_FORMAS = {"sofos", "sofo", "sofs", "sofros", "sofres", "solfos"}  # "Solfus": visto ao vivo
# "Sofas" (visto ao vivo, várias vezes seguidas, com o Pedro chamando) só
# como PRIMEIRA palavra da fala — no meio da frase é "sofás", o móvel.
_SO_NO_COMECO = {"sofas"}

_PALAVRA = re.compile(r"[^\W\d_]+")

# "Só faz": como o Whisper ouviu "Sofos" ao vivo em 2026-10-04, numa
# pergunta inteira que acabou ignorada ("Só faz, preciso formatar o PC...").
# Só vale como as DUAS PRIMEIRAS palavras da fala: "só faz isso" no meio de
# uma frase é português comum. Risco aceito pelo Pedro: alguém no fundo
# começando uma frase com "só faz..." ativa o Sofos.
_SO_FAZ_NO_COMECO = "sofas"


def _normalizar(palavra: str) -> str:
    p = unicodedata.normalize("NFKD", palavra.lower())
    p = "".join(c for c in p if not unicodedata.combining(c))  # tira acento
    p = p.replace("ph", "f")
    p = re.sub(r"^z", "s", p)           # "Zofos"
    p = re.sub(r"[zx]$", "s", p)        # "Sofoz", "Sofox"
    p = p.replace("ou", "o").replace("u", "o")  # "Sofus", "Soufos"
    p = p.replace("h", "")              # "Sofhos"
    p = re.sub(r"(.)\1+", r"\1", p)     # "Soffos", "Sofoss"
    return p


def achar(texto: str) -> tuple[int, int] | None:
    """(início, fim) da palavra de ativação no texto, ou None."""
    palavras = list(_PALAVRA.finditer(texto))
    for i, m in enumerate(palavras):
        forma = _normalizar(m.group())
        if forma in _FORMAS or (i == 0 and forma in _SO_NO_COMECO):
            return m.start(), m.end()
        # Nome quebrado em dois pedaços: "só fos", "so-fos".
        if i + 1 < len(palavras):
            prox = palavras[i + 1]
            entre = texto[m.end():prox.start()]
            if entre.strip(" -") == "":
                junto = _normalizar(m.group() + prox.group())
                if junto in _FORMAS or (i == 0 and junto == _SO_FAZ_NO_COMECO):
                    return m.start(), prox.end()
    return None
