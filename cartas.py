# ============================================================
#  CARTAS.PY — Leitor de cartas de baralho (widget)
# ============================================================
#
#  "Aponta a câmera pra carta, Sofos fala o valor" — leitura da
#  MÃO do próprio usuário (não é contador estratégico tipo o
#  dominó). Só valor (A, 2-10, J, Q, K) — sem naipe por enquanto.
#
#  Mesma família de visão computacional clássica do domino.py
#  (contorno + retângulo sólido + perspectiva endireitada), mas
#  o valor de uma carta não dá pra contar feito ponto de dominó —
#  o índice no canto (o número/letra pequena) é um símbolo
#  impresso, cada carta com uma forma diferente. Sem modelo
#  treinado, a única forma robusta sem IA é comparar esse canto
#  contra uma referência tirada do SEU baralho de verdade — por
#  isso o fluxo de calibração (mostra cada uma das 13 cartas uma
#  vez, salva o recorte do canto como molde).
#
#  AVISO: só lê UMA carta por vez (aponta uma carta isolada pra
#  câmera, não a mão inteira em leque) — cartas sobrepostas não
#  têm contorno individual limpo pra detectar. Também não sabe se
#  a carta tá de cabeça pra baixo por engano — confere os 4 cantos
#  procurando onde tem tinta antes de tentar reconhecer.

import time
from pathlib import Path

import cv2
import numpy as np

VALORES = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]

# ── Detecção da carta (retângulo claro sólido) ───────────────
LIMIAR_BINARIZACAO = 150
AREA_MIN_CARTA = 4000
AREA_MAX_CARTA = 150000
# Carta padrão impressa é ~1.4:1 (3.5" x 2.5"), mas segurada na mão (não
# deitada na mesa como a peça de dominó) quase sempre tem alguma
# perspectiva/inclinação em relação à câmera, que encurta um dos lados —
# faixa mais larga que o dominó de propósito.
PROPORCAO_MIN_CARTA = 1.1
PROPORCAO_MAX_CARTA = 1.9
# Medido ao vivo com uma carta de verdade, bem enquadrada, na mão: 0.68.
# Perspectiva (carta não fica plana em relação à câmera, ao contrário da
# peça de dominó deitada na mesa) faz o contorno real virar um trapézio
# dentro do retângulo mínimo — nunca vai chegar perto de 1.0 igual o
# dominó. 0.8 rejeitava até carta bem enquadrada; baixei com folga sob o
# valor medido, mas ainda bem acima do que uma forma não-retangular (fio,
# moldura) costuma dar.
PREENCHIMENTO_MIN_CARTA = 0.6
# Testado ao vivo com pouca luz: a imagem inteira pode sair com uma
# dominante de cor (esverdeada, na captura que vi) por causa do balanço de
# branco automático da câmera compensando o ambiente — um branco "de
# verdade" ainda passa aqui, mas com folga maior que o dominó (que fica
# numa mesa bem iluminada, cenário mais controlado).
SATURACAO_MAX_CARTA = 90

# ── Canto (onde fica o índice de valor impresso) ─────────────
CANTO_LARGURA_RATIO = 0.22
CANTO_ALTURA_RATIO = 0.30
CANTO_TEM_CONTEUDO_RATIO = 0.03  # fração mínima de pixels escuros pra achar que tem símbolo ali
LIMIAR_CONTEUDO_CANTO = 130
TAMANHO_TEMPLATE = (60, 80)  # w, h — todo canto é redimensionado pra isso antes de comparar
PONTUACAO_MINIMA_RECONHECIMENTO = 0.6  # cv2.matchTemplate (TM_CCOEFF_NORMED) abaixo disso = "não reconheci"

_CALIBRACAO_DIR = Path(__file__).resolve().parent / "data" / "cartas_calibracao"


def _detectar_carta(frame_bgr):
    """Devolve (rect, motivo_rejeicao) — rect é None se nenhum contorno
    passou em todos os filtros. Quando rejeita, motivo_rejeicao explica
    exatamente qual filtro barrou o CANDIDATO MAIS PROMISSOR (maior área
    válida), em vez de só "não achei nada" — sem isso, ajustar os
    limiares vira chute às cegas toda vez que uma carta bem visível ainda
    assim não é reconhecida."""
    cinza = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    saturacao = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)[:, :, 1]

    _, binaria = cv2.threshold(cinza, LIMIAR_BINARIZACAO, 255, cv2.THRESH_BINARY)
    binaria = cv2.morphologyEx(binaria, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    contornos, _ = cv2.findContours(binaria, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    candidatos = []
    for contorno in contornos:
        area = cv2.contourArea(contorno)
        if area < AREA_MIN_CARTA or area > AREA_MAX_CARTA:
            continue

        rect = cv2.minAreaRect(contorno)
        (_, _), (largura, altura), _ = rect
        lado_curto, lado_longo = sorted([largura, altura])
        if lado_curto < 1:
            continue

        proporcao = lado_longo / lado_curto
        area_retangulo = largura * altura
        preenchimento = area / area_retangulo if area_retangulo > 0 else 0

        mascara = np.zeros(cinza.shape, dtype=np.uint8)
        cv2.drawContours(mascara, [contorno], -1, 255, -1)
        saturacao_media = cv2.mean(saturacao, mask=mascara)[0]

        passou_proporcao = PROPORCAO_MIN_CARTA <= proporcao <= PROPORCAO_MAX_CARTA
        passou_preenchimento = preenchimento >= PREENCHIMENTO_MIN_CARTA
        passou_saturacao = saturacao_media <= SATURACAO_MAX_CARTA

        if passou_proporcao and passou_preenchimento and passou_saturacao:
            return rect, None

        candidatos.append(
            {
                "area": area,
                "proporcao": proporcao,
                "preenchimento": preenchimento,
                "saturacao": saturacao_media,
                "passou_proporcao": passou_proporcao,
                "passou_preenchimento": passou_preenchimento,
                "passou_saturacao": passou_saturacao,
            }
        )

    if not candidatos:
        return None, "não achei nenhuma forma clara do tamanho de uma carta na imagem"

    melhor = max(candidatos, key=lambda c: c["area"])
    motivos = []
    if not melhor["passou_proporcao"]:
        motivos.append(f"proporção {melhor['proporcao']:.2f} (esperado {PROPORCAO_MIN_CARTA}-{PROPORCAO_MAX_CARTA})")
    if not melhor["passou_preenchimento"]:
        motivos.append(f"preenchimento {melhor['preenchimento']:.2f} (esperado ≥{PREENCHIMENTO_MIN_CARTA})")
    if not melhor["passou_saturacao"]:
        motivos.append(f"cor muito saturada ({melhor['saturacao']:.0f}, esperado ≤{SATURACAO_MAX_CARTA})")
    return None, "achei uma forma parecida com carta mas rejeitei: " + "; ".join(motivos)


def _endireitar(frame_cinza, rect):
    """Mesma técnica de domino.py's _recortar_peca_endireitada — warp de
    perspectiva pelos 4 cantos, não depende da convenção de ângulo do
    minAreaRect. Aqui a carta fica EM PÉ (mais alta que larga), não deitada
    como a peça de dominó."""
    (_, _), (largura, altura), _ = rect
    lado_curto, lado_longo = sorted([largura, altura])
    if lado_curto < 1:
        return None

    largura_saida = max(int(lado_curto), 1)
    altura_saida = max(int(lado_longo), 1)

    caixa = cv2.boxPoints(rect).astype("float32")
    lado_01 = np.linalg.norm(caixa[0] - caixa[1])
    lado_12 = np.linalg.norm(caixa[1] - caixa[2])

    if lado_01 < lado_12:
        destino = np.array(
            [[0, 0], [largura_saida - 1, 0], [largura_saida - 1, altura_saida - 1], [0, altura_saida - 1]],
            dtype="float32",
        )
    else:
        destino = np.array(
            [[0, altura_saida - 1], [0, 0], [largura_saida - 1, 0], [largura_saida - 1, altura_saida - 1]],
            dtype="float32",
        )

    matriz = cv2.getPerspectiveTransform(caixa, destino)
    return cv2.warpPerspective(frame_cinza, matriz, (largura_saida, altura_saida))


def _recortar_na_tinta(regiao):
    """Encontra a caixa delimitadora de todos os pixels escuros na região e
    recorta nela (com uma margem) ANTES de redimensionar pro tamanho do
    molde. Sem isso, o recorte comparado era o canto inteiro — na maior
    parte fundo claro uniforme, com o símbolo ocupando só um cantinho — e
    correlação de pixel (TM_CCOEFF_NORMED) em duas regiões dominadas por
    fundo parecido é instável: testado ao vivo, virava praticamente chute
    entre valores. Isolar só a tinta antes de comparar normaliza posição e
    escala do símbolo, tanto na calibração quanto na leitura (mesma
    função nos dois casos, então fica consistente)."""
    _, binaria = cv2.threshold(regiao, LIMIAR_CONTEUDO_CANTO, 255, cv2.THRESH_BINARY_INV)
    coords = cv2.findNonZero(binaria)
    if coords is None:
        return regiao

    x, y, w, h = cv2.boundingRect(coords)
    margem = 3
    x0, y0 = max(0, x - margem), max(0, y - margem)
    x1, y1 = min(regiao.shape[1], x + w + margem), min(regiao.shape[0], y + h + margem)
    recorte = regiao[y0:y1, x0:x1]
    return recorte if recorte.size > 0 else regiao


def _cantos_candidatos(carta_cinza):
    """Recorta os 4 cantos BRUTOS (sem tentar adivinhar rotação) da carta
    endireitada e devolve só os que têm conteúdo (tinta) — o índice de
    valor só existe em 2 dos 4 cantos (opostos), os outros 2 ficam em
    branco. Qual dos 4 cantos do MEU recorte corresponde ao "topo" de
    verdade da carta é indefinido (minAreaRect/boxPoints não sabe o que é
    "em pé") — por isso não corrige orientação aqui; _reconhecer_valor
    tenta o candidato normal E de cabeça pra baixo contra cada molde."""
    altura, largura = carta_cinza.shape[:2]
    cw = max(int(largura * CANTO_LARGURA_RATIO), 1)
    ch = max(int(altura * CANTO_ALTURA_RATIO), 1)

    regioes = [
        carta_cinza[0:ch, 0:cw],
        carta_cinza[0:ch, largura - cw:largura],
        carta_cinza[altura - ch:altura, 0:cw],
        carta_cinza[altura - ch:altura, largura - cw:largura],
    ]

    candidatos = []
    for regiao in regioes:
        if regiao.size == 0:
            continue
        total = regiao.shape[0] * regiao.shape[1]
        escuros = int(np.sum(regiao < LIMIAR_CONTEUDO_CANTO))
        if escuros / total >= CANTO_TEM_CONTEUDO_RATIO:
            candidatos.append(cv2.resize(_recortar_na_tinta(regiao), TAMANHO_TEMPLATE))

    return candidatos


def _carregar_moldes():
    moldes = {}
    if not _CALIBRACAO_DIR.exists():
        return moldes
    for valor in VALORES:
        caminho = _CALIBRACAO_DIR / f"{valor}.png"
        if caminho.exists():
            imagem = cv2.imread(str(caminho), cv2.IMREAD_GRAYSCALE)
            if imagem is not None:
                moldes[valor] = cv2.resize(imagem, TAMANHO_TEMPLATE)
    return moldes


def _reconhecer_valor(candidatos):
    """Devolve (valor_reconhecido_ou_None, pontuacao_do_melhor_chute,
    melhor_chute_mesmo_que_rejeitado) — a pontuação e o chute vêm mesmo
    quando ficam abaixo de PONTUACAO_MINIMA_RECONHECIMENTO, pra dar
    diagnóstico real em vez de só "não reconheci" quando a detecção da
    carta funcionou mas a comparação com os moldes falhou."""
    moldes = _carregar_moldes()
    if not moldes or not candidatos:
        return None, 0.0, None

    melhor_valor, melhor_pontuacao = None, -1.0
    for candidato in candidatos:
        # Testa o candidato como veio E de cabeça pra baixo — ver o
        # comentário em _cantos_candidatos sobre por que a orientação de
        # cada canto é indefinida.
        for versao in (candidato, cv2.rotate(candidato, cv2.ROTATE_180)):
            versao = versao.astype(np.float32)
            for valor, molde in moldes.items():
                # float() aqui é obrigatório, não cosmético: cv2.matchTemplate
                # devolve numpy.float32, que o FastAPI não consegue
                # serializar em JSON — testado ao vivo, quebrava a resposta
                # inteira (virava "Failed to fetch" no navegador) toda vez
                # que uma carta de verdade era detectada e chegava até aqui
                # (o motivo só existia quando a detecção falhava antes, daí
                # nunca aparecia nos meus testes sem carta na cena).
                pontuacao = float(cv2.matchTemplate(versao, molde.astype(np.float32), cv2.TM_CCOEFF_NORMED)[0][0])
                if pontuacao > melhor_pontuacao:
                    melhor_valor, melhor_pontuacao = valor, pontuacao

    if melhor_pontuacao >= PONTUACAO_MINIMA_RECONHECIMENTO:
        return melhor_valor, melhor_pontuacao, melhor_valor
    return None, melhor_pontuacao, melhor_valor


def ler_carta(frame_bgr):
    """Detecta a carta no frame, reconhece o valor comparando com os
    moldes calibrados. Devolve (valor_ou_None, pontuacao, houve_carta,
    motivo_ou_None) — motivo só vem preenchido quando houve_carta é False,
    explicando por que a detecção rejeitou o melhor candidato."""
    rect, motivo = _detectar_carta(frame_bgr)
    if rect is None:
        return None, 0.0, False, motivo

    cinza = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    carta_reta = _endireitar(cinza, rect)
    if carta_reta is None:
        return None, 0.0, True, None

    candidatos = _cantos_candidatos(carta_reta)
    valor, pontuacao, melhor_chute = _reconhecer_valor(candidatos)

    motivo = None
    if valor is None:
        if not candidatos:
            motivo = "achei a carta mas não vi tinta suficiente em nenhum canto pra ter um índice de valor"
        elif melhor_chute is not None:
            motivo = (
                f"o mais parecido foi {melhor_chute}, mas com confiança {pontuacao:.2f} "
                f"(mínimo exigido {PONTUACAO_MINIMA_RECONHECIMENTO})"
            )
        else:
            motivo = "não tenho nenhuma carta calibrada ainda pra comparar"

    return valor, pontuacao, True, motivo


class CalibradorCartas:
    """Fluxo de calibração: mostra cada uma das 13 cartas em sequência,
    uma vez cada. capturar() olha o frame atual, acha a maior carta com
    conteúdo num canto, salva esse canto como o molde da carta da vez."""

    def __init__(self):
        # Reflete o que já tá salvo em disco (de uma sessão anterior) em
        # vez de sempre começar do zero — só reset() (ação explícita,
        # "Recalibrar" no widget) apaga o progresso de propósito.
        self._indice = 0
        while self._indice < len(VALORES) and (_CALIBRACAO_DIR / f"{VALORES[self._indice]}.png").exists():
            self._indice += 1

    def reset(self):
        self._indice = 0

    def esta_completo(self) -> bool:
        return self._indice >= len(VALORES)

    def proximo_valor(self):
        return None if self.esta_completo() else VALORES[self._indice]

    def progresso(self):
        return self._indice, len(VALORES)

    def capturar(self, frame_bgr) -> tuple[bool, str]:
        if self.esta_completo():
            return False, "Calibração já terminou."

        rect, motivo = _detectar_carta(frame_bgr)
        if rect is None:
            return False, f"Não reconheci a carta: {motivo}."

        cinza = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        carta_reta = _endireitar(cinza, rect)
        candidatos = _cantos_candidatos(carta_reta) if carta_reta is not None else []
        if not candidatos:
            return False, "Achei a carta mas não vi o índice do valor no canto — reposiciona e tenta de novo."

        valor = VALORES[self._indice]
        _CALIBRACAO_DIR.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(_CALIBRACAO_DIR / f"{valor}.png"), candidatos[0])
        self._indice += 1
        return True, f"Salvei o {valor}."


# Estado global (mesmo padrão do _rastreador_domino em webcam.py) — app.py
# chama essas funções direto, sem precisar saber da classe por trás.
_calibrador = CalibradorCartas()


def calibrar_status() -> dict:
    feitas, total = _calibrador.progresso()
    return {
        "feitas": feitas,
        "total": total,
        "proximo": _calibrador.proximo_valor(),
        "completo": _calibrador.esta_completo(),
    }


def calibrar_reiniciar() -> None:
    _calibrador.reset()


def calibrar_capturar(frame_bgr) -> dict:
    ok, mensagem = _calibrador.capturar(frame_bgr)
    return {"ok": ok, "mensagem": mensagem, **calibrar_status()}
