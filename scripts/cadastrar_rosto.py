"""Cadastra o seu rosto pro Sofos só avisar quando te vir (presenca.py).

Fique sozinho de frente pra webcam e rode:  python scripts\\cadastrar_rosto.py
Na primeira vez baixa os dois modelos do OpenCV (~37 MB). Nenhuma foto é
guardada. Pra voltar a avisar sempre, apague o rosto.npy que ele indica.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
import requests

import presenca

AMOSTRAS = 25
_ZOO = "https://github.com/opencv/opencv_zoo/raw/main/models/"
_BAIXAR = {
    presenca.MODELO_DETECTOR: _ZOO + "face_detection_yunet/face_detection_yunet_2023mar.onnx",
    presenca.MODELO_ROSTO: _ZOO + "face_recognition_sface/face_recognition_sface_2021dec.onnx",
}


def main() -> int:
    presenca.PASTA.mkdir(parents=True, exist_ok=True)
    for destino, url in _BAIXAR.items():
        if destino.exists():
            continue
        print(f"Baixando {destino.name}...")
        resposta = requests.get(url, timeout=120)
        resposta.raise_for_status()
        destino.write_bytes(resposta.content)

    print("Olhe pra câmera e vá virando o rosto um pouco pros lados...")
    amostras = []
    limite = time.monotonic() + 90
    while len(amostras) < AMOSTRAS and time.monotonic() < limite:
        imagem = presenca.quadro()
        if imagem is None:
            print("A webcam não abriu. Feche quem estiver usando ou tire e ponha o cabo USB dela.")
            return 1
        achados = presenca.vetores(imagem)
        if len(achados) == 1:  # com duas pessoas não dá pra saber quem é você
            amostras.append(achados[0])
            print(f"  {len(amostras)}/{AMOSTRAS}")
        time.sleep(0.4)

    if len(amostras) < AMOSTRAS:
        print("Não consegui ver seu rosto o bastante. Acenda a luz e tente de novo.")
        return 1
    np.save(presenca.CADASTRO, np.array(amostras))
    print(f"Pronto. Rosto cadastrado em {presenca.CADASTRO}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
