from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from auth import create_session, init_auth_db, require_auth, verify_pin
from config import OLLAMA_MODEL
from db import (
    count_memories,
    count_messages,
    get_all_messages,
    init_access_log_db,
    init_db,
    init_downloads_db,
    log_access,
    save_message,
)
from files import list_files_entries, resolve_path
from knowledge import count_knowledge_chunks, init_knowledge_db
from llm_client import is_model_online, stream_reply
from memory import remember_fact
from tts import synthesize_speech

app = FastAPI(title="Sofos")

init_db()
init_knowledge_db()
init_auth_db()
init_access_log_db()
init_downloads_db()

app.mount("/static", StaticFiles(directory="static"), name="static")


class ChatRequest(BaseModel):
    message: str


class TtsRequest(BaseModel):
    text: str
    rate: float = 1.0


class LoginRequest(BaseModel):
    pin: str


class RememberRequest(BaseModel):
    content: str
    user_message: str


@app.get("/")
def index() -> FileResponse:
    return FileResponse("static/index.html")


@app.get("/hud")
def hud() -> FileResponse:
    return FileResponse("static/hud/index.html")


@app.get("/mobile")
def mobile() -> FileResponse:
    # no-store pra celular nunca servir uma versão antiga da página em cache
    # — os assets (style.css/main.js) têm ?v= pra forçar recarregar quando
    # a gente muda o visual; sem isso o navegador manteve o HTML antigo
    # mesmo depois do CSS ser reescrito.
    return FileResponse("static/mobile/index.html", headers={"Cache-Control": "no-store"})


@app.get("/api/history")
def history(_: None = Depends(require_auth)) -> list[dict]:
    return get_all_messages()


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
        for kind, value in stream_reply(request.message):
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
    return Response(content=audio, media_type="audio/mpeg")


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
