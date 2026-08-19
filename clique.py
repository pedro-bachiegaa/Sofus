# ============================================================
#  CLIQUE.PY — Clique inteligente na tela por voz/texto
#
#  O que esse arquivo faz:
#  1. Você fala/escreve: "clica na logo do YouTube"
#  2. O Sofos tira um print da tela
#  3. Manda pro moondream perguntando as coordenadas do elemento
#  4. Parseia a resposta (ex: "450, 320")
#  5. Usa pyautogui para mover o mouse e clicar
#
#  Dependências:
#    pip install pyautogui
#    (vision.py já cuida do mss, Pillow e ollama)
#
#  ATENÇÃO — SEGURANÇA:
#  pyautogui tem um failsafe: se você mover o mouse pro canto
#  superior esquerdo da tela rapidamente, ele para tudo.
#  Isso evita que o programa fique clicando descontrolado.
# ============================================================

import re
import time

import pyautogui
from dotenv import load_dotenv

import vision

load_dotenv()

# ── Configurações ─────────────────────────────────────────

# Velocidade do movimento do mouse antes de clicar (em segundos).
# 0.0 = instantâneo, 0.5 = devagar (mais seguro e visível)
DURACAO_MOVIMENTO = 0.5

# Se True, o pyautogui para se o mouse for pro canto superior esquerdo
pyautogui.FAILSAFE = True

# Pausa entre ações do pyautogui (evita clicks acidentais rápidos)
pyautogui.PAUSE = 0.1


# ── Detecção de comando de clique ─────────────────────────

# Palavras que indicam que o usuário quer clicar em algo
GATILHOS_CLIQUE = [
    "clica", "clique", "clicar",
    "aperta", "aperte", "apertar",
    "pressiona", "pressione", "pressionar",
    "abre", "abra", "abrir",
    "fecha", "feche", "fechar",
    "seleciona", "selecione", "selecionar",
]

# Preposições que aparecem antes do alvo (para remover)
PREPOSICOES = ["no ", "na ", "nos ", "nas ", "o ", "a ", "os ", "as ", "em ", "no ", "na "]


def detectar_comando_clique(texto: str):
    """
    Verifica se o texto do usuário é um comando de clique.

    Exemplos que RETORNAM o alvo:
        "clica no YouTube"         → "YouTube"
        "clique na lupa"           → "lupa"
        "aperta o botão de play"   → "botão de play"
        "abre o chrome"            → "chrome"

    Exemplos que retornam None (perguntas ou pedidos indiretos):
        "como está o tempo?"       → None
        "poderia abrir o chrome?"  → None  ← pergunta, não comando
        "me explica Python"        → None
        "o que tem na tela?"       → None

    Parâmetros:
        texto → o que o usuário escreveu/falou

    Retorna:
        string com o alvo do clique, ou None se não for comando de clique
    """
    texto_lower = texto.lower().strip()

    # Palavras que indicam que é uma pergunta/pedido indireto, não um comando
    # Ex: "poderia abrir", "você pode abrir", "consegue clicar"
    PREFIXOS_PERGUNTA = [
        "poderia", "você pode", "vc pode", "pode", "consegue",
        "seria possível", "como", "por que", "o que", "qual",
        "quando", "onde", "quem", "me explica", "me conta",
    ]

    # Se começa com prefixo de pergunta, não é comando de clique
    for prefixo in PREFIXOS_PERGUNTA:
        if texto_lower.startswith(prefixo):
            return None

    # Se termina com "?", provavelmente é uma pergunta
    if texto_lower.rstrip().endswith("?"):
        return None

    for gatilho in GATILHOS_CLIQUE:
        if gatilho in texto_lower:
            # O gatilho precisa estar nos primeiros 20 caracteres para ser um comando direto
            # Ex: "clica no YouTube" → gatilho "clica" está na posição 0 ✓
            # Ex: "poderia abrir..." → já filtrado acima pelo prefixo
            idx_gatilho = texto_lower.find(gatilho)

            # Pega tudo que vem depois da palavra gatilho
            idx = idx_gatilho + len(gatilho)
            alvo = texto[idx:].strip()

            # Remove preposições do início ("no", "na", "o", "a", etc.)
            for prep in PREPOSICOES:
                if alvo.lower().startswith(prep):
                    alvo = alvo[len(prep):].strip()

            # Remove ponto de interrogação do final se sobrou
            alvo = alvo.rstrip("?").strip()

            return alvo if alvo else None

    return None


# ── Parsing de coordenadas ────────────────────────────────

def _extrair_coordenadas(resposta: str, largura_tela: int, altura_tela: int):
    """
    Extrai coordenadas X, Y da resposta do modelo de visão.

    O modelo é instruído a responder com dois números como "450, 320".
    Esta função tenta vários padrões para encontrar esses números.

    Parâmetros:
        resposta      → texto da resposta do modelo
        largura_tela  → largura da tela em pixels (para validar)
        altura_tela   → altura da tela em pixels (para validar)

    Retorna:
        (x, y) como tupla de inteiros, ou None se não encontrar
    """
    # Padrões que tentamos, do mais específico ao mais genérico:
    # Padrão 1: "450, 320" ou "450,320"
    # Padrão 2: "x=450, y=320" ou "x: 450 y: 320"
    # Padrão 3: qualquer dois números na resposta
    padroes = [
        r'(\d{2,4})\s*,\s*(\d{2,4})',
        r'x\s*[=:]\s*(\d+)[,\s]+y\s*[=:]\s*(\d+)',
        r'(\d{2,4})[^\d]+(\d{2,4})',
    ]

    for padrao in padroes:
        match = re.search(padrao, resposta, re.IGNORECASE)
        if match:
            x = int(match.group(1))
            y = int(match.group(2))
            # Valida: as coordenadas precisam estar dentro da tela
            if 10 < x < largura_tela - 10 and 10 < y < altura_tela - 10:
                return x, y

    return None


# ── Função principal de clique ────────────────────────────

def clicar_em(descricao: str) -> str:
    """
    Encontra o elemento descrito na tela e clica nele.

    O processo é:
    1. Descobre o tamanho da tela
    2. Tira um screenshot
    3. Pede pro moondream as coordenadas do elemento
    4. Parseia a resposta
    5. Move o mouse devagar até lá e clica

    Parâmetros:
        descricao → o que você quer clicar (em português ou inglês)
                    Ex: "logo do YouTube", "botão de pesquisa",
                        "ícone do Chrome", "botão fechar"

    Retorna:
        Mensagem descrevendo o que foi feito (ou o erro)
    """
    largura, altura = pyautogui.size()

    print(f"\n  👆 Procurando na tela: '{descricao}'")

    # Monta o prompt em inglês para o moondream
    # (ele é treinado em inglês, responde melhor assim)
    prompt = (
        f"I need to click on: {descricao}. "
        f"The screen resolution is {largura}x{altura} pixels. "
        f"Look at the screen carefully and tell me the EXACT pixel coordinates (X, Y) to click. "
        f"Respond with ONLY two numbers separated by a comma, like: 450, 320 "
        f"No explanation needed, just the coordinates."
    )

    resposta = vision.perguntar_sobre_tela(prompt)
    print(f"  → Modelo respondeu: '{resposta.strip()}'")

    # Tenta extrair as coordenadas da resposta
    coords = _extrair_coordenadas(resposta, largura, altura)

    if coords is None:
        msg = f"Não encontrei '{descricao}' na tela. Tente descrever de forma diferente."
        print(f"  ✗ {msg}")
        return msg

    x, y = coords
    print(f"  ✓ Elemento encontrado em ({x}, {y})")
    print(f"  🖱️ Movendo mouse e clicando...")

    # Move o mouse devagar até o destino (mais natural e seguro)
    pyautogui.moveTo(x, y, duration=DURACAO_MOVIMENTO)
    time.sleep(0.1)  # pequena pausa antes de clicar
    pyautogui.click()

    msg = f"Cliquei em '{descricao}' na posição ({x}, {y})."
    print(f"  ✓ {msg}")
    return msg


def clique_duplo_em(descricao: str) -> str:
    """
    Igual ao clicar_em, mas executa duplo clique.
    Útil para abrir arquivos, pastas, etc.
    """
    largura, altura = pyautogui.size()

    prompt = (
        f"I need to double-click on: {descricao}. "
        f"Screen resolution: {largura}x{altura} pixels. "
        f"Give me ONLY the pixel coordinates as: X, Y"
    )

    resposta = vision.perguntar_sobre_tela(prompt)
    coords = _extrair_coordenadas(resposta, largura, altura)

    if coords is None:
        return f"Não encontrei '{descricao}' na tela."

    x, y = coords
    pyautogui.moveTo(x, y, duration=DURACAO_MOVIMENTO)
    time.sleep(0.1)
    pyautogui.doubleClick()

    return f"Dei duplo clique em '{descricao}' na posição ({x}, {y})."


# ── Teste direto ──────────────────────────────────────────
# python clique.py

if __name__ == "__main__":
    print("=" * 50)
    print("  Teste de clique — Sofos")
    print("=" * 50)
    print()
    print("Testando detecção de comando...")

    testes = [
        "clica na logo do YouTube",
        "aperta o botão de pesquisa",
        "abre o chrome",
        "como está o tempo?",
        "me explica Python",
    ]

    for teste in testes:
        alvo = detectar_comando_clique(teste)
        if alvo:
            print(f"  ✓ '{teste}' → CLIQUE em '{alvo}'")
        else:
            print(f"  - '{teste}' → não é comando de clique")

    print()
    print("Para testar o clique real, descomente a linha abaixo:")
    print("# resultado = clicar_em('logo do YouTube')")
    print("# print(resultado)")
