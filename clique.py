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

import json
import os
import re
import subprocess
import time
import unicodedata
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

    # Gatilhos mais longos primeiro e só como palavra inteira: senão "clicar"
    # casava "clica" e sobrava "r no personalização" como alvo.
    for gatilho in sorted(GATILHOS_CLIQUE, key=len, reverse=True):
        achado = re.search(rf"\b{re.escape(gatilho)}\b", texto_lower)
        if achado:
            # Pega tudo que vem depois da palavra gatilho
            alvo = texto[achado.end():].strip()

            # Remove preposições do início ("no", "na", "o", "a", etc.)
            for prep in PREPOSICOES:
                if alvo.lower().startswith(prep):
                    alvo = alvo[len(prep):].strip()

            # Remove ponto de interrogação do final e pedidos de cortesia
            # ("clica nas configurações para mim" → "configurações")
            alvo = alvo.rstrip("?").strip()
            alvo = re.sub(r"\s+(para mim|pra mim|por favor|pfv|pf|agora)\s*$", "", alvo, flags=re.IGNORECASE).strip()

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

# ── Acessibilidade do Windows (UI Automation) ─────────────
# Primeira opção pra achar o que clicar: o próprio Windows diz onde cada
# botão/item está, com posição exata. Os modelos de visão testados (Qwen via
# Groq, moondream) erravam metade dos alvos em tela real (erro médio de
# ~200 px), e clicar errado já abriu o Brave pela barra de tarefas.

_SCRIPT_UIA = Path(__file__).resolve().parent / "ferramentas" / "uia_elementos.ps1"
_TIPOS_INTERATIVOS = {"Button", "ListItem", "MenuItem", "TabItem", "Hyperlink", "CheckBox",
                      "RadioButton", "ComboBox", "Edit", "TreeItem", "SplitButton"}
_PALAVRAS_SOLTAS = {"o", "a", "os", "as", "no", "na", "nos", "nas", "do", "da", "de", "botao", "icone", "aba"}


# Como as pessoas chamam o ícone x como o Windows/o app chama o botão.
_SINONIMOS = {
    "engrenagem": ["configuracoes", "definicoes", "ajustes", "settings"],
    "icone de configuracoes": ["configuracoes", "definicoes", "ajustes"],
    "lupa": ["procurar", "pesquisar", "buscar", "search"],
    "tres pontinhos": ["mais opcoes", "mais"],
    "menu": ["menu", "abrir menu"],
    "x": ["fechar", "close"],
}


def _normalizar(texto: str) -> str:
    """minúsculas, sem acento e sem pontuação — 'Configurações' == 'configuracoes'."""
    sem_acento = "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]+", " ", sem_acento.lower()).strip()


def _elementos_acessiveis() -> list[dict]:
    resultado = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(_SCRIPT_UIA)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )
    saida = resultado.stdout.strip()
    if not saida:
        return []
    dados = json.loads(saida)
    return [dados] if isinstance(dados, dict) else dados


def _pontuar(alvo: str, nome: str) -> float:
    """0 = não bate. Nome idêntico vale mais; depois começa-com, contém e
    todas-as-palavras. Nome curto vale mais que nome comprido que só contém
    o alvo (ex: 'Configurações do Code' > 'Configurações - 1 janela em execução')."""
    if not alvo or not nome:
        return 0.0
    proporcao = len(alvo) / len(nome)
    if nome == alvo:
        return 100.0
    if nome.startswith(alvo):
        return 70.0 + 20.0 * proporcao
    if alvo in nome:
        return 50.0 + 20.0 * proporcao
    palavras = [p for p in alvo.split() if p not in _PALAVRAS_SOLTAS]
    if palavras and all(p in nome.split() for p in palavras):
        return 30.0 + 20.0 * proporcao
    return 0.0


def _localizar_por_acessibilidade(descricao: str):
    """(x, y, nome_do_elemento) do melhor elemento visível que bate com a
    descrição, ou None. Já em pixels da tela — não precisa escalar."""
    alvo = " ".join(p for p in _normalizar(descricao).split() if p not in _PALAVRAS_SOLTAS) or _normalizar(descricao)
    alvos = [alvo, *_SINONIMOS.get(alvo, [])]
    proprias = vision.retangulos_do_sofos()
    candidatos = []
    for el in _elementos_acessiveis():
        if not el.get("ativo", True):
            continue
        # Nunca clica em algo da própria janela do Sofos (o comando que ele
        # acabou de receber aparece escrito lá).
        if any(e <= el["x"] <= d and t <= el["y"] <= b for e, t, d, b in proprias):
            continue
        nome_n = _normalizar(el["nome"])
        pontos = max(_pontuar(a, nome_n) - (0 if a == alvo else 5) for a in alvos)
        if pontos <= 0:
            continue
        if el["tipo"] in _TIPOS_INTERATIVOS:
            pontos += 10  # texto solto só ganha se não houver botão/item com o nome
        candidatos.append(((pontos, -el.get("ordem", 0)), el))
    # Do melhor pro pior: o primeiro que está de fato à vista (não tapado por
    # outra janela) é o escolhido — a lista da acessibilidade inclui janelas
    # que estão atrás de outras.
    for _, el in sorted(candidatos, key=lambda c: c[0], reverse=True):
        if _esta_a_vista(el):
            return el["x"], el["y"], el["nome"]
    return None


def _esta_a_vista(el: dict) -> bool:
    """A janela que está na frente no centro do elemento é a dele?"""
    janela = el.get("janela") or 0
    if not janela:
        return True  # sem como conferir: não descarta
    try:
        import win32con
        import win32gui
        na_frente = win32gui.GetAncestor(win32gui.WindowFromPoint((el["x"], el["y"])), win32con.GA_ROOT)
        return na_frente == janela
    except Exception:
        return True


def _achar_alvo(descricao: str):
    """(x, y, nome_ou_None) de onde clicar, ou None. Ordem: acessibilidade
    do Windows (exata) → visão em nuvem com verificação → moondream local."""
    try:
        achado = _localizar_por_acessibilidade(descricao)
        if achado:
            print(f"  ✓ Achei pela acessibilidade do Windows: '{achado[2]}' em ({achado[0]}, {achado[1]})")
            return achado
        print("  (a acessibilidade do Windows não achou, tentando visão)")
    except Exception as e:
        print(f"  (acessibilidade falhou: {e}; tentando visão)")

    largura, altura = pyautogui.size()
    if vision.GROQ_ATIVO:
        coords = _localizar_na_nuvem(descricao)
        if coords is None:
            return None
        # O modelo erra pra onde aponta com frequência: só clica se uma
        # segunda olhada (um recorte em volta do ponto) confirmar o alvo.
        if not vision.confirmar_elemento_em(descricao, coords[0], coords[1]):
            print(f"  ✗ O recorte em {coords} não confirmou '{descricao}'; não vou clicar às cegas.")
            return None
        return coords[0], coords[1], None

    prompt = (
        f"I need to click on: {descricao}. "
        f"The screen resolution is {largura}x{altura} pixels. "
        f"Look at the screen carefully and tell me the EXACT pixel coordinates (X, Y) to click. "
        f"Respond with ONLY two numbers separated by a comma, like: 450, 320 "
        f"No explanation needed, just the coordinates."
    )
    resposta = vision.perguntar_sobre_tela(prompt)
    print(f"  → Modelo respondeu: '{resposta.strip()}'")
    coords = _extrair_coordenadas(resposta, largura, altura)
    return (coords[0], coords[1], None) if coords else None


def _localizar_na_nuvem(descricao: str):
    """Visão em nuvem (vision.localizar_na_tela): devolve (x, y) já na escala
    da tela real do pyautogui, ou None se não achou. A imagem enviada ao
    modelo é redimensionada, então a coordenada dele precisa ser escalada."""
    achado = vision.localizar_na_tela(descricao)
    if achado is None:
        return None
    x_img, y_img, largura_img, altura_img = achado
    largura, altura = pyautogui.size()
    return round(x_img * largura / largura_img), round(y_img * altura / altura_img)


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
    print(f"\n  👆 Procurando na tela: '{descricao}'")

    achado = _achar_alvo(descricao)
    if achado is None:
        msg = f"Não encontrei '{descricao}' na tela. Tente descrever de forma diferente."
        print(f"  ✗ {msg}")
        return msg

    x, y, nome = achado
    print(f"  ✓ Elemento encontrado em ({x}, {y})")
    print(f"  🖱️ Movendo mouse e clicando...")

    # Move o mouse devagar até o destino (mais natural e seguro)
    pyautogui.moveTo(x, y, duration=DURACAO_MOVIMENTO)
    time.sleep(0.1)  # pequena pausa antes de clicar
    pyautogui.click()

    msg = f"Cliquei em '{nome or descricao}' na posição ({x}, {y})."
    print(f"  ✓ {msg}")
    return msg


def clique_duplo_em(descricao: str) -> str:
    """
    Igual ao clicar_em, mas executa duplo clique.
    Útil para abrir arquivos, pastas, etc.
    """
    achado = _achar_alvo(descricao)
    if achado is None:
        return f"Não encontrei '{descricao}' na tela."

    x, y, nome = achado
    pyautogui.moveTo(x, y, duration=DURACAO_MOVIMENTO)
    time.sleep(0.1)
    pyautogui.doubleClick()

    alvo = nome or descricao
    return variar(
        f"Dei duplo clique em '{alvo}' na posição ({x}, {y}).",
        f"Cliquei em '{alvo}'.",
        f"Pronto, clique duplo em '{alvo}' feito.",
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

# Mesma ideia da tarefa acima, mas pra focar/maximizar a janela do Yoosee
# (ShowWindow/SetForegroundWindow só funcionam contra a janela elevada do
# Yoosee se quem chama TAMBÉM for elevado — UIPI). O widget.py agora roda
# SEM admin (WebView2 quebra clique/teclado se o app roda elevado — ver
# yoosee_focar_helper.py), então esse pedacinho específico virou uma
# tarefa agendada própria, disparada sob demanda:
#   schtasks /create /tn "SofosFocarYoosee" /tr "\"<venv>\python.exe\" \"<pasta do projeto>\yoosee_focar_helper.py\"" /sc onlogon /rl highest /f
YOOSEE_TAREFA_FOCAR = "SofosFocarYoosee"
_RESULTADO_FOCAR_YOOSEE = Path(os.environ.get("TEMP", ".")) / "sofos_focar_yoosee_resultado.txt"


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

    # Atalho mais confiável que o filtro de tamanho: se a janela EM FOCO
    # agora é uma "Yoosee" visível, é ela — sem precisar adivinhar por
    # tamanho. Importa porque depois de _focar_yoosee MAXIMIZAR a janela
    # real, o tamanho dela passa a bater no mesmo filtro que existe pra
    # REJEITAR uma janela fantasma do tamanho do monitor inteiro (testado
    # na prática: sem isso, a busca parava de achar a janela certa assim
    # que ela ficava maximizada — GetForegroundWindow não tem esse problema,
    # ela literalmente ACABOU de ser trazida pro foco por _focar_yoosee).
    foreground = win32gui.GetForegroundWindow()
    if win32gui.GetWindowText(foreground) == YOOSEE_TITULO and win32gui.IsWindowVisible(foreground):
        return foreground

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
            # Limite superior alto de propósito (não mais "< 1920/1080"):
            # uma janela MAXIMIZADA de verdade num monitor comum bate
            # exatamente nesses valores (ou passa um pouco, dependendo da
            # barra de tarefas) — testado na prática, o filtro antigo
            # rejeitava a própria janela real assim que ela maximizava.
            # Ainda exclui janela esticada por VÁRIOS monitores (some
            # 3840+ de largura num setup de dois monitores 1920).
            if 200 < largura <= 2600 and 200 < altura <= 1450:
                candidatas.append((largura * altura, hwnd))
        return True

    win32gui.EnumWindows(_callback, None)
    if not candidatas:
        return None
    candidatas.sort()
    return candidatas[0][1]


def _focar_yoosee():
    """Restaura (se minimizado), MAXIMIZA e traz o Yoosee pra frente.
    Devolve o retângulo (left, top, right, bottom) atual da janela já
    maximizada, ou None se não achou (ou se a tarefa agendada não existe/
    não responde a tempo).

    Duplo clique na imagem só amplia a câmera dentro da janela (sai da
    grade pra visão única) — testado na prática que isso NÃO redimensiona
    a janela do app em si, então "tela cheia" de verdade precisa
    maximizar a janela mesmo, via API do Windows (ShowWindow/
    SetForegroundWindow) — e essas só funcionam contra a janela elevada
    do Yoosee se quem chama TAMBÉM for elevado (UIPI). Antigamente isso
    rodava direto aqui, com o widget.py inteiro elevado — mas WebView2 (a
    UI nova) quebra clique/teclado quando o app roda como Administrador
    (limitação conhecida do Chromium/WebView2, testado na prática), então
    o widget voltou a rodar sem admin. Essa ação específica agora roda
    num processo à parte, elevado, via a tarefa agendada
    YOOSEE_TAREFA_FOCAR — ver yoosee_focar_helper.py pro porquê do
    resultado ir e voltar por um arquivo em vez de subprocess.run direto."""
    hwnd = _encontrar_janela_yoosee()
    if not hwnd:
        return None

    _RESULTADO_FOCAR_YOOSEE.unlink(missing_ok=True)
    subprocess.run(["schtasks", "/run", "/tn", YOOSEE_TAREFA_FOCAR], capture_output=True, text=True)

    for _ in range(24):  # até ~6s esperando a tarefa elevada terminar
        time.sleep(0.25)
        if _RESULTADO_FOCAR_YOOSEE.exists():
            break
    else:
        return None

    conteudo = _RESULTADO_FOCAR_YOOSEE.read_text(encoding="utf-8").strip()
    _RESULTADO_FOCAR_YOOSEE.unlink(missing_ok=True)
    if not conteudo.startswith("OK "):
        return None
    left, top, right, bottom = (int(n) for n in conteudo[3:].split(","))
    return (left, top, right, bottom)


YOOSEE_TAREFA_CLICAR = "SofosClicarYoosee"
_RESULTADO_CLICAR_YOOSEE = Path(os.environ.get("TEMP", ".")) / "sofos_clicar_yoosee_resultado.txt"


def _selecionar_e_abrir_video_yoosee():
    """Clica na miniatura da câmera e dá duplo clique no vídeo pra ver ao
    vivo — via yoosee_camera_helper.py, elevado, mesmo mecanismo de
    tarefa agendada + arquivo de resultado do _focar_yoosee (ver
    yoosee_camera_helper.py pro porquê: mexer o mouse dentro da janela
    elevada do Yoosee só funciona de verdade se quem mexe também for
    elevado — testado na prática depois do widget.py voltar a rodar sem
    admin, o clique simplesmente não acontecia).

    Retorna None se deu tudo certo, ou uma mensagem de erro/diagnóstico."""
    _RESULTADO_CLICAR_YOOSEE.unlink(missing_ok=True)
    subprocess.run(["schtasks", "/run", "/tn", YOOSEE_TAREFA_CLICAR], capture_output=True, text=True)

    for _ in range(40):  # até ~10s (clique + espera de 4s de login/conexão + duplo clique)
        time.sleep(0.25)
        if _RESULTADO_CLICAR_YOOSEE.exists():
            break
    else:
        return "a tarefa elevada não respondeu a tempo"

    conteudo = _RESULTADO_CLICAR_YOOSEE.read_text(encoding="utf-8").strip()
    _RESULTADO_CLICAR_YOOSEE.unlink(missing_ok=True)
    if conteudo == "OK":
        return None
    return conteudo or "processo elevado falhou sem mensagem"


def abrir_camera(nome: str = "Garagem") -> str:
    """Abre o Yoosee (se ainda não estiver rodando), MAXIMIZA a janela e
    foca ela (_focar_yoosee — ordem importa: maximiza primeiro, e só
    então calcula onde clicar com base no retângulo já maximizado, senão
    a miniatura/vídeo ficam nas coordenadas erradas), clica na miniatura
    da câmera na lista de dispositivos — reafirma a seleção mesmo se já
    estiver ao vivo, e tira de uma view de grade (múltiplos canais) se
    estiver nela — e SÓ DEPOIS dá um duplo clique na imagem da câmera.
    Usa a posição da janela (não visão) pra calcular onde clicar — ver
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

    erro_clique = _selecionar_e_abrir_video_yoosee()
    if erro_clique:
        return f"Abri a câmera {nome}, mas não consegui clicar nela: {erro_clique}"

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
