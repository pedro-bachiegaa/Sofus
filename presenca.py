"""Avisos só com o Pedro na frente da câmera.

O widget entrega todo aviso por aqui: se o rosto dele está cadastrado
(scripts/cadastrar_rosto.py), o aviso fica guardado até a webcam do quarto
reconhecê-lo — assim ninguém mais ouve quem mandou mensagem. Sem cadastro,
tudo sai na hora, como antes. O push do celular não passa por aqui.

Reconhecimento local (OpenCV YuNet + SFace): nenhuma imagem é salva nem sai
da máquina, só os vetores do rosto em %LOCALAPPDATA%\\Sofos\\rosto.
"""

import os
import threading
import time
from pathlib import Path

import cv2
import numpy as np
import requests
import urllib3

PASTA = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "Sofos" / "rosto"
MODELO_DETECTOR = PASTA / "face_detection_yunet_2023mar.onnx"
MODELO_ROSTO = PASTA / "face_recognition_sface_2021dec.onnx"
CADASTRO = PASTA / "rosto.npy"

SEMELHANCA_MINIMA = 0.363  # cosseno; limiar recomendado pelo OpenCV pro SFace
OLHAR_SEGUNDOS = 8  # cada conferida (os primeiros quadros saem escuros)
INTERVALO = 20  # entre conferidas sem te ver; a câmera apaga nesse meio-tempo

# Quem abre a webcam neste PC é o app.py (abrir duas vezes já derrubou o
# processo), então o quadro é pedido a ele.
_URL_QUADRO = "https://127.0.0.1:8000/api/webcam/frame"

_modelos = None


def ativo() -> bool:
    return MODELO_DETECTOR.exists() and MODELO_ROSTO.exists() and CADASTRO.exists()


def vetores(frame) -> list[np.ndarray]:
    """Um vetor normalizado por rosto achado no quadro."""
    global _modelos
    if _modelos is None:
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)  # avisos que parecem erro
        _modelos = (
            cv2.FaceDetectorYN.create(str(MODELO_DETECTOR), "", (320, 320), 0.8),
            cv2.FaceRecognizerSF.create(str(MODELO_ROSTO), ""),
        )
    detector, reconhecedor = _modelos
    detector.setInputSize((frame.shape[1], frame.shape[0]))
    _, rostos = detector.detect(frame)
    if rostos is None:
        return []
    achados = []
    for rosto in rostos:
        vetor = reconhecedor.feature(reconhecedor.alignCrop(frame, rosto)).flatten()
        achados.append(vetor / np.linalg.norm(vetor))
    return achados


def quadro() -> np.ndarray | None:
    try:
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        resposta = requests.get(_URL_QUADRO, verify=False, timeout=12)
        resposta.raise_for_status()
    except requests.ConnectionError:
        import webcam  # app.py fora do ar: a câmera está livre, abre aqui mesmo

        return webcam.capturar_foto()
    except requests.RequestException:
        return None
    return cv2.imdecode(np.frombuffer(resposta.content, np.uint8), cv2.IMREAD_COLOR)


def estou_vendo() -> bool:
    cadastrados = np.load(CADASTRO)
    limite = time.monotonic() + OLHAR_SEGUNDOS
    while time.monotonic() < limite:
        imagem = quadro()
        if imagem is None:  # câmera não abriu: insistir em seguida pode travá-la
            return False
        if any(float(np.max(cadastrados @ v)) >= SEMELHANCA_MINIMA for v in vetores(imagem)):
            return True
        time.sleep(0.5)
    return False


def eh_aviso(texto: str, papel_anterior: str | None) -> bool:
    """Mensagem do banco que o Sofos mandou por conta própria (não é resposta
    a algo que o Pedro escreveu no celular)."""
    return texto.startswith(("💬", "📍")) or papel_anterior != "user"


_trava = threading.Lock()
_guardados: dict = {}  # chave -> função que mostra/fala (aviso repetido não duplica)
_vigiando = False


def entregar(chave: str, aviso) -> None:
    """Roda `aviso()` agora, ou assim que a câmera reconhecer o Pedro."""
    global _vigiando
    if not ativo():
        aviso()
        return
    with _trava:
        _guardados[chave] = aviso
        if _vigiando:
            return
        _vigiando = True
    print("[presença] aviso guardado até eu te ver na câmera")
    threading.Thread(target=_vigiar, daemon=True, name="presenca").start()


def _vigiar() -> None:
    global _vigiando
    while True:
        try:
            visto = estou_vendo()
        except Exception as exc:  # câmera/modelo com problema: segura e tenta de novo
            print(f"[presença] não consegui olhar: {exc}")
            visto = False
        if visto:
            break
        time.sleep(INTERVALO)
    with _trava:
        avisos = list(_guardados.values())
        _guardados.clear()
        _vigiando = False
    for aviso in avisos:
        try:
            aviso()
        except Exception as exc:
            print(f"[presença] falha ao entregar aviso: {exc}")
