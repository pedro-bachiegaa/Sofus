# ============================================================
#  VISION.PY — Captura de tela + Visão com Ollama
# ============================================================

import os
import base64
import io
import re
import time

import mss
from PIL import Image
import ollama
from dotenv import load_dotenv

load_dotenv()

import groq_chaves  # depois do load_dotenv: config lê o .env ao ser importado

MODELO_VISAO  = os.getenv("OLLAMA_VISION_MODEL", "moondream")
OLLAMA_HOST   = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")
QUALIDADE_JPEG = int(os.getenv("VISAO_QUALIDADE", "70"))
LARGURA_MAX    = int(os.getenv("VISAO_LARGURA_MAX", "1000"))

# Visão em nuvem (Groq): com GROQ_API_KEY a captura de tela é ENVIADA pro
# Groq pra ser analisada (ver quem chama: só roda depois do pedido do
# usuário e, pro clique, depois do "sim" do Permission Manager). Sem chave,
# volta pro Ollama local. VISAO_NUVEM=false força o Ollama mesmo com chave.
GROQ_API_KEY      = os.getenv("GROQ_API_KEY", "")
GROQ_MODELO_VISAO = os.getenv("GROQ_VISION_MODEL", "qwen/qwen3.8-27b")
GROQ_ATIVO        = bool(GROQ_API_KEY) and os.getenv("VISAO_NUVEM", "true").lower() == "true"
# Pra achar onde clicar a imagem vai maior que na descrição geral: ícone
# pequeno some quando a tela é reduzida demais.
LARGURA_LOCALIZAR = int(os.getenv("VISAO_LARGURA_LOCALIZAR", "1280"))


def capturar_tela(monitor_numero: int = 1) -> Image.Image:
    with mss.mss() as sct:
        monitor = sct.monitors[monitor_numero]
        screenshot = sct.grab(monitor)
    return Image.frombytes("RGB", screenshot.size, screenshot.rgb)


def retangulos_do_sofos() -> list[tuple[int, int, int, int]]:
    """(esq, topo, dir, base) das janelas visíveis DESTE processo (widget,
    mascote), em coordenadas da tela. O que o Sofos escreve nelas (inclusive
    o comando "clica em X" que acabou de receber) não pode ser alvo de clique
    nem entrar na imagem que o modelo de visão enxerga — já clicou no
    próprio texto do chat por isso."""
    try:
        import win32gui
        import win32process
    except ImportError:
        return []
    meu_pid = os.getpid()
    achadas = []

    def _callback(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and not win32gui.IsIconic(hwnd):
            if win32process.GetWindowThreadProcessId(hwnd)[1] == meu_pid:
                esq, topo, dir_, base = win32gui.GetWindowRect(hwnd)
                if dir_ - esq > 20 and base - topo > 20:
                    achadas.append((esq, topo, dir_, base))
        return True

    win32gui.EnumWindows(_callback, None)
    return achadas


def _cobrir_janelas_do_sofos(imagem: Image.Image, monitor_numero: int = 1) -> Image.Image:
    """Pinta de preto, na captura, as janelas do próprio Sofos."""
    from PIL import ImageDraw
    with mss.mss() as sct:
        monitor = sct.monitors[monitor_numero]
    desenho = ImageDraw.Draw(imagem)
    for esq, topo, dir_, base in retangulos_do_sofos():
        desenho.rectangle((esq - monitor["left"], topo - monitor["top"], dir_ - monitor["left"], base - monitor["top"]), fill=(0, 0, 0))
    return imagem


def capturar_regiao(esquerda: int, topo: int, largura: int, altura: int) -> Image.Image:
    regiao = {"left": esquerda, "top": topo, "width": largura, "height": altura}
    with mss.mss() as sct:
        screenshot = sct.grab(regiao)
    return Image.frombytes("RGB", screenshot.size, screenshot.rgb)


def _redimensionar_se_necessario(imagem: Image.Image) -> Image.Image:
    largura_original, altura_original = imagem.size
    if largura_original <= LARGURA_MAX:
        return imagem
    proporcao = LARGURA_MAX / largura_original
    nova_altura = int(altura_original * proporcao)
    imagem_reduzida = imagem.resize((LARGURA_MAX, nova_altura), Image.LANCZOS)
    print(f"  → Imagem redimensionada: {largura_original}x{altura_original} → {LARGURA_MAX}x{nova_altura}")
    return imagem_reduzida


def _imagem_para_base64(imagem: Image.Image) -> str:
    buffer = io.BytesIO()
    imagem.save(buffer, format="JPEG", quality=QUALIDADE_JPEG)
    return base64.b64encode(buffer.getvalue()).decode("utf-8")


def _perguntar_groq(pergunta: str, imagem_base64: str, max_tokens: int = 700) -> str:
    """Manda a imagem (JPEG em base64) + pergunta pro modelo de visão do Groq.
    Espera e tenta de novo no limite de uso (429) do plano gratuito."""
    corpo = {
        "model": GROQ_MODELO_VISAO,
        "max_tokens": max_tokens,
        "temperature": 0,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": pergunta},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{imagem_base64}"}},
        ]}],
    }
    for tentativa in range(4):
        resposta = groq_chaves.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Content-Type": "application/json"},
            json=corpo, timeout=90,
        )
        if resposta.status_code == 429 and tentativa < 3:
            espera = float(resposta.headers.get("retry-after", 5 * (tentativa + 1)))
            time.sleep(min(espera, 30))
            continue
        resposta.raise_for_status()
        return resposta.json()["choices"][0]["message"]["content"].strip()
    raise RuntimeError("Groq sem resposta (limite de uso).")


def localizar_na_tela(descricao: str, monitor_numero: int = 1):
    """Acha o centro de um elemento da tela pela descrição. Devolve
    (x, y, largura_img, altura_img) — x/y em pixels da IMAGEM enviada, que
    quem chama converte pro tamanho real da tela — ou None se não achou.
    Só com visão em nuvem (o moondream local não aponta pixel)."""
    imagem = _cobrir_janelas_do_sofos(capturar_tela(monitor_numero), monitor_numero)
    if imagem.width > LARGURA_LOCALIZAR:
        imagem = imagem.resize((LARGURA_LOCALIZAR, int(imagem.height * LARGURA_LOCALIZAR / imagem.width)), Image.LANCZOS)
    largura, altura = imagem.size
    pergunta = (
        f"This screenshot is {largura}x{altura} pixels. Find this on the screen: {descricao}. "
        f"Give the pixel coordinates (x, y) of its center, measured in this image. "
        f'Answer ONLY JSON like {{"x": 120, "y": 340}}. '
        f'If it is not visible on the screen, answer {{"x": null, "y": null}}.'
    )
    resposta = _perguntar_groq(pergunta, _imagem_para_base64(imagem), max_tokens=60)
    print(f"  → Modelo respondeu: {resposta!r}")
    achado = re.search(r'"x"\s*:\s*(\d+(?:\.\d+)?)\s*,\s*"y"\s*:\s*(\d+(?:\.\d+)?)', resposta)
    if not achado:
        return None
    x, y = float(achado.group(1)), float(achado.group(2))
    if not (0 <= x <= largura and 0 <= y <= altura):
        return None
    return x, y, largura, altura


def confirmar_elemento_em(descricao: str, x: int, y: int, monitor_numero: int = 1) -> bool:
    """Segunda olhada antes de clicar: recorta a tela em volta de (x, y),
    marca o ponto com um círculo vermelho e pergunta se ele está em cima do
    elemento. Responder sim/não sobre um recorte erra bem menos que apontar
    pixel na tela inteira (medido: ~200 px de erro médio nesta). Qualquer
    falha conta como "não confirmou"."""
    try:
        from PIL import ImageDraw
        tela = _cobrir_janelas_do_sofos(capturar_tela(monitor_numero), monitor_numero)
        meia_l, meia_a = 240, 160
        esq = max(0, min(int(x) - meia_l, tela.width - 2 * meia_l))
        topo = max(0, min(int(y) - meia_a, tela.height - 2 * meia_a))
        recorte = tela.crop((esq, topo, min(tela.width, esq + 2 * meia_l), min(tela.height, topo + 2 * meia_a)))
        px, py = int(x) - esq, int(y) - topo
        ImageDraw.Draw(recorte).ellipse((px - 14, py - 14, px + 14, py + 14), outline=(255, 0, 0), width=3)
        resposta = _perguntar_groq(
            f'The red circle marks a point on a computer screen. Is the red circle on or inside '
            f'this element: "{descricao}"? Answer only YES or NO.',
            _imagem_para_base64(recorte), max_tokens=5,
        )
        print(f"  → Verificação do ponto ({x}, {y}): {resposta!r}")
        return resposta.strip().upper().startswith(("YES", "SIM"))
    except Exception as e:
        print(f"  ✗ Verificação falhou: {e}")
        return False


def perguntar_sobre_tela(pergunta: str, monitor_numero: int = 1) -> str:
    print(f"\n  📸 Capturando tela (monitor {monitor_numero})...")
    imagem = capturar_tela(monitor_numero)
    imagem = _redimensionar_se_necessario(imagem)
    imagem_base64 = _imagem_para_base64(imagem)
    largura, altura = imagem.size
    print(f"  ✓ Tela capturada ({largura}x{altura} px)")
    if GROQ_ATIVO:
        print(f"  🤖 Perguntando ao {GROQ_MODELO_VISAO} (Groq)...")
        try:
            return _perguntar_groq(pergunta, imagem_base64)
        except Exception as e:
            print(f"  ✗ Groq falhou ({e}); tentando o Ollama local...")
    print(f"  🤖 Perguntando ao {MODELO_VISAO}...")

    try:
        cliente = ollama.Client(host=OLLAMA_HOST)
        resposta = cliente.chat(
            model=MODELO_VISAO,
            messages=[
                {
                    "role": "user",
                    "content": pergunta,
                    "images": [imagem_base64],
                }
            ]
        )
        texto_resposta = resposta["message"]["content"]
        print(f"  ✓ Resposta recebida ({len(texto_resposta)} chars)")
        return texto_resposta

    except Exception as e:
        erro = f"Erro ao consultar o Ollama: {e}"
        print(f"  ✗ {erro}")
        if "model" in str(e).lower():
            print(f"  💡 Dica: rode 'ollama pull {MODELO_VISAO}' no terminal")
        return erro


def perguntar_sobre_imagem(imagem: Image.Image, pergunta: str) -> str:
    imagem = _redimensionar_se_necessario(imagem)
    imagem_base64 = _imagem_para_base64(imagem)
    if GROQ_ATIVO:
        try:
            return _perguntar_groq(pergunta, imagem_base64)
        except Exception as e:
            print(f"  ✗ Groq falhou ({e}); tentando o Ollama local...")
    try:
        cliente = ollama.Client(host=OLLAMA_HOST)
        resposta = cliente.chat(
            model=MODELO_VISAO,
            messages=[{"role": "user", "content": pergunta, "images": [imagem_base64]}]
        )
        return resposta["message"]["content"]
    except Exception as e:
        return f"Erro: {e}"


if __name__ == "__main__":
    print("=" * 50)
    print("  Teste de visão — Sofos")
    print("=" * 50)

    resposta = perguntar_sobre_tela(
        "Describe everything you see on the screen in detail. "
        "What apps are open? What text is visible? "
        "What is the main content on screen?"
    )

    print("\n" + "─" * 50)
    print("📋 Resposta da IA:")
    print("─" * 50)
    print(resposta)
