"""Resolve problema de matemática mostrado pra câmera do quarto ("Sofos,
resolve essa continha"): tira uma foto (webcam.py), pede pro modelo de
visão (vision.py) transcrever SÓ a expressão (sem calcular nada), e
calcula o resultado de verdade em código.

Mesmo motivo de arduino.py/alarme.py/historico.py: NUNCA confiar na conta
que o próprio modelo de visão "faz" — moondream é bom pra ler texto de
uma imagem, péssimo em aritmética (já visto em outros projetos inventando
resultado errado com confiança). O papel dele aqui é só OCR da expressão;
a soma/subtração de verdade roda em Python puro depois de extrair os
números.

Por enquanto só + e - encadeados ("12 + 7 - 3"), conforme pedido —
multiplicação/divisão/parênteses ficam pra uma versão futura se o Pedro
quiser expandir."""

import re

import cv2
from PIL import Image

import webcam
from vision import perguntar_sobre_imagem

_PROMPT_TRANSCRICAO = (
    "There is a handwritten or printed math expression in this image, "
    "using only whole numbers and the + and - symbols (e.g. '12 + 7 - 3'). "
    "Read ONLY that expression from the image and reply with NOTHING but "
    "the expression itself, exactly as written, using digits and + or - "
    "between them. Do not solve it, do not explain, do not add any words "
    "before or after it. If you can't find a math expression in the "
    "image, reply with exactly: NADA"
)

# Só dígitos e +/- de propósito (mesmo escopo do prompt acima) — qualquer
# outro símbolo (×, ÷, =, parênteses) faz a expressão inteira ser
# rejeitada como "não reconhecida", em vez de arriscar interpretar errado.
_TOKEN = re.compile(r"\d+|[+-]")


def _extrair_expressao(texto_transcrito: str) -> list[str] | None:
    """None se a transcrição não vira uma expressão válida de números
    alternados com + ou - (ex: transcrição vazia, só um número sozinho
    sem conta nenhuma, operador sobrando no fim, símbolo fora do
    escopo)."""
    tokens = _TOKEN.findall(texto_transcrito)
    if len(tokens) < 3:  # mínimo: número, operador, número
        return None
    esperado_numero = True
    for tok in tokens:
        eh_numero = tok.isdigit()
        if eh_numero != esperado_numero:
            return None
        esperado_numero = not esperado_numero
    if esperado_numero:  # sobrou operador solto no fim, sem número depois
        return None
    return tokens


def _calcular(tokens: list[str]) -> int:
    resultado = int(tokens[0])
    i = 1
    while i < len(tokens):
        operando = int(tokens[i + 1])
        resultado = resultado + operando if tokens[i] == "+" else resultado - operando
        i += 2
    return resultado


def _formatar_expressao(tokens: list[str]) -> str:
    return " ".join(tokens)


def resolver_problema_matematica() -> str:
    """Tira a foto, transcreve e calcula. Sempre retorna uma frase pronta
    pra falar/mostrar — nunca lança, cada etapa que falha vira sua própria
    mensagem de erro (câmera indisponível, sem expressão reconhecida,
    modelo de visão fora do ar)."""
    frame = webcam.capturar_foto()
    if frame is None:
        return "Não consegui usar a câmera do quarto pra ver o problema — confere se ela não tá em uso por outra coisa."

    imagem = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    transcricao = perguntar_sobre_imagem(imagem, _PROMPT_TRANSCRICAO)
    print(f"[MATEMATICA] transcrição bruta do modelo de visão: {transcricao!r}")

    if transcricao.startswith("Erro:"):
        return f"Não consegui consultar o modelo de visão: {transcricao[len('Erro:'):].strip()}"

    if transcricao.strip().upper() == "NADA":
        return "Não achei nenhum problema de matemática na câmera do quarto agora — mostra o problema bem visível pra ela e tenta de novo."

    tokens = _extrair_expressao(transcricao)
    if tokens is None:
        return (
            "Vi alguma coisa na câmera, mas não consegui reconhecer uma conta de soma e "
            "subtração nela direito — por enquanto só sei resolver contas simples com + e -. "
            "Tenta deixar o problema bem legível e sozinho no quadro da câmera."
        )

    resultado = _calcular(tokens)
    return f"O problema que vi foi {_formatar_expressao(tokens)}, e o resultado é {resultado}."


# "resolve essa conta/continha" (confirmado) + variações razoáveis do
# mesmo pedido — sem exigir "matemática" no meio, já que na fala comum o
# Pedro tende a só falar "resolve essa conta" olhando pro quadro.
_PEDIDO_RESOLVER_MATEMATICA = re.compile(
    r"\bresolve\s+(essa|esta|a)\s+(conta|continha|conta[çc][ãa]o|opera[çc][ãa]o)\b|"
    r"\bresolve\s+(esse|este|o)\s+problema(\s+de\s+matem[áa]tica)?\b|"
    r"\bquanto\s+(d[áa]|é)\s+essa\s+conta\b",
    re.IGNORECASE,
)


def eh_pedido_de_resolver_matematica(texto: str) -> bool:
    return bool(_PEDIDO_RESOLVER_MATEMATICA.search(texto))


def resolver_pedido_matematica(texto: str) -> str | None:
    """Retorna None se o texto não for um pedido pra resolver problema de
    matemática pela câmera — quem chama (widget.py/llm_client.py) segue
    pro próximo caso do dispatch."""
    if not eh_pedido_de_resolver_matematica(texto):
        return None
    return resolver_problema_matematica()


# ── Tool (tool-calling explícito do LLM, ver tools_registry.py) ───────────
# Mesmo motivo das outras tools deste projeto — cobre frases que fujam do
# vocabulário fixo do regex acima mas que o modelo ainda reconheça como
# pedido de resolver a conta na câmera.
RESOLVER_MATEMATICA_TOOL = {
    "type": "function",
    "function": {
        "name": "resolver_problema_matematica_camera",
        "description": (
            "Tira uma foto da câmera do quarto, lê um problema de matemática "
            "escrito (soma e subtração, ex: '12 + 7 - 3') e calcula o "
            "resultado de verdade. Não recebe argumento nenhum. Use quando o "
            "usuário pedir pra resolver uma conta/continha/problema de "
            "matemática mostrado pra câmera."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


def resolver_problema_matematica_camera() -> str:
    return resolver_problema_matematica()
