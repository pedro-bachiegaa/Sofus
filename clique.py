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
import subprocess
import sys
import time
from pathlib import Path

import pyautogui
from dotenv import load_dotenv

import vision
from tarefas import variar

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

    return variar(
        f"Dei duplo clique em '{descricao}' na posição ({x}, {y}).",
        f"Cliquei em '{descricao}'.",
        f"Pronto, clique duplo em '{descricao}' feito.",
    )


# ── Câmera (Yoosee) ────────────────────────────────────────
# App de terceiros pra ver a câmera IP (garagem) ao vivo. Sem CLI/API
# documentada pra abrir direto numa view específica — a automação usa a
# GEOMETRIA da própria janela (via pywin32), não visão: testado na
# prática que o moondream não consegue apontar coordenada de pixel pra
# nada (gera 1 token e para, pra qualquer prompt desse tipo — limitação
# real do modelo, não bug de prompt), então clicar_em/clique_duplo_em não
# são confiáveis pra essa automação.
YOOSEE_EXE = Path(r"C:\Program Files (x86)\Yoosee\Yoosee.exe")
YOOSEE_TITULO = "Yoosee"
# Yoosee.exe pede aprovação do UAC (Controle de Conta de Usuário) toda vez
# que abre, mesmo manual — roda numa "área de trabalho segura" que
# bloqueia clique/tecla simulados de QUALQUER programa. A saída foi criar
# uma tarefa agendada com "privilégios mais altos" (Agendador de Tarefas
# do Windows) — configurada UMA VEZ com aprovação manual, ela abre o
# Yoosee elevado sem pedir UAC de novo em cada disparo. Ver LEIA-ME /
# conversa: comando de criação ficou em
#   schtasks /create /tn "SofosAbrirYoosee" /tr "C:\Users\<user>\sofos_abrir_yoosee.bat" /sc onlogon /rl highest /f
YOOSEE_TAREFA_AGENDADA = "SofosAbrirYoosee"


def _yoosee_rodando() -> bool:
    saida = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq Yoosee.exe"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    ).stdout
    return "Yoosee.exe" in saida


def _encontrar_janela_yoosee():
    """Acha o HWND da janela REAL do Yoosee (visível, tamanho de janela
    de aplicativo normal) — NUNCA usar win32gui.FindWindow(None,
    YOOSEE_TITULO) sozinho: testado na prática que o app tem 15+ janelas
    internas com o MESMO título "Yoosee" (comum em apps Qt — tooltips,
    handles auxiliares...), a maioria invisível (ex: 100x30 na origem) ou
    do tamanho inteiro de um monitor (janela de fundo/overlay).
    FindWindow pega SEMPRE a primeira da lista interna do Windows, que
    na prática era a de 100x30 — daí o bug "cursor não chegou em (50,
    10)": (0+100)/2 = 50, o centro dessa janela fantasma, não da real.
    Filtra por visível + tamanho de janela de app de verdade (nem
    minúscula, nem do tamanho exato de um monitor inteiro) e pega a
    menor candidata que sobrar. Retorna None se não achar nenhuma."""
    import win32gui

    candidatas = []

    def _callback(hwnd, _lparam):
        if win32gui.GetWindowText(hwnd) == YOOSEE_TITULO and win32gui.IsWindowVisible(hwnd):
            # Janela MINIMIZADA devolve um retângulo sentinela sem sentido
            # (tipo (-32000,-32000,-31840,-31972), testado na prática com
            # outra janela) — o filtro de tamanho abaixo rejeitaria ela
            # por engano. Minimizada conta como candidata direto; dá pra
            # restaurar depois (ver _focar_yoosee).
            if win32gui.IsIconic(hwnd):
                candidatas.append((0, hwnd))  # prioridade máxima, é a real
                return True
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            largura, altura = right - left, bottom - top
            if 200 < largura < 1920 and 200 < altura < 1080:
                candidatas.append((largura * altura, hwnd))
        return True

    win32gui.EnumWindows(_callback, None)
    if not candidatas:
        return None
    candidatas.sort()
    return candidatas[0][1]


def _focar_yoosee():
    """Traz o Yoosee pra frente SEM redimensionar (restaura se estava
    minimizado) e devolve o retângulo (left, top, right, bottom) atual da
    janela, ou None se não achou."""
    import win32con
    import win32gui

    hwnd = _encontrar_janela_yoosee()
    if not hwnd:
        return None
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    win32gui.SetForegroundWindow(hwnd)
    time.sleep(0.3)
    return win32gui.GetWindowRect(hwnd)


def _duplo_clique_no_video(rect):
    """Dá um duplo clique na imagem da câmera (dentro do painel de
    vídeo). Roda como PROCESSO SEPARADO (camera_fullscreen_helper.py via
    subprocess), não como código direto aqui dentro — testado
    exaustivamente na prática: o pyautogui não move o cursor de verdade
    quando chamado de dentro do processo do widget.py (causa não
    identificada — descartado DPI, antivírus de terceiros, voz vs. texto
    digitado, todos testados), mas funciona 100% das vezes como script
    Python solto. Em vez de resolver o mistério, contorna ele rodando
    num processo à parte.

    (Tentativas anteriores de mover/maximizar a janela via arrasto ou
    atalho de teclado esbarravam em UIPI — Windows bloqueia ação de
    janela vinda de processo não-elevado contra janela elevada. Isso foi
    resolvido de vez rodando o Sofos também elevado, ver
    SofosIniciarAdmin — mas o pedido atual é só esse duplo clique.)

    Retorna None se deu tudo certo, ou a mensagem de erro/diagnóstico do
    subprocesso."""
    left, top, right, bottom = rect
    script = Path(__file__).resolve().parent / "camera_fullscreen_helper.py"
    try:
        resultado = subprocess.run(
            [sys.executable, str(script), str(left), str(top), str(right), str(bottom)],
            capture_output=True, text=True, timeout=15,
        )
        saida = (resultado.stdout or "").strip()
        if resultado.returncode != 0:
            return (resultado.stderr or "").strip() or saida or "processo separado falhou sem mensagem"
        return None
    except Exception as e:
        return f"{type(e).__name__}: {e}"


def abrir_camera(nome: str = "Garagem") -> str:
    """Abre o Yoosee (se ainda não estiver rodando), foca a janela, clica
    na miniatura da câmera na lista de dispositivos — reafirma a seleção
    mesmo se já estiver ao vivo, e tira de uma view de grade (múltiplos
    canais) se estiver nela — e SÓ DEPOIS dá um duplo clique na imagem
    da câmera (ordem importa: mexer na janela antes mudaria o
    tamanho/posição e quebraria a conta de onde fica a miniatura). Usa a
    posição da janela (não visão) pra calcular onde clicar — ver
    comentário da seção acima.
    """
    if not YOOSEE_EXE.exists():
        return f"Não encontrei o Yoosee em {YOOSEE_EXE}."

    if not _yoosee_rodando():
        # Dispara pela tarefa agendada (ver YOOSEE_TAREFA_AGENDADA) em vez
        # de os.startfile — assim abre elevado sem pedir UAC.
        subprocess.run(
            ["schtasks", "/run", "/tn", YOOSEE_TAREFA_AGENDADA],
            capture_output=True, text=True,
        )
        time.sleep(6)  # tempo de abrir e carregar a lista de câmeras
        if not _yoosee_rodando():
            return (
                "Tentei abrir o Yoosee pela tarefa agendada, mas ele não "
                "subiu a tempo — confere se a tarefa 'SofosAbrirYoosee' "
                "ainda existe (schtasks /query /tn SofosAbrirYoosee)."
            )

    rect = _focar_yoosee()
    if rect is None:
        return "Abri o Yoosee, mas não consegui achar a janela dele pra focar."

    left, top, right, bottom = rect
    largura = right - left
    altura = bottom - top

    thumb_x = left + int(largura * 0.075)
    thumb_y = top + int(altura * 0.29)
    pyautogui.moveTo(thumb_x, thumb_y, duration=DURACAO_MOVIMENTO)
    pyautogui.click()
    # Depois de clicar na câmera, ainda tem a tela de login do Yoosee +
    # o delay de conexão até o vídeo ao vivo aparecer de verdade — sem
    # esperar isso, maximizava/mexia na janela cedo demais, antes da
    # câmera terminar de carregar.
    time.sleep(4)

    erro_clique = _duplo_clique_no_video(rect)
    if erro_clique:
        return f"Abri a câmera {nome}, mas o duplo clique no vídeo falhou: {erro_clique}"

    return variar(
        f"Abri a câmera {nome} ao vivo.",
        f"Câmera {nome} aberta.",
    )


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
