# ============================================================
#  VISION.PY — Captura de tela + Visão com Ollama
# ============================================================

import os
import base64
import io

import mss
from PIL import Image
import ollama
from dotenv import load_dotenv

load_dotenv()

MODELO_VISAO  = os.getenv("OLLAMA_VISION_MODEL", "moondream")
OLLAMA_HOST   = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")
QUALIDADE_JPEG = int(os.getenv("VISAO_QUALIDADE", "70"))
LARGURA_MAX    = int(os.getenv("VISAO_LARGURA_MAX", "1000"))


def capturar_tela(monitor_numero: int = 1) -> Image.Image:
    with mss.mss() as sct:
        monitor = sct.monitors[monitor_numero]
        screenshot = sct.grab(monitor)
    return Image.frombytes("RGB", screenshot.size, screenshot.rgb)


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


def perguntar_sobre_tela(pergunta: str, monitor_numero: int = 1) -> str:
    print(f"\n  📸 Capturando tela (monitor {monitor_numero})...")
    imagem = capturar_tela(monitor_numero)
    imagem = _redimensionar_se_necessario(imagem)
    imagem_base64 = _imagem_para_base64(imagem)
    largura, altura = imagem.size
    print(f"  ✓ Tela capturada ({largura}x{altura} px)")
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
