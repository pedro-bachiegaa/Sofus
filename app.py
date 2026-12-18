import asyncio
import os
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import alarme
import webcam
import arduino
from auth import create_session, init_auth_db, require_auth, verify_pin
from config import OLLAMA_MODEL, TTS_PROVIDER, VAPID_PUBLIC_KEY
from correio import enviar_arquivo_email
from db import (
    get_evento_alarme,
    confirmar_lembrete_mobile,
    count_memories,
    count_messages,
    get_all_messages,
    init_access_log_db,
    init_db,
    init_downloads_db,
    init_eventos_alarme_db,
    listar_lembretes_pendentes,
    listar_tasks_ativas,
    log_access,
    salvar_subscription_push,
    save_message,
)
from files import list_files_entries, resolve_path
from knowledge import count_knowledge_chunks, init_knowledge_db
from llm_client import is_model_online, stream_reply
from memory import remember_fact
import tarefas_store
from rotas_tarefas import router as rotas_tarefas
from tasks import cancelar_task, concluir_task_manualmente
from tts import synthesize_speech
from webcam import (
    WebcamIndisponivelError,
    abrir_webcam,
    capturar_frame_jpeg,
    content_type_mjpeg,
    domino_resetar,
    gerar_frames_mjpeg,
    gerar_frames_mjpeg_cartas_preview,
    gerar_frames_mjpeg_domino,
    obter_ultimo_frame_cartas,
)

import cartas
import relogio
import voz  # importado aqui (nível de módulo, na inicialização do servidor,
            # não dentro da requisição) — testado ao vivo que importar
            # lazy dentro de /api/transcrever disparava um bloqueio de
            # política de Controle de Aplicativo do Windows na DLL nativa
            # do faster-whisper/ctranslate2 quando carregada em resposta a
            # uma requisição; na inicialização do processo funciona normal.

app = FastAPI(title="Sofos")

# O widget carrega o HTML de um arquivo local (pywebview, não pelo
# FastAPI — ver widget.py), então roda em origem file:// (manda
# "Origin: null"). <img src> pro stream do dominó funciona cross-origin
# sem CORS (imagem é isenta), mas o fetch() do botão "Nova partida" não —
# sem isso aqui, o navegador bloqueia a resposta do POST /api/webcam/
# domino-reset mesmo o servidor tendo processado certinho (testado: dava
# "Não consegui zerar a contagem agora" mesmo com o reset acontecendo).
# Sem credentials (cookies) nessas chamadas do widget, então "*" é seguro
# aqui — não abre a autenticação por cookie/sessão do celular pra fora.
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

init_db()
init_knowledge_db()
init_auth_db()
init_access_log_db()
init_downloads_db()
init_eventos_alarme_db()
# Cria as colunas/tabelas novas das tarefas e transforma as "Agendadas"
# antigas em tarefas da lista única (ver tarefas_store.py) — idempotente.
tarefas_store.vincular_agendadas_soltas()
# Só sobe a thread se SOFOS_SERIAL_PORT estiver configurado; se o widget
# (processo separado, ver widget.py) já estiver rodando na mesma máquina
# e segurando a porta COM, esta thread fica só tentando reconectar sem
# travar o servidor — a porta serial é exclusiva de quem abrir primeiro.
arduino.iniciar()
# Na máquina com o Arduino, alarme começa desarmado a cada início do
# servidor (o estado agora fica no banco compartilhado — ver alarme.py).
alarme.desarmar_ao_iniciar()
# Só sobe na máquina com SOFOS_SERVIDOR_PRINCIPAL=true (o servidor sempre
# ligado) — ver relogio.py.
relogio.iniciar()

app.mount("/static", StaticFiles(directory="static"), name="static")
app.include_router(rotas_tarefas)


class ChatRequest(BaseModel):
    message: str
    # Só quando a pergunta parece de ônibus (static/mobile/main.js pede a
    # localização ao navegador nesse caso) — ver onibus.py.
    lat: float | None = None
    lon: float | None = None


class TtsRequest(BaseModel):
    text: str
    rate: float = 1.0


class LoginRequest(BaseModel):
    pin: str


class RememberRequest(BaseModel):
    content: str
    user_message: str


class EmailArquivoRequest(BaseModel):
    path: str


class NotificarRequest(BaseModel):
    titulo: str
    texto: str


class PushSubscriptionKeys(BaseModel):
    p256dh: str
    auth: str


class PushSubscriptionRequest(BaseModel):
    endpoint: str
    keys: PushSubscriptionKeys


@app.get("/")
def index() -> FileResponse:
    return FileResponse("static/index.html")


@app.get("/hud")
def hud() -> FileResponse:
    return FileResponse("static/hud/index.html")


@app.api_route("/mobile", methods=["GET", "HEAD"])
def mobile() -> FileResponse:
    # no-store pra celular nunca servir uma versão antiga da página em cache
    # — os assets (style.css/main.js) têm ?v= pra forçar recarregar quando
    # a gente muda o visual; sem isso o navegador manteve o HTML antigo
    # mesmo depois do CSS ser reescrito.
    return FileResponse("static/mobile/index.html", headers={"Cache-Control": "no-store"})


@app.api_route("/apple-touch-icon.png", methods=["GET", "HEAD"])
@app.api_route("/apple-touch-icon-precomposed.png", methods=["GET", "HEAD"])
def apple_touch_icon() -> FileResponse:
    # iOS soga essas duas URLs na raiz do site por convenção, independente
    # de qualquer <link rel="apple-touch-icon"> na página — cobre o caso
    # do Safari já ter "aprendido" um ícone errado pra origem antes da tag
    # existir (foi exatamente o que aconteceu: o Pedro navegou no /mobile
    # várias vezes durante o debug de conexão, antes desse ícone existir).
    return FileResponse("static/mobile/icons/sofos-sphere-180.png")


@app.get("/sw.js")
def service_worker() -> FileResponse:
    # Servido na raiz (não em /static/mobile/sw.js) de propósito: o escopo
    # padrão de um service worker é a pasta de onde ele foi servido, então
    # servir de dentro de /static/mobile/ limitaria o controle a essa
    # pasta e o push nunca acordaria a aba do /mobile em si.
    return FileResponse(
        "static/mobile/sw.js",
        media_type="application/javascript",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/history")
def history(_: None = Depends(require_auth)) -> list[dict]:
    return get_all_messages()


@app.get("/api/lembretes/pendentes")
def lembretes_pendentes(_: None = Depends(require_auth)) -> list[dict]:
    """TODOS os lembretes ainda não confirmados — futuros e vencidos
    juntos, ordenados por data (ver lembretes.py). Antes só mostrava os
    vencidos, mas aí um lembrete marcado pra amanhã não aparecia em
    lugar nenhum do celular até vencer; agora aparece direto, e o
    front-end (main.js) marca visualmente qual já está atrasado
    comparando `quando` (horário local sem timezone) com a hora atual."""
    return listar_lembretes_pendentes()


@app.post("/api/lembretes/{lembrete_id}/confirmar")
def lembretes_confirmar(lembrete_id: int, _: None = Depends(require_auth)) -> dict:
    confirmar_lembrete_mobile(lembrete_id)
    return {"status": "ok"}


@app.get("/api/tasks/ativas")
def tasks_ativas(_: None = Depends(require_auth)) -> list[dict]:
    """Tarefas do Task Manager (tasks.py) ainda pendentes/agendadas —
    com prazo, recorrentes e por evento ("quando eu chegar em casa...")
    juntas. Devolve os campos crus (due_at, recurrence, trigger_type,
    trigger_data) e deixa o front-end (main.js) formatar pra exibição,
    mesmo padrão já usado pra /api/lembretes/pendentes."""
    return listar_tasks_ativas()


@app.post("/api/tasks/{task_id}/concluir")
def tasks_concluir(task_id: int, _: None = Depends(require_auth)) -> dict:
    mensagem = concluir_task_manualmente(task_id)
    return {"status": "ok", "mensagem": mensagem}


@app.post("/api/tasks/{task_id}/cancelar")
def tasks_cancelar(task_id: int, _: None = Depends(require_auth)) -> dict:
    mensagem = cancelar_task(task_id)
    return {"status": "ok", "mensagem": mensagem}


# Rotas antigas da "Lista" — a tela nova usa /api/tarefas (rotas_tarefas.py);
# estas ficam só pra uma aba do celular ainda aberta com o JS antigo.
@app.get("/api/tarefas-pessoais")
def tarefas_pessoais_pendentes(_: None = Depends(require_auth)) -> list[dict]:
    return [{**t, "texto": t["titulo"]} for t in tarefas_store.listar_tarefas_pendentes()]


@app.post("/api/tarefas-pessoais/{tarefa_id}/concluir")
def tarefas_pessoais_concluir(tarefa_id: int, _: None = Depends(require_auth)) -> dict:
    tarefas_store.concluir_tarefa(tarefa_id)
    return {"status": "ok"}


@app.post("/api/notificar")
def notificar(request: NotificarRequest, _: None = Depends(require_auth)) -> dict:
    """Aviso de outro programa do Pedro rodando na mesma máquina (hoje a
    Expansão/sala-futuro-alerta, que antes mandava tudo pelo Telegram):
    entra no histórico do chat (celular) e vai como push. Só aceita sem
    login vindo da própria máquina (require_auth libera loopback)."""
    from push import enviar_push

    titulo = request.titulo.strip() or "Sofos"
    texto = request.texto.strip()
    save_message("assistant", f"{titulo}\n\n{texto}" if texto else titulo)
    corpo = texto if len(texto) <= 180 else texto[:177].rstrip() + "..."
    # Aviso de WhatsApp não vai como push: a própria mensagem já toca no celular.
    if not titulo.startswith("💬"):
        enviar_push(titulo, corpo)
    return {"status": "ok"}


@app.get("/api/push/vapid-public-key")
def push_vapid_public_key(_: None = Depends(require_auth)) -> dict:
    """A chave pública é segura de expor — é o "endereço" que o navegador
    usa pra criptografar a inscrição, não dá acesso a mandar push (isso
    exige a privada, que só o servidor tem, ver push.py)."""
    return {"key": VAPID_PUBLIC_KEY}


@app.post("/api/push/subscribe")
def push_subscribe(request: PushSubscriptionRequest, _: None = Depends(require_auth)) -> dict:
    salvar_subscription_push(request.endpoint, request.keys.p256dh, request.keys.auth)
    return {"status": "ok"}


@app.get("/api/stats")
def stats(_: None = Depends(require_auth)) -> dict:
    return {
        "model": OLLAMA_MODEL,
        "model_online": is_model_online(),
        "messages": count_messages(),
        "memories": count_memories(),
        "knowledge_chunks": count_knowledge_chunks(),
    }


@app.post("/api/chat")
def chat(request: ChatRequest, _: None = Depends(require_auth)) -> StreamingResponse:
    def event_stream():
        localizacao = (request.lat, request.lon) if request.lat is not None and request.lon is not None else None
        for kind, value in stream_reply(request.message, localizacao):
            if kind == "text":
                safe_chunk = value.replace("\n", "\\n")
                yield f"data: {safe_chunk}\n\n"
            elif kind == "status":
                yield f"event: status\ndata: {value}\n\n"
        yield "event: done\ndata: end\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.post("/api/remember")
def remember(request: RememberRequest, _: None = Depends(require_auth)) -> dict:
    """LLM-free path for "lembre que X" — the frontend already extracted the
    fact deterministically (static/instantIntents.js), so this just writes
    it, without waiting on Ollama to decide the same obvious thing. Still
    logs both sides to `messages` so history/counts stay consistent with
    the normal /api/chat flow."""
    save_message("user", request.user_message)
    reply = remember_fact(request.content)
    save_message("assistant", reply)
    return {"reply": reply}


@app.post("/api/tts")
async def tts(request: TtsRequest, _: None = Depends(require_auth)) -> Response:
    audio = await synthesize_speech(request.text, rate=request.rate)
    # Piper devolve WAV, edge-tts/ElevenLabs devolvem MP3 — tipo errado
    # aqui faz o <audio> do navegador falhar silenciosamente ao decodificar.
    media_type = "audio/wav" if TTS_PROVIDER == "piper" else "audio/mpeg"
    return Response(content=audio, media_type=media_type)


@app.post("/api/transcrever")
async def transcrever_audio(
    audio: UploadFile = File(...), _: None = Depends(require_auth)
) -> dict:
    """Voz no celular (aba Chat do /mobile) — o navegador grava com
    MediaRecorder e manda o arquivo aqui pra transcrever, mesmo motor
    Whisper que o desktop usa (voz.py), só que direto do arquivo em vez
    de captar do microfone local."""
    import tempfile

    sufixo = Path(audio.filename or "audio.webm").suffix or ".webm"
    with tempfile.NamedTemporaryFile(suffix=sufixo, delete=False) as f:
        f.write(await audio.read())
        caminho = f.name

    try:
        texto = voz.transcrever_arquivo(caminho)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Não consegui transcrever: {exc}")
    finally:
        os.unlink(caminho)

    return {"texto": texto}


@app.post("/api/login")
def login(request: LoginRequest, http_request: Request) -> JSONResponse:
    source_ip = http_request.client.host if http_request.client else None

    if not verify_pin(request.pin):
        log_access("mobile", source_ip, "login", "PIN incorreto", success=False)
        raise HTTPException(status_code=401, detail="PIN incorreto.")

    token = create_session()
    log_access("mobile", source_ip, "login", "login bem-sucedido", success=True)

    response = JSONResponse({"token": token})
    # httpOnly cookie as a fallback auth path for requests that can't send a
    # custom header (ex: o link de download de arquivo, ou uma <img> apontada
    # pra um stream de câmera futuro); a JSON body's token é o que a página
    # mobile usa nas chamadas fetch() normais via header Authorization.
    #
    # secure=True exigiria HTTPS — o servidor mobile roda em HTTP puro (ver
    # abrir_servidor_remoto), então um cookie Secure nunca seria salvo pelo
    # navegador e esse fallback ficava morto (testado na prática: download
    # de arquivo dava 401 mesmo logado, porque dependia só desse cookie).
    # Tailscale já criptografa o tráfego entre os dispositivos, então HTTP
    # "puro" aqui não é texto plano na rede — segue seguro sem o Secure.
    response.set_cookie(
        "sofos_session",
        token,
        max_age=60 * 60 * 24 * 30,
        httponly=True,
        secure=http_request.url.scheme == "https",
        samesite="strict",
    )
    return response


@app.get("/api/whoami")
def whoami(_: None = Depends(require_auth)) -> dict:
    return {"status": "autenticado"}


@app.get("/api/files/list")
def files_list(path: str = "", _: None = Depends(require_auth)) -> dict:
    """Lista arquivos/pastas dentro da área permitida (mesmo sandbox do
    files.py) — usado pela aba Arquivos do celular pra navegar e baixar
    o que estiver na pasta OneDrive do Pedro (inclui Downloads via o
    alias "Downloads/...")."""
    try:
        target = resolve_path(path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not target.exists() or not target.is_dir():
        raise HTTPException(status_code=404, detail="Pasta não encontrada.")
    return {"path": path.strip("/\\"), "entries": list_files_entries(path)}


@app.get("/api/files/download")
def files_download(path: str, _: None = Depends(require_auth)) -> FileResponse:
    try:
        target = resolve_path(path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="Arquivo não encontrado.")
    return FileResponse(target, filename=target.name)


@app.post("/api/files/email")
async def files_email(request: EmailArquivoRequest, _: None = Depends(require_auth)) -> dict:
    """Manda um arquivo específico por e-mail direto da aba Arquivos do
    celular, sem precisar pedir pelo chat — reusa a mesma enviar_arquivo_email
    (correio.py) que o chat usa. SMTP é bloqueante, por isso o
    asyncio.to_thread (mesmo motivo do _synthesize_piper em tts.py)."""
    mensagem = await asyncio.to_thread(enviar_arquivo_email, request.path)
    return {"mensagem": mensagem}


@app.get("/api/webcam/stream")
def webcam_stream(request: Request, _: None = Depends(require_auth)) -> StreamingResponse:
    """Stream MJPEG ao vivo da webcam do quarto, consumido por um <img> na
    aba Câmera do celular (static/mobile) — autenticado pelo cookie de
    sessão do login() acima, já que <img> não manda header Authorization.
    A captura é aberta aqui (fora do generator) pra um erro de câmera virar
    um 503 de verdade, em vez de estourar depois que a resposta já começou."""
    try:
        captura = abrir_webcam()
    except WebcamIndisponivelError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return StreamingResponse(gerar_frames_mjpeg(captura, request), media_type=content_type_mjpeg())


class ClipeAlarmeRequest(BaseModel):
    nome_arquivo: str


@app.post("/api/alarme/clipe")
def alarme_clipe(request: ClipeAlarmeRequest, _: None = Depends(require_auth)) -> dict:
    """O alarme dispara no notebook (onde fica o Arduino), mas a webcam do
    quarto está nesta máquina: grava aqui e salva na pasta daqui
    (webcam.pedir_clipe_remoto do outro lado). Bloqueia os ~15 s da
    gravação — o FastAPI roda rota síncrona em thread própria."""
    caminho = alarme.gravar_clipe_local(request.nome_arquivo)
    if caminho is None:
        raise HTTPException(status_code=503, detail="Não consegui gravar o clipe agora.")
    return {"caminho": caminho}


@app.get("/api/alarme/clipe/{nome_arquivo}")
def alarme_clipe_arquivo(nome_arquivo: str, _: None = Depends(require_auth)) -> FileResponse:
    """O clipe guardado nesta máquina (a da webcam) — o notebook repassa
    pro celular (alarme_evento_video abaixo). FileResponse responde Range,
    que o <video> do Safari exige."""
    caminho = alarme.caminho_clipe_local(nome_arquivo)
    if caminho is None:
        raise HTTPException(status_code=404, detail="Clipe não encontrado.")
    return FileResponse(caminho, media_type="video/mp4")


def _evento_ou_404(evento_id: int) -> dict:
    evento = get_evento_alarme(evento_id)
    if evento is None:
        raise HTTPException(status_code=404, detail="Evento do alarme não encontrado.")
    return evento


@app.get("/api/alarme/eventos/{evento_id}")
def alarme_evento(evento_id: int, _: None = Depends(require_auth)) -> dict:
    """Tela do vídeo no celular (toque no push do alarme): diz se o clipe
    já está pronto, ainda gravando ou se não vai vir."""
    evento = _evento_ou_404(evento_id)
    return {"id": evento["id"], "detectado_em": evento["detectado_em"], "situacao": alarme.situacao_evento(evento)}


_CABECALHOS_VIDEO = ("content-length", "content-range", "accept-ranges", "last-modified", "etag")


@app.get("/api/alarme/eventos/{evento_id}/video", response_model=None)
def alarme_evento_video(evento_id: int, request: Request, _: None = Depends(require_auth)) -> Response:
    """O vídeo do evento pro <video> do celular (autenticado pelo cookie,
    igual a câmera). O arquivo mora no PC da webcam: se não estiver aqui,
    repassa de lá em streaming, junto com o Range."""
    evento = _evento_ou_404(evento_id)
    if not evento["video_path"]:
        raise HTTPException(status_code=404, detail="Esse evento ainda não tem vídeo.")
    nome = Path(evento["video_path"]).name
    local = alarme.caminho_clipe_local(nome)
    if local is not None:
        return FileResponse(local, media_type="video/mp4")
    if not webcam.SOFOS_WEBCAM_REMOTO_URL:
        raise HTTPException(status_code=404, detail="Clipe não encontrado.")
    resp = webcam.abrir_clipe_remoto(nome, request.headers.get("range"))
    if resp is None:
        raise HTTPException(status_code=503, detail="Não consegui buscar o vídeo no PC agora.")

    def repassar():
        try:
            yield from resp.iter_content(64 * 1024)
        finally:
            resp.close()

    cabecalhos = {k: v for k, v in resp.headers.items() if k.lower() in _CABECALHOS_VIDEO}
    return StreamingResponse(repassar(), status_code=resp.status_code, headers=cabecalhos, media_type="video/mp4")


# Capivaras da tela do vídeo do alarme: "esperando" é a arte do Pedro de
# processando vídeo (gerar_mascote.gerar_processando); "sem vídeo" ainda é
# a confusa do mascote do desktop.
_MASCOTE_MOBILE = {
    "esperando": Path("assets/alarme/processando.png"),
    "sem-video": Path("assets/mascot/confused/0.png"),
}


@app.get("/mascote/{nome}.png")
def mascote_png(nome: str) -> FileResponse:
    arquivo = _MASCOTE_MOBILE.get(nome)
    if arquivo is None:
        raise HTTPException(status_code=404)
    return FileResponse(arquivo, media_type="image/png")


@app.get("/api/webcam/frame")
def webcam_frame(_: None = Depends(require_auth)) -> Response:
    """Um frame só (JPEG), pra aba Câmera do celular fazer polling em vez
    de abrir o stream MJPEG multipart acima — ver comentário em
    capturar_frame_jpeg (webcam.py) sobre por que o stream não funciona
    no Safari/iOS."""
    jpeg = capturar_frame_jpeg()
    if jpeg is None:
        raise HTTPException(status_code=503, detail="Não consegui abrir a webcam do quarto agora.")
    return Response(content=jpeg, media_type="image/jpeg")


@app.get("/api/webcam/ao-vivo")
def webcam_ao_vivo(_: None = Depends(require_auth)) -> StreamingResponse:
    """Aba Câmera do celular: quadros em sequência numa resposta só (ver
    gerar_ao_vivo em webcam.py). No notebook, repassa a do PC."""
    return StreamingResponse(
        webcam.gerar_ao_vivo(), media_type="application/octet-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@app.get("/api/webcam/domino-stream")
def webcam_domino_stream(request: Request, _: None = Depends(require_auth)) -> StreamingResponse:
    """Mesma câmera, mas com o contador de peças de dominó (domino.py) em
    vez do rastreamento de mãos — consumido pelo widget (static/widget),
    que roda no mesmo PC (loopback), então cai no bypass de auth de
    require_auth sem precisar de PIN."""
    try:
        captura = abrir_webcam()
    except WebcamIndisponivelError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return StreamingResponse(gerar_frames_mjpeg_domino(captura, request), media_type=content_type_mjpeg())


@app.post("/api/webcam/domino-reset")
def webcam_domino_reset(_: None = Depends(require_auth)) -> dict:
    """Zera a contagem acumulada de peças — "Nova partida" no widget."""
    domino_resetar()
    return {"status": "ok"}


@app.get("/api/webcam/cartas-preview-stream")
def webcam_cartas_preview_stream(request: Request, _: None = Depends(require_auth)) -> StreamingResponse:
    """Preview ao vivo pro painel de Cartas do widget — igual o stream de
    mãos, mas guarda o último frame bruto (webcam.obter_ultimo_frame_cartas)
    a cada iteração, pra Ler/Capturar lerem direto dali em vez de precisar
    abrir a câmera de novo (ou depender do navegador tirar um print certo
    do <img>, que se mostrou instável na prática)."""
    try:
        captura = abrir_webcam()
    except WebcamIndisponivelError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return StreamingResponse(gerar_frames_mjpeg_cartas_preview(captura, request), media_type=content_type_mjpeg())


def _ultimo_frame_cartas_ou_503():
    frame = obter_ultimo_frame_cartas()
    if frame is None:
        raise HTTPException(
            status_code=503,
            detail="Sem imagem da câmera ainda — abre o preview de Cartas e espera carregar antes de capturar.",
        )
    return frame


@app.get("/api/cartas/status")
def cartas_status(_: None = Depends(require_auth)) -> dict:
    return cartas.calibrar_status()


@app.post("/api/cartas/calibrar-reiniciar")
def cartas_calibrar_reiniciar(_: None = Depends(require_auth)) -> dict:
    cartas.calibrar_reiniciar()
    return cartas.calibrar_status()


@app.post("/api/cartas/calibrar-proximo")
def cartas_calibrar_proximo(_: None = Depends(require_auth)) -> dict:
    """Mostra a carta da vez pra câmera e chama isso — usa o último frame
    do preview que já tá aberto (ver /api/webcam/cartas-preview-stream),
    não abre captura nova."""
    frame = _ultimo_frame_cartas_ou_503()
    return cartas.calibrar_capturar(frame)


@app.post("/api/cartas/ler")
def cartas_ler(_: None = Depends(require_auth)) -> dict:
    """Mesma ideia do calibrar-proximo acima — reconhece o valor
    comparando com os moldes calibrados. Só mostra na tela, não fala mais
    em voz (Pedro não queria narração)."""
    frame = _ultimo_frame_cartas_ou_503()
    valor, pontuacao, houve_carta, motivo = cartas.ler_carta(frame)

    if not houve_carta:
        texto = "Não vi nenhuma carta."
    elif valor is None:
        texto = "Vi uma carta, mas não reconheci o valor."
    else:
        texto = f"É o {valor}."

    return {
        "valor": valor,
        "pontuacao": pontuacao,
        "houve_carta": houve_carta,
        "motivo": motivo,
        "texto": texto,
    }
