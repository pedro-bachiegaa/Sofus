# ============================================================
#  WEBCAM.PY — Câmera do quarto (stream MJPEG pro celular)
# ============================================================
#
#  Diferente de vision.py (captura de tela) e da Sala do Futuro
#  (getUserMedia no navegador, só usado pra hand tracking) — este
#  módulo abre a webcam USB plugada na máquina direto via OpenCV,
#  pro celular "ver o quarto" remotamente (aba Câmera do app
#  mobile, GET /api/webcam/stream em app.py).
#
#  A câmera só liga enquanto alguém está de fato assistindo — ou pelos
#  ~15s de uma gravação automática disparada pelo alarme de movimento
#  (ver gravar_clipe() no fim do arquivo e alarme.py, que chama). O
#  generator abaixo é async e checa request.is_disconnected() a
#  cada frame de propósito: testado na prática que um generator
#  síncrono aqui NUNCA solta a webcam quando o celular sai da aba —
#  o FastAPI roda generator síncrono em thread separada, e cancelar
#  a task que aguarda essa thread não mata a thread nem entrega
#  GeneratorExit pro generator (ele fica preso dentro do cap.read()
#  bloqueante); a câmera ficava presa até o processo inteiro
#  morrer. Checando o disconnect explicitamente aqui evita isso.
#
#  Detecção de mãos reaproveita o MESMO modelo .task da Sala do
#  Futuro (static/hud/vendor/hand_landmarker.task) — só que rodando
#  no MediaPipe Python (server-side) em vez do MediaPipe JS/WASM do
#  navegador, porque o vídeo aqui é um stream MJPEG opaco (frame a
#  frame já virou JPEG), não um <video> element que o JS conseguiria
#  ler pixel a pixel. O grafo de conexões e as cores do esqueleto
#  são os mesmos de static/hud/render/Canvas2DRenderer.js (estado
#  "default", já que aqui é só visualização — sem classificar
#  gesto).

import asyncio
import os
import struct
import threading
import time
from pathlib import Path

import cv2
import mediapipe as mp
import numpy as np
import requests
from dotenv import load_dotenv
from fastapi import Request
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python import vision as mp_vision

import domino

load_dotenv()

WEBCAM_INDICE = int(os.getenv("SOFOS_WEBCAM_INDICE", "0"))
# 640x480 é a resolução nativa desta webcam via DSHOW — testado ao vivo:
# pedir 960x540 (não suportada) não falha nem cai pra um fallback normal,
# ela reporta ter aceitado 640x480 só que os frames saem TODOS pretos
# (brilho 0) pra sempre, mesmo com dezenas de frames de aquecimento. Fica
# preso nesse estado quebrado até fechar e abrir a captura de novo com uma
# resolução que a câmera realmente suporta.
WEBCAM_LARGURA = int(os.getenv("SOFOS_WEBCAM_LARGURA", "640"))
WEBCAM_ALTURA = int(os.getenv("SOFOS_WEBCAM_ALTURA", "480"))
WEBCAM_FPS = int(os.getenv("SOFOS_WEBCAM_FPS", "15"))
WEBCAM_QUALIDADE_JPEG = int(os.getenv("SOFOS_WEBCAM_QUALIDADE_JPEG", "75"))
# Frames descartados logo depois de abrir a câmera, antes de qualquer
# stream/captura usar o que vem dela. Medido ao vivo nesta webcam: o
# auto-exposição sai de preto total (brilho médio ~1/255) e só estabiliza
# depois de uns 20-25 frames (quase 2s) — sem esse aquecimento, tanto o
# snapshot (cartas) quanto o começo de qualquer stream (mãos/dominó)
# mostravam imagem completamente preta.
WEBCAM_FRAMES_AQUECIMENTO = int(os.getenv("SOFOS_WEBCAM_FRAMES_AQUECIMENTO", "30"))

# Espelhamento — depende só de como a webcam foi montada fisicamente, não
# de qual stream (mãos ou dominó) tá pedindo o frame, por isso é aplicado
# aqui, num único lugar (_ler_frame), em vez de em cada _processar_frame_*.
WEBCAM_ESPELHAR_HORIZONTAL = os.getenv("SOFOS_WEBCAM_ESPELHAR_HORIZONTAL", "0") == "1"
WEBCAM_ESPELHAR_VERTICAL = os.getenv("SOFOS_WEBCAM_ESPELHAR_VERTICAL", "0") == "1"

# Rastreamento de mãos sobre o stream — liga por padrão; SOFOS_WEBCAM_MOSTRAR_MAOS=0
# desliga (ex: máquina fraca, ou só quer o vídeo cru).
WEBCAM_MOSTRAR_MAOS = os.getenv("SOFOS_WEBCAM_MOSTRAR_MAOS", "1") != "0"
WEBCAM_MAOS_MAX = int(os.getenv("SOFOS_WEBCAM_MAOS_MAX", "2"))
WEBCAM_MAOS_CONFIANCA_DETECCAO = float(os.getenv("SOFOS_WEBCAM_MAOS_CONFIANCA_DETECCAO", "0.6"))
WEBCAM_MAOS_CONFIANCA_RASTREIO = float(os.getenv("SOFOS_WEBCAM_MAOS_CONFIANCA_RASTREIO", "0.5"))
WEBCAM_MAOS_MODELO = Path(__file__).resolve().parent / "static" / "hud" / "vendor" / "hand_landmarker.task"

# Proxy de câmera entre máquinas (servidor rodando num notebook separado do
# PC com a webcam do quarto) — ver matematica.py e app.py:/api/webcam/frame.
# Vazio por padrão (webcam local de verdade, comportamento de sempre). Só
# setado no .env da máquina SEM a câmera física: em vez de abrir um
# dispositivo local (que, num notebook, abriria a webcam ERRADA — a
# própria dele, não a do quarto — já que WEBCAM_INDICE não distingue
# "sem câmera" de "câmera no índice 0"), busca o frame já pronto na
# máquina que tem a câmera via HTTP, pelo mesmo endpoint que o celular usa.
SOFOS_WEBCAM_REMOTO_URL = os.getenv("SOFOS_WEBCAM_REMOTO_URL", "").rstrip("/")
SOFOS_WEBCAM_PROXY_TOKEN = os.getenv("SOFOS_WEBCAM_PROXY_TOKEN", "")

_BOUNDARY = "sofosframe"

# Grafo de 21 pontos da mão do MediaPipe — igual a HAND_CONNECTIONS em
# static/hud/render/Canvas2DRenderer.js.
_CONEXOES_MAO = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (0, 9), (9, 10), (10, 11), (11, 12),
    (0, 13), (13, 14), (14, 15), (15, 16),
    (0, 17), (17, 18), (18, 19), (19, 20),
    (5, 9), (9, 13), (13, 17),
]

# BGR (OpenCV) — mesma paleta do estado "default" de _skeletonColors() no
# Canvas2DRenderer.js (rgba(0, 220, 255) / rgba(0, 255, 200)).
_COR_LINHA_MAO = (255, 220, 0)
_COR_PONTO_MAO = (200, 255, 0)


class WebcamIndisponivelError(RuntimeError):
    """A webcam não abriu — desconectada, sem driver, ou já em uso por
    outro programa (Zoom, Sala do Futuro no navegador, etc)."""


def content_type_mjpeg() -> str:
    return f"multipart/x-mixed-replace; boundary={_BOUNDARY}"


def abrir_webcam(aquecer: bool = True) -> cv2.VideoCapture:
    """Abre a captura e valida que funcionou — chamado de dentro da rota
    (fora do generator) pra um erro virar um 503 de verdade, em vez de
    estourar depois que o StreamingResponse já mandou o 200 e os headers."""
    captura = cv2.VideoCapture(WEBCAM_INDICE, cv2.CAP_DSHOW)
    captura.set(cv2.CAP_PROP_FRAME_WIDTH, WEBCAM_LARGURA)
    captura.set(cv2.CAP_PROP_FRAME_HEIGHT, WEBCAM_ALTURA)

    if not captura.isOpened():
        captura.release()
        raise WebcamIndisponivelError(
            "Não consegui abrir a webcam do quarto — confere se ela tá "
            "plugada e se nenhum outro programa já tá usando ela."
        )

    for _ in range(WEBCAM_FRAMES_AQUECIMENTO if aquecer else 0):
        captura.read()

    return captura


def _ler_frame(captura):
    """cap.read() + espelhamento (se configurado) — único ponto que aplica
    o flip, pra valer igual nos dois streams (mãos e dominó)."""
    ok, frame = captura.read()
    if not ok:
        return False, None

    if WEBCAM_ESPELHAR_HORIZONTAL and WEBCAM_ESPELHAR_VERTICAL:
        frame = cv2.flip(frame, -1)
    elif WEBCAM_ESPELHAR_HORIZONTAL:
        frame = cv2.flip(frame, 1)
    elif WEBCAM_ESPELHAR_VERTICAL:
        frame = cv2.flip(frame, 0)

    return True, frame


def _criar_hand_landmarker() -> mp_vision.HandLandmarker | None:
    """Uma instância nova por conexão — HandLandmarker em modo VIDEO exige
    timestamps estritamente crescentes, e cada stream começa a contar do
    zero, então não dá pra compartilhar uma instância entre conexões."""
    if not WEBCAM_MOSTRAR_MAOS:
        return None
    if not WEBCAM_MAOS_MODELO.exists():
        print(f"[webcam] modelo de mãos não encontrado em {WEBCAM_MAOS_MODELO} — seguindo sem overlay.")
        return None

    base_options = mp_python.BaseOptions(model_asset_path=str(WEBCAM_MAOS_MODELO))
    options = mp_vision.HandLandmarkerOptions(
        base_options=base_options,
        running_mode=mp_vision.RunningMode.VIDEO,
        num_hands=WEBCAM_MAOS_MAX,
        min_hand_detection_confidence=WEBCAM_MAOS_CONFIANCA_DETECCAO,
        min_tracking_confidence=WEBCAM_MAOS_CONFIANCA_RASTREIO,
    )
    return mp_vision.HandLandmarker.create_from_options(options)


def _desenhar_maos(frame, hands_landmarks):
    altura, largura = frame.shape[:2]
    raio_ponto = max(2, largura // 160)

    for landmarks in hands_landmarks:
        pontos = [(int(lm.x * largura), int(lm.y * altura)) for lm in landmarks]
        for a, b in _CONEXOES_MAO:
            cv2.line(frame, pontos[a], pontos[b], _COR_LINHA_MAO, 2, cv2.LINE_AA)
        for x, y in pontos:
            cv2.circle(frame, (x, y), raio_ponto, _COR_PONTO_MAO, -1, cv2.LINE_AA)

    return frame


def _processar_frame(captura, landmarker, inicio_stream: float):
    """Roda numa thread (ver asyncio.to_thread abaixo): lê um frame da
    câmera, detecta mãos nele se o rastreamento estiver ligado, desenha o
    esqueleto por cima e já devolve o JPEG codificado. Tudo bloqueante
    (leitura da câmera + inferência do modelo), por isso fica junto numa
    única chamada em thread em vez de várias idas e vindas ao event loop."""
    ok, frame = _ler_frame(captura)
    if not ok:
        return False, None

    if landmarker is not None:
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        timestamp_ms = int((time.monotonic() - inicio_stream) * 1000)
        resultado = landmarker.detect_for_video(mp_image, timestamp_ms)
        if resultado.hand_landmarks:
            frame = _desenhar_maos(frame, resultado.hand_landmarks)

    ok_encode, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, WEBCAM_QUALIDADE_JPEG])
    return True, (buffer.tobytes() if ok_encode else None)


# ── Contador de dominó (widget) ──────────────────────────────
# Estado GLOBAL persistente (ao contrário do landmarker de mãos acima, que
# é por conexão) — fechar e reabrir o painel do widget no meio de uma
# partida não devia zerar a contagem. Só domino_resetar() (botão "Nova
# partida" no widget) zera de propósito.
_rastreador_domino = domino.RastreadorDomino()

_COR_CONTORNO_PECA = (0, 200, 255)
_COR_TEXTO_TALLY = (255, 255, 255)


def domino_resetar() -> None:
    _rastreador_domino.reset()


def _desenhar_dominos(frame, pecas_confirmadas):
    for peca in pecas_confirmadas:
        caixa = peca["caixa"].astype(np.int32)
        cv2.polylines(frame, [caixa], True, _COR_CONTORNO_PECA, 2, cv2.LINE_AA)
        cx, cy = int(peca["centro"][0]), int(peca["centro"][1])
        cv2.putText(
            frame,
            f"{peca['metade_a']}|{peca['metade_b']}",
            (cx - 20, cy),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            _COR_CONTORNO_PECA,
            2,
            cv2.LINE_AA,
        )
    return frame


def _desenhar_tally(frame, contagem, total, escuro):
    altura, largura = frame.shape[:2]
    if escuro:
        texto = f"Pecas: {total}  |  cena muito escura pra detectar (aumenta a luz)"
    else:
        texto = f"Pecas: {total}  |  " + "  ".join(f"{n}:{contagem[n]}" for n in range(7))
    cv2.rectangle(frame, (0, altura - 30), (largura, altura), (0, 0, 0), -1)
    cv2.putText(frame, texto, (8, altura - 9), cv2.FONT_HERSHEY_SIMPLEX, 0.5, _COR_TEXTO_TALLY, 1, cv2.LINE_AA)
    return frame


def _processar_frame_domino(captura):
    ok, frame = _ler_frame(captura)
    if not ok:
        return False, None

    escuro = domino.cena_esta_escura(frame)
    if not escuro:
        deteccoes = domino.detectar_pecas(frame)
        _rastreador_domino.atualizar(deteccoes)
        frame = _desenhar_dominos(frame, _rastreador_domino.pecas_confirmadas())
    frame = _desenhar_tally(frame, _rastreador_domino.contagem_por_numero(), _rastreador_domino.total_pecas(), escuro)

    ok_encode, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, WEBCAM_QUALIDADE_JPEG])
    return True, (buffer.tobytes() if ok_encode else None)


async def gerar_frames_mjpeg_domino(captura: cv2.VideoCapture, request: Request):
    """Mesma lógica de streaming/disconnect de gerar_frames_mjpeg, só que
    processando cada frame pelo contador de dominó em vez do rastreamento
    de mãos — são modos separados (endpoints diferentes em app.py) porque
    rodar as duas análises pesadas no mesmo frame derrubaria o FPS à toa
    quando só uma das duas interessa em cada tela (celular vê mãos, widget
    vê dominó)."""
    intervalo = 1.0 / WEBCAM_FPS

    try:
        while True:
            if await request.is_disconnected():
                break

            inicio = time.monotonic()
            ok, payload = await asyncio.to_thread(_processar_frame_domino, captura)
            if not ok:
                break
            if payload is None:
                continue

            yield (
                b"--" + _BOUNDARY.encode() + b"\r\n"
                b"Content-Type: image/jpeg\r\n"
                b"Content-Length: " + str(len(payload)).encode() + b"\r\n\r\n"
                + payload + b"\r\n"
            )

            decorrido = time.monotonic() - inicio
            if decorrido < intervalo:
                await asyncio.sleep(intervalo - decorrido)
    finally:
        captura.release()


# ── Leitor de cartas (widget) ─────────────────────────────────
# Diferente do dominó/mãos: em vez do JS tirar um "print" do <img> num
# canvas (testado ao vivo e descartado — o navegador ocasionalmente
# mostrava um frame corrompido/rasgado bem na hora de capturar, parece
# coisa da combinação multipart/x-mixed-replace + crossorigin="anonymous"
# que o canvas exigiria pra não "contaminar"), o PRÓPRIO stream de preview
# guarda o último frame bruto (sem overlay) aqui — Ler/Capturar só leem
# essa variável direto, sem abrir câmera nenhuma nem depender do que o
# navegador conseguiu desenhar na tela.
_ultimo_frame_cartas = None


def obter_ultimo_frame_cartas():
    return _ultimo_frame_cartas


def _processar_frame_cartas_preview(captura, landmarker, inicio_stream: float):
    global _ultimo_frame_cartas

    ok, frame = _ler_frame(captura)
    if not ok:
        return False, None

    _ultimo_frame_cartas = frame.copy()

    if landmarker is not None:
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        timestamp_ms = int((time.monotonic() - inicio_stream) * 1000)
        resultado = landmarker.detect_for_video(mp_image, timestamp_ms)
        if resultado.hand_landmarks:
            frame = _desenhar_maos(frame, resultado.hand_landmarks)

    ok_encode, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, WEBCAM_QUALIDADE_JPEG])
    return True, (buffer.tobytes() if ok_encode else None)


async def gerar_frames_mjpeg_cartas_preview(captura: cv2.VideoCapture, request: Request):
    intervalo = 1.0 / WEBCAM_FPS
    landmarker = _criar_hand_landmarker()
    inicio_stream = time.monotonic()

    try:
        while True:
            if await request.is_disconnected():
                break

            inicio = time.monotonic()
            ok, payload = await asyncio.to_thread(
                _processar_frame_cartas_preview, captura, landmarker, inicio_stream
            )
            if not ok:
                break
            if payload is None:
                continue

            yield (
                b"--" + _BOUNDARY.encode() + b"\r\n"
                b"Content-Type: image/jpeg\r\n"
                b"Content-Length: " + str(len(payload)).encode() + b"\r\n\r\n"
                + payload + b"\r\n"
            )

            decorrido = time.monotonic() - inicio
            if decorrido < intervalo:
                await asyncio.sleep(intervalo - decorrido)
    finally:
        captura.release()
        if landmarker is not None:
            landmarker.close()
        global _ultimo_frame_cartas
        _ultimo_frame_cartas = None  # painel fechou — não usar frame velho numa próxima captura


async def gerar_frames_mjpeg(captura: cv2.VideoCapture, request: Request):
    intervalo = 1.0 / WEBCAM_FPS
    landmarker = _criar_hand_landmarker()
    inicio_stream = time.monotonic()

    try:
        while True:
            if await request.is_disconnected():
                break

            inicio = time.monotonic()
            ok, payload = await asyncio.to_thread(_processar_frame, captura, landmarker, inicio_stream)
            if not ok:
                break
            if payload is None:
                continue

            yield (
                b"--" + _BOUNDARY.encode() + b"\r\n"
                b"Content-Type: image/jpeg\r\n"
                b"Content-Length: " + str(len(payload)).encode() + b"\r\n\r\n"
                + payload + b"\r\n"
            )

            decorrido = time.monotonic() - inicio
            if decorrido < intervalo:
                await asyncio.sleep(intervalo - decorrido)
    finally:
        captura.release()
        if landmarker is not None:
            landmarker.close()


# ── Gravação automática (alarme de movimento, alarme.py) ──────────────────
# Chamada de dentro de uma thread própria (nunca do event loop nem da
# thread que lê a serial do Arduino) — abre a câmera do zero (mesma
# exclusividade de dispositivo dos streams acima: se algo mais já tiver a
# webcam aberta, isso falha igual abrir_webcam() já falha pra eles), grava
# `duracao_segundos` puro (sem overlay de mãos/dominó — é só evidência do
# que aconteceu) e libera de novo.
# Câmera compartilhada pra frame único (aba Câmera do celular, foto da
# matemática) e clipe do alarme. Abrir a câmera duas vezes ao mesmo tempo
# (clipe + celular pedindo frame) derrubou o processo inteiro com um abort
# do driver em 04/10 — e levou junto o microfone da escuta contínua, que é
# o da própria webcam (mesmo dispositivo USB). Abrir e fechar a cada frame
# também não dá: são ~2,5 s cada (aquecimento), o celular pede de novo a
# cada 400 ms e os pedidos empilhavam até estourar o tempo do notebook.
# Então: UMA thread abre a câmera, lê sem parar enquanto alguém estiver
# pedindo, e fecha sozinha depois de _CAMERA_OCIOSA_SEGUNDOS sem pedido.
_CAMERA_OCIOSA_SEGUNDOS = 10
_ESPERA_FRAME_SEGUNDOS = 8  # abrir + aquecer cabe com folga; < timeout do notebook (10 s)


class _CameraCompartilhada:
    def __init__(self):
        self._cond = threading.Condition()
        self._thread: threading.Thread | None = None
        self._frame: np.ndarray | None = None
        self._seq = 0              # sobe a cada frame novo
        self._falhou = False       # última abertura não deu certo
        self._ultimo_pedido = 0.0
        self._anterior: threading.Thread | None = None  # ainda pode estar soltando a câmera

    def esperar_frame(self, depois_de: int = -1, timeout: float = _ESPERA_FRAME_SEGUNDOS):
        """(seq, frame) com seq > depois_de, ou (depois_de, None) se a câmera
        não abriu / não chegou frame a tempo. depois_de=-1 aceita o último
        frame já lido (se a câmera estiver aberta), sem esperar."""
        limite = time.monotonic() + timeout
        with self._cond:
            self._ultimo_pedido = time.monotonic()
            if self._thread is None:
                self._falhou = False
                self._frame = None
                self._thread = threading.Thread(
                    target=self._rodar, args=(self._anterior,), daemon=True, name="webcam-compartilhada"
                )
                self._thread.start()
            while True:
                if self._frame is not None and self._seq > depois_de:
                    return self._seq, self._frame
                if self._falhou:
                    return depois_de, None
                restante = limite - time.monotonic()
                if restante <= 0:
                    return depois_de, None
                self._cond.wait(restante)

    def _encerrar(self, falhou: bool) -> None:
        """Chamado com self._cond na mão: o próximo pedido sobe outra thread."""
        self._falhou = falhou
        self._frame = None
        self._anterior = self._thread
        self._thread = None
        self._cond.notify_all()

    def _rodar(self, anterior: threading.Thread | None) -> None:
        if anterior is not None:
            anterior.join()  # nunca duas aberturas da câmera ao mesmo tempo
        try:
            # Sem aquecimento: no escuro a webcam entrega ~1 frame/s enquanto
            # ajusta a exposição, e os WEBCAM_FRAMES_AQUECIMENTO viravam ~25 s
            # até o 1º frame (o celular desistia antes). Os primeiros saem
            # escuros por um instante, mas saem.
            captura = abrir_webcam(aquecer=False)
        except WebcamIndisponivelError:
            with self._cond:
                self._encerrar(falhou=True)
            return
        try:
            while True:
                with self._cond:
                    if time.monotonic() - self._ultimo_pedido > _CAMERA_OCIOSA_SEGUNDOS:
                        self._encerrar(falhou=False)
                        return
                ok, frame = _ler_frame(captura)
                with self._cond:
                    if not ok:
                        self._encerrar(falhou=True)
                        return
                    self._frame = frame
                    self._seq += 1
                    self._cond.notify_all()
        finally:
            captura.release()


_camera = _CameraCompartilhada()


class _GravadorClipe:
    """H.264 (libx264 do PyAV, que já vem com o faster-whisper) pro clipe
    tocar no <video> do iPhone — o mp4v do OpenCV o Safari não abre.
    "faststart" põe o índice no começo do arquivo, senão o celular precisa
    baixar tudo antes de começar a tocar. Sem PyAV, cai no mp4v mesmo."""

    def __init__(self, destino: Path, largura: int, altura: int):
        try:
            import av
        except ImportError:
            self._av = None
            self._cv = cv2.VideoWriter(str(destino), cv2.VideoWriter_fourcc(*"mp4v"), WEBCAM_FPS, (largura, altura))
            return
        self._av = av
        self._container = av.open(str(destino), "w", options={"movflags": "faststart"})
        self._stream = self._container.add_stream("libx264", rate=WEBCAM_FPS, options={"preset": "veryfast", "crf": "26"})
        self._stream.width = largura - largura % 2  # yuv420p exige dimensões pares
        self._stream.height = altura - altura % 2
        self._stream.pix_fmt = "yuv420p"

    def write(self, frame) -> None:
        if self._av is None:
            self._cv.write(frame)
            return
        frame = frame[: self._stream.height, : self._stream.width]
        quadro = self._av.VideoFrame.from_ndarray(frame, format="bgr24")
        for pacote in self._stream.encode(quadro):
            self._container.mux(pacote)

    def release(self) -> None:
        if self._av is None:
            self._cv.release()
            return
        for pacote in self._stream.encode():
            self._container.mux(pacote)
        self._container.close()


def gravar_clipe(duracao_segundos: float, destino: Path) -> bool:
    """True se salvou pelo menos 1 frame de verdade em `destino`. False (e
    NENHUM arquivo deixado pra trás) se a câmera não abriu ou não saiu
    nenhum frame — nunca lança, quem chama decide o que fazer com a
    falha. Lê da câmera compartilhada: o celular pode continuar vendo a
    aba Câmera durante a gravação."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    frames_gravados = 0
    frames_alvo = int(duracao_segundos * WEBCAM_FPS)
    writer = None
    seq = -1
    inicio = None
    try:
        while frames_gravados < frames_alvo:
            seq, frame = _camera.esperar_frame(depois_de=seq)
            for _ in range(2 if writer is None else 0):  # câmera ocupada por um instante: tenta de novo
                if frame is not None:
                    break
                time.sleep(1)
                seq, frame = _camera.esperar_frame(depois_de=seq)
            if frame is None:
                break
            if writer is None:
                writer = _GravadorClipe(destino, frame.shape[1], frame.shape[0])
                inicio = time.monotonic()
            # Segue o relógio, não a câmera: ela entrega quadros mais rápido
            # (ou mais devagar) que WEBCAM_FPS e o clipe sairia acelerado ou
            # em câmera lenta. Repete/pula quadro pra bater o tempo real.
            devidos = min(frames_alvo, int((time.monotonic() - inicio) * WEBCAM_FPS) + 1)
            while frames_gravados < devidos:
                writer.write(frame)
                frames_gravados += 1
    finally:
        if writer is not None:
            writer.release()

    if frames_gravados == 0:
        destino.unlink(missing_ok=True)
        return False
    return True


# ── Proxy pra máquina com a câmera (servidor rodando num notebook
# separado, ver SOFOS_WEBCAM_REMOTO_URL acima) ─────────────────────────
def abrir_clipe_remoto(nome_arquivo: str, faixa: str | None):
    """Abre o clipe guardado na máquina da webcam (rota /api/alarme/clipe/
    {nome} de lá) pra o notebook repassar ao celular em streaming. `faixa`
    é o header Range do <video> do Safari, que só toca vídeo com Range.
    Devolve a resposta aberta (quem chama fecha) ou None."""
    headers = {"Authorization": f"Bearer {SOFOS_WEBCAM_PROXY_TOKEN}"}
    if faixa:
        headers["Range"] = faixa
    try:
        resp = requests.get(
            f"{SOFOS_WEBCAM_REMOTO_URL}/api/alarme/clipe/{nome_arquivo}",
            headers=headers, stream=True, timeout=10,
        )
    except requests.RequestException:
        return None
    if resp.status_code not in (200, 206):
        resp.close()
        return None
    return resp


def pedir_clipe_remoto(nome_arquivo: str, duracao_segundos: float) -> str | None:
    """Alarme disparado no notebook (onde fica o Arduino): pede pra máquina
    com a webcam do quarto gravar o clipe e salvar NA PASTA DELA (rota
    /api/alarme/clipe do app.py, que chama alarme.gravar_clipe_local). Devolve
    o caminho salvo lá, ou None se falhou (PC desligado, câmera em uso...).
    Espera a gravação inteira — chamado numa thread própria do alarme."""
    try:
        resp = requests.post(
            f"{SOFOS_WEBCAM_REMOTO_URL}/api/alarme/clipe",
            headers={"Authorization": f"Bearer {SOFOS_WEBCAM_PROXY_TOKEN}"},
            json={"nome_arquivo": nome_arquivo},
            timeout=duracao_segundos + 30,
        )
        resp.raise_for_status()
    except requests.RequestException as exc:
        print(f"[ALARME] não consegui pedir o clipe pra máquina da câmera: {exc}")
        return None
    return resp.json().get("caminho")


# Mesma conexão HTTPS reaproveitada entre frames — o celular pede vários
# por segundo e um aperto de mão TLS novo a cada um custava caro.
_sessao_remota = requests.Session()


def _buscar_frame_remoto() -> bytes | None:
    """Pede o frame já pronto pro /api/webcam/frame da máquina que tem a
    câmera de verdade — mesmo endpoint que o celular usa, autenticado
    pelo token de sessão (auth.py) em vez do cookie de navegador. None em
    qualquer falha de rede/HTTP, nunca lança."""
    try:
        resp = _sessao_remota.get(
            f"{SOFOS_WEBCAM_REMOTO_URL}/api/webcam/frame",
            headers={"Authorization": f"Bearer {SOFOS_WEBCAM_PROXY_TOKEN}"},
            timeout=10,
        )
        resp.raise_for_status()
    except requests.RequestException:
        return None
    return resp.content


# ── Captura de foto única (leitura de problema de matemática, ver
# matematica.py) ───────────────────────────────────────────────────────
# Mesma exclusividade de dispositivo de abrir_webcam() — se algo mais já
# tiver a câmera aberta, falha igual pros streams/gravação acima.
def capturar_foto() -> np.ndarray | None:
    """Um frame só da webcam do quarto, ou None se a câmera não abriu ou
    não saiu nenhum frame de verdade — nunca lança, quem chama decide o
    que fazer com a falha."""
    if SOFOS_WEBCAM_REMOTO_URL:
        jpeg = _buscar_frame_remoto()
        if jpeg is None:
            return None
        frame = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
        return frame if frame is not None else None

    _, frame = _camera.esperar_frame()
    return frame


# ── Aba Câmera do celular (polling de frame único, ver app.py) ─────────
# Testado ao vivo: o Safari/iOS não decodifica multipart/x-mixed-replace
# dentro de um <img> — a requisição do stream (/api/webcam/stream) chega
# normal no servidor (200 OK, câmera abre, mediapipe inicializa), mas o
# navegador nunca renderiza nada e acaba mostrando ícone de imagem
# quebrada. Um JPEG comum recarregado a cada intervalo (ver
# CAMERA_POLL_INTERVALO_MS em static/mobile/main.js) funciona em
# qualquer navegador — não é vídeo fluido, mas de sobra pra posicionar
# algo (papel, objeto) na frente da câmera.
def capturar_frame_jpeg() -> bytes | None:
    """Como capturar_foto(), mas já como JPEG codificado. None se a
    câmera não abriu ou não saiu frame nenhum."""
    if SOFOS_WEBCAM_REMOTO_URL:
        return _buscar_frame_remoto()

    frame = capturar_foto()
    if frame is None:
        return None
    ok_encode, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, WEBCAM_QUALIDADE_JPEG])
    return buffer.tobytes() if ok_encode else None


# ── Aba Câmera ao vivo (transmissão contínua) ─────────────────────────
# O polling de frame único acima paga a ida e volta celular→notebook→PC a
# cada quadro. Aqui é UMA resposta longa: cada quadro vai como 4 bytes de
# tamanho (big-endian) + o JPEG, e o main.js lê pelo fetch em streaming
# (o Safari não mostra multipart/x-mixed-replace num <img>, mas lê um
# fetch normal aos pedaços). Sempre manda o quadro MAIS NOVO: se a rede do
# celular for mais lenta que a câmera, quadros são pulados em vez de
# acumular atraso.
ESPERA_PRIMEIRO_FRAME_AO_VIVO = 30  # no escuro a exposição demora pra ajustar


def gerar_ao_vivo():
    if SOFOS_WEBCAM_REMOTO_URL:
        yield from _repassar_ao_vivo_remoto()
        return
    intervalo = 1 / WEBCAM_FPS
    limite_primeiro = time.monotonic() + ESPERA_PRIMEIRO_FRAME_AO_VIVO
    seq = -1
    enviado_em = 0.0
    while True:
        novo_seq, frame = _camera.esperar_frame(depois_de=seq)
        if frame is None:
            if seq == -1 and time.monotonic() < limite_primeiro:
                time.sleep(0.5)  # câmera não abriu ainda / ocupada: tenta de novo
                continue
            return  # o celular reconecta sozinho
        seq = novo_seq
        ok, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, WEBCAM_QUALIDADE_JPEG])
        if not ok:
            continue
        espera = intervalo - (time.monotonic() - enviado_em)
        if espera > 0:
            time.sleep(espera)
        enviado_em = time.monotonic()
        dados = buffer.tobytes()
        yield struct.pack(">I", len(dados)) + dados


def _repassar_ao_vivo_remoto():
    try:
        resp = requests.get(
            f"{SOFOS_WEBCAM_REMOTO_URL}/api/webcam/ao-vivo",
            headers={"Authorization": f"Bearer {SOFOS_WEBCAM_PROXY_TOKEN}"},
            stream=True, timeout=(5, ESPERA_PRIMEIRO_FRAME_AO_VIVO + 10),
        )
    except requests.RequestException:
        return
    try:
        if resp.status_code != 200:
            return
        yield from resp.iter_content(chunk_size=None)
    except requests.RequestException:
        return
    finally:
        resp.close()
