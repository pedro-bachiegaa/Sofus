# ============================================================
#  DOMINO.PY — Contador de peças de dominó pela webcam
# ============================================================
#
#  Não é sobre jogar — é sobre reconhecer as peças que aparecem na
#  imagem da câmera (mesa/webcam.py) e manter uma contagem
#  acumulada de quais números já saíram, pra ajudar a deduzir o
#  que ainda tá na mão dos outros jogadores ou no monte.
#
#  Visão computacional clássica (contorno + contagem de blobs),
#  sem modelo treinado — peça de dominó tem contraste alto de
#  propósito (fundo claro, pontos escuros), então dá pra resolver
#  sem IA. Ponto fraco esperado: os limiares abaixo (áreas,
#  proporções, threshold de cor) foram calibrados no chute, sem
#  peças reais na frente da câmera ainda — quase certo que vão
#  precisar de ajuste ao vivo com o tabuleiro de verdade.
#
#  AVISO DE ENQUADRAMENTO: isto conta TUDO que parecer peça de
#  dominó na imagem — inclusive a sua própria mão, se a câmera
#  enxergar ela. A câmera precisa estar posicionada de forma a ver
#  só as peças jogadas (a mesa central), não a sua mão — isso é
#  enquadramento físico, não tem como resolver em código.

import time

import cv2
import numpy as np

# ── Detecção de peça (retângulo claro sobre a mesa) ─────────
LIMIAR_BINARIZACAO = 150  # 0-255 — acima disso conta como "peça" (clara)
AREA_MIN_PECA = 800  # px² — descarta ruído pequeno
AREA_MAX_PECA = 40000  # px² — descarta regiões claras grandes demais (não é peça)
PROPORCAO_MIN_PECA = 1.7  # peça de dominó é ~2x mais comprida que larga (a maioria dos jogos é exatamente 2:1)
PROPORCAO_MAX_PECA = 2.3
# Uma peça de verdade é um retângulo SÓLIDO — a área do contorno preenche
# quase toda a área do próprio retângulo mínimo em volta dela. Objetos como
# borda de tapete, fio, alça de mochila ou moldura de porta podem cair na
# faixa de proporção acima só pelo formato da caixa delimitadora, mas o
# contorno real deles é bem mais "vazado" (uma linha fina, não uma forma
# cheia) — testado ao vivo: sem esse filtro, esses objetos continuavam
# virando "peça" mesmo já filtrando por saturação de cor.
PREENCHIMENTO_MIN_PECA = 0.85  # área do contorno / área do retângulo mínimo
# Peça de dominó é branca/creme — saturação baixa (quase cinza). Pele,
# mesmo clara, tem saturação bem mais alta nesse canal HSV. Testado ao
# vivo: sem esse filtro, mexer a mão na frente da câmera criava várias
# "peças" falsas — o threshold de brilho sozinho não distinguia.
SATURACAO_MAX_PECA = 60  # 0-255 (canal S do HSV)
# Com o ambiente escuro (luz apagada, câmera compensando com ganho alto),
# o ruído do sensor cria pontinhos de brilho aleatórios que por acaso caem
# dentro da faixa de proporção/saturação de uma peça — testado ao vivo:
# sala escura gerou 4 "peças" fantasma, todas lendo 0|0 (ruído não forma
# pontos de verdade), sobre um vídeo que aparecia praticamente preto. Sem
# brilho suficiente na cena, não dá pra confiar em nenhuma detecção.
BRILHO_MINIMO_CENA = 40  # 0-255 — média de brilho do frame inteiro

# ── Contagem de pontos (blobs escuros dentro de cada metade) ─
LIMIAR_PONTO = 90  # 0-255 — abaixo disso conta como "ponto" (escuro)
AREA_MIN_PONTO_RATIO = 0.01  # fração da área da metade da peça
AREA_MAX_PONTO_RATIO = 0.12
CIRCULARIDADE_MIN_PONTO = 0.55  # 4*pi*area/perimetro² — 1.0 é círculo perfeito

# ── Rastreamento entre frames (pra não recontar a mesma peça) ─
DISTANCIA_MESMA_PECA_PX = 40  # centros mais próximos que isso = mesma peça
FRAMES_PARA_CONFIRMAR = 8  # precisa aparecer estável por N frames pra contar


def _detectar_retangulos_peca(frame_cinza, canal_saturacao):
    _, binaria = cv2.threshold(frame_cinza, LIMIAR_BINARIZACAO, 255, cv2.THRESH_BINARY)
    binaria = cv2.morphologyEx(binaria, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    contornos, _ = cv2.findContours(binaria, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    retangulos = []
    for contorno in contornos:
        area = cv2.contourArea(contorno)
        if area < AREA_MIN_PECA or area > AREA_MAX_PECA:
            continue

        rect = cv2.minAreaRect(contorno)
        (_, _), (largura, altura), _ = rect
        lado_curto, lado_longo = sorted([largura, altura])
        if lado_curto < 1:
            continue

        proporcao = lado_longo / lado_curto
        if not (PROPORCAO_MIN_PECA <= proporcao <= PROPORCAO_MAX_PECA):
            continue

        area_retangulo = largura * altura
        if area_retangulo < 1 or (area / area_retangulo) < PREENCHIMENTO_MIN_PECA:
            continue

        mascara_contorno = np.zeros(frame_cinza.shape, dtype=np.uint8)
        cv2.drawContours(mascara_contorno, [contorno], -1, 255, -1)
        saturacao_media = cv2.mean(canal_saturacao, mask=mascara_contorno)[0]
        if saturacao_media > SATURACAO_MAX_PECA:
            continue

        retangulos.append(rect)

    return retangulos


def _recortar_peca_endireitada(frame, rect):
    # cv2.minAreaRect's `angle` tem convenção que varia entre versões do
    # OpenCV (nem sempre "largura" é o lado comprido) — girar o frame
    # inteiro por esse ângulo e assumir qual eixo virou horizontal dava
    # recorte errado (testado: cortava metade da peça fora). Em vez disso,
    # pega os 4 cantos da caixa (cv2.boxPoints, sempre em ordem cíclica) e
    # faz um warp de perspectiva direto pros 4 cantos de um retângulo
    # deitado do tamanho certo — não depende de interpretar o ângulo.
    (_, _), (largura, altura), _ = rect
    lado_curto, lado_longo = sorted([largura, altura])
    if lado_curto < 1:
        return None

    largura_saida = max(int(lado_longo), 1)
    altura_saida = max(int(lado_curto), 1)

    caixa = cv2.boxPoints(rect).astype("float32")
    lado_01 = np.linalg.norm(caixa[0] - caixa[1])
    lado_12 = np.linalg.norm(caixa[1] - caixa[2])

    if lado_01 > lado_12:
        # caixa[0]->caixa[1] já é o lado comprido (horizontal no destino).
        destino = np.array(
            [[0, 0], [largura_saida - 1, 0], [largura_saida - 1, altura_saida - 1], [0, altura_saida - 1]],
            dtype="float32",
        )
    else:
        # caixa[0]->caixa[1] é o lado curto — o comprido é caixa[1]->caixa[2].
        destino = np.array(
            [[0, altura_saida - 1], [0, 0], [largura_saida - 1, 0], [largura_saida - 1, altura_saida - 1]],
            dtype="float32",
        )

    matriz = cv2.getPerspectiveTransform(caixa, destino)
    recorte = cv2.warpPerspective(frame, matriz, (largura_saida, altura_saida))
    return recorte


def _contar_pontos_metade(metade_cinza):
    if metade_cinza.size == 0:
        return 0

    _, binaria = cv2.threshold(metade_cinza, LIMIAR_PONTO, 255, cv2.THRESH_BINARY_INV)
    contornos, _ = cv2.findContours(binaria, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    area_metade = metade_cinza.shape[0] * metade_cinza.shape[1]
    area_min = area_metade * AREA_MIN_PONTO_RATIO
    area_max = area_metade * AREA_MAX_PONTO_RATIO

    pontos = 0
    for contorno in contornos:
        area = cv2.contourArea(contorno)
        if area < area_min or area > area_max:
            continue
        perimetro = cv2.arcLength(contorno, True)
        if perimetro == 0:
            continue
        circularidade = 4 * np.pi * area / (perimetro * perimetro)
        if circularidade >= CIRCULARIDADE_MIN_PONTO:
            pontos += 1

    return min(pontos, 6)


def cena_esta_escura(frame_bgr) -> bool:
    cinza = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    return bool(cv2.mean(cinza)[0] < BRILHO_MINIMO_CENA)


def detectar_pecas(frame_bgr):
    """Devolve uma lista de peças detectadas neste frame: cada uma com
    centro (pra rastrear entre frames), os 4 cantos (pra desenhar o
    contorno) e a leitura das duas metades (0-6 cada)."""
    cinza = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    if cv2.mean(cinza)[0] < BRILHO_MINIMO_CENA:
        return []

    canal_saturacao = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)[:, :, 1]
    retangulos = _detectar_retangulos_peca(cinza, canal_saturacao)

    pecas = []
    for rect in retangulos:
        recorte = _recortar_peca_endireitada(cinza, rect)
        if recorte is None or recorte.shape[1] < 10:
            continue

        meio = recorte.shape[1] // 2
        metade_a = _contar_pontos_metade(recorte[:, :meio])
        metade_b = _contar_pontos_metade(recorte[:, meio:])

        (cx, cy), _, _ = rect
        pecas.append(
            {
                "centro": (cx, cy),
                "caixa": cv2.boxPoints(rect),
                "metade_a": metade_a,
                "metade_b": metade_b,
            }
        )

    return pecas


def _distancia(p1, p2):
    return ((p1[0] - p2[0]) ** 2 + (p1[1] - p2[1]) ** 2) ** 0.5


class RastreadorDomino:
    """Mantém a contagem acumulada de peças já vistas — uma peça só entra
    na contagem depois de aparecer estável (mesma posição, mesma leitura)
    por FRAMES_PARA_CONFIRMAR frames seguidos, pra ignorar ruído de mão
    passando na frente ou peça ainda sendo colocada/ajustada na mesa."""

    def __init__(self):
        self.reset()

    def reset(self):
        self._candidatos = []  # [{centro, metade_a, metade_b, frames_vistos}]
        self._confirmadas = []  # mesma forma, já contam pra tally

    def atualizar(self, deteccoes):
        candidatos_novos = []
        usados = set()

        for deteccao in deteccoes:
            # já confirmada? só atualiza a posição, não conta de novo.
            if any(_distancia(deteccao["centro"], c["centro"]) < DISTANCIA_MESMA_PECA_PX for c in self._confirmadas):
                continue

            correspondente = None
            for i, candidato in enumerate(self._candidatos):
                if i in usados:
                    continue
                if _distancia(deteccao["centro"], candidato["centro"]) < DISTANCIA_MESMA_PECA_PX:
                    correspondente = (i, candidato)
                    break

            if correspondente:
                i, candidato = correspondente
                usados.add(i)
                candidato["centro"] = deteccao["centro"]
                candidato["frames_vistos"] += 1
                candidatos_novos.append(candidato)
                if candidato["frames_vistos"] >= FRAMES_PARA_CONFIRMAR:
                    self._confirmadas.append(candidato)
            else:
                candidatos_novos.append({**deteccao, "frames_vistos": 1})

        self._candidatos = [c for c in candidatos_novos if c["frames_vistos"] < FRAMES_PARA_CONFIRMAR]

    def pecas_confirmadas(self):
        return list(self._confirmadas)

    def contagem_por_numero(self):
        contagem = {n: 0 for n in range(7)}
        for peca in self._confirmadas:
            contagem[peca["metade_a"]] += 1
            contagem[peca["metade_b"]] += 1
        return contagem

    def total_pecas(self):
        return len(self._confirmadas)
