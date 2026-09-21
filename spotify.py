# ============================================================
#  SPOTIFY.PY — Integração com o Spotify (tocar/gerenciar playlists)
# ============================================================
#
#  Mesmo app do Spotify Developer Dashboard que o Personal IA do
#  IronTrack já usa (mesmo Client ID). Cada projeto guarda seu PRÓPRIO
#  token (esta conta Spotify, tokens deste app) na sua própria base —
#  sofos.db aqui, Supabase lá — mas os dois autorizam contra o mesmo app
#  registrado no Spotify.
#
#  OAuth: Authorization Code padrão (com SPOTIFY_CLIENT_SECRET, .env) se o
#  secret estiver configurado — mesmo fluxo do IronTrack. Sem secret, cai
#  pra Authorization Code + PKCE (dispensa client secret). Testado ao
#  vivo: com PKCE, toda ação de LER e de TOCAR funcionava, mas escrever em
#  playlist (adicionar/remover música) sempre voltava 403 Forbidden — com
#  escopo, dono da playlist e token todos corretos, mesmo trocando o
#  refresh pelo fluxo com secret em cima de um token que nasceu via PKCE.
#  Ainda não confirmado se um login novo, inteiro pelo fluxo com secret
#  (desde o /authorize, sem nenhum code_challenge), resolve de verdade.
#
#  O login (spotify_conectar/iniciar_login) só roda INTERATIVO, no
#  navegador do próprio PC: abre a tela de autorização do Spotify e
#  sobe um servidor HTTP local TEMPORÁRIO, só em 127.0.0.1 (nunca
#  exposto à rede/Tailscale — mesmo raciocínio de auth.py sobre
#  loopback = já é a própria máquina), que atende uma única requisição
#  (o callback do Spotify) e se desliga sozinho. Evita de propósito o
#  domínio HTTPS via Tailscale que o resto do Sofos usa (ver
#  SPOTIFY_REDIRECT_URI em config.py) — aquele nunca funcionou de
#  verdade pro Pedro.
#
#  Mesmo princípio de nunca confiar no LLM pra "fazer a conta sozinho"
#  (matematica.py, arduino.py, alarme.py...): aqui não tem conta
#  nenhuma pra fazer, mas o modelo NUNCA inventa um id de faixa/
#  playlist/dispositivo — toda busca (_buscar_faixa, _achar_playlist,
#  _achar_dispositivo) roda em código puro contra a API de verdade do
#  Spotify, e o modelo só fornece o nome em texto livre.

import base64
import hashlib
import re
import secrets
import threading
import urllib.parse
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import requests

import db
from config import SPOTIFY_CALLBACK_PORT, SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET, SPOTIFY_REDIRECT_URI

AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API_BASE = "https://api.spotify.com/v1"

# playlist-modify-private/public cobrem adicionar/remover faixa;
# user-read-currently-playing + user-read-playback-state cobrem "o que tá
# tocando" e a lista de dispositivos; user-modify-playback-state cobre
# mandar tocar em um dispositivo específico.
_SCOPES = (
    "user-read-currently-playing user-read-playback-state user-modify-playback-state "
    "playlist-read-private playlist-modify-private playlist-modify-public"
)


class SpotifyNaoConectadoError(Exception):
    pass


def _levantar_se_erro(resp: requests.Response) -> None:
    """Troca resp.raise_for_status() em toda chamada à API — aquele só bota
    "403 Client Error: Forbidden for url: ..." na exceção, SEM o corpo da
    resposta, que é onde o Spotify manda o motivo de verdade (ex: "You
    cannot add tracks to a playlist you don't own", "Insufficient client
    scope", "Player command failed: Premium required"). Testado ao vivo:
    sem o corpo, um 403 vira "tenta de novo" — com o corpo, vira um erro
    que dá pra agir em cima."""
    if not resp.ok:
        raise RuntimeError(f"{resp.status_code}: {resp.text}")


# ── PKCE ──────────────────────────────────────────────────────────────
def _gerar_code_verifier() -> str:
    return secrets.token_urlsafe(64)[:128]


def _gerar_code_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


# ── Login interativo + servidor de callback local ───────────────────────
_servidor_callback_ativo = False
_lock_servidor = threading.Lock()


class _CallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/callback":
            self.send_response(404)
            self.end_headers()
            return
        qs = urllib.parse.parse_qs(parsed.query)
        code = (qs.get("code") or [None])[0]
        state = (qs.get("state") or [None])[0]
        erro = (qs.get("error") or [None])[0]
        corpo = _finalizar_login(code, state, erro)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(corpo.encode("utf-8"))

    def log_message(self, format: str, *args) -> None:  # noqa: A002 — assinatura do BaseHTTPRequestHandler
        pass  # silencia o log padrão (senão poluiria o console do widget)


def _iniciar_servidor_callback() -> None:
    global _servidor_callback_ativo
    with _lock_servidor:
        if _servidor_callback_ativo:
            return
        _servidor_callback_ativo = True

    def _run() -> None:
        global _servidor_callback_ativo
        try:
            servidor = HTTPServer(("127.0.0.1", SPOTIFY_CALLBACK_PORT), _CallbackHandler)
            servidor.timeout = 300  # login abandonado depois de 5min: servidor desiste sozinho
            servidor.handle_request()  # atende só ESSA UMA requisição e sai
        except Exception as e:
            print(f"[SPOTIFY] servidor de callback local falhou: {e}")
        finally:
            with _lock_servidor:
                globals()["_servidor_callback_ativo"] = False

    threading.Thread(target=_run, daemon=True).start()


def iniciar_login() -> str:
    """Abre o navegador padrão do Pedro na tela de autorização do
    Spotify e sobe o servidor de callback local (ver acima). A
    confirmação de sucesso real só chega quando ele aprova no
    navegador — esta função só devolve a frase de "abri o navegador".

    Com SPOTIFY_CLIENT_SECRET configurado (.env), usa Authorization Code
    PADRÃO (mesmo fluxo do IronTrack) em vez de PKCE — testado ao vivo que
    só PKCE tomava 403 Forbidden ao escrever em playlist, mesmo com escopo/
    dono/token corretos. Sem secret configurado, cai pra PKCE de novo."""
    usa_secret = bool(SPOTIFY_CLIENT_SECRET)
    state = secrets.token_urlsafe(16)
    verifier = "" if usa_secret else _gerar_code_verifier()
    db.salvar_oauth_pendente_spotify(state, verifier or "-")

    params = {
        "client_id": SPOTIFY_CLIENT_ID,
        "response_type": "code",
        "redirect_uri": SPOTIFY_REDIRECT_URI,
        "scope": _SCOPES,
        "state": state,
    }
    if not usa_secret:
        params["code_challenge_method"] = "S256"
        params["code_challenge"] = _gerar_code_challenge(verifier)
    url = f"{AUTH_URL}?{urllib.parse.urlencode(params)}"

    _iniciar_servidor_callback()
    webbrowser.open(url)
    return "Abri o navegador pra você autorizar o Sofos no Spotify — depois de aprovar lá, pode fechar a aba."


def _finalizar_login(code: str | None, state: str | None, erro: str | None) -> str:
    if erro:
        return f"<html><body><h2>Autorização recusada pelo Spotify: {erro}</h2></body></html>"
    if not code or not state:
        return "<html><body><h2>Callback do Spotify inválido — faltou code ou state.</h2></body></html>"

    verifier = db.consumir_oauth_pendente_spotify(state)
    if verifier is None:
        return "<html><body><h2>Sessão de login expirada ou já usada — peça pro Sofos conectar de novo.</h2></body></html>"

    dados_post = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": SPOTIFY_REDIRECT_URI,
        "client_id": SPOTIFY_CLIENT_ID,
    }
    if SPOTIFY_CLIENT_SECRET:
        dados_post["client_secret"] = SPOTIFY_CLIENT_SECRET
    else:
        dados_post["code_verifier"] = verifier

    try:
        resp = requests.post(TOKEN_URL, data=dados_post, timeout=10)
        _levantar_se_erro(resp)
        dados = resp.json()
    except Exception as e:
        return f"<html><body><h2>Falha ao trocar o código por token: {e}</h2></body></html>"

    access_token = dados["access_token"]
    refresh_token = dados["refresh_token"]
    expira_em = (datetime.now(timezone.utc) + timedelta(seconds=dados["expires_in"] - 60)).isoformat()
    print(f"[SPOTIFY] login concluído — escopo concedido: {dados.get('scope')!r}")

    spotify_user_id = ""
    try:
        perfil = requests.get(f"{API_BASE}/me", headers={"Authorization": f"Bearer {access_token}"}, timeout=10)
        _levantar_se_erro(perfil)
        spotify_user_id = perfil.json().get("id", "")
    except Exception:
        pass  # não bloqueia o login por causa disso — o id só é informativo

    db.salvar_tokens_spotify(spotify_user_id, access_token, refresh_token, expira_em)
    return "<html><body><h2>Spotify conectado! Pode fechar essa aba.</h2></body></html>"


def spotify_conectar() -> str:
    return iniciar_login()


def desconectar() -> str:
    db.desconectar_spotify()
    return "Desconectei o Sofos do Spotify."


def spotify_desconectar() -> str:
    return desconectar()


def esta_conectado() -> bool:
    return db.obter_tokens_spotify() is not None


# ── Token (refresh sob demanda) ──────────────────────────────────────────
def _access_token_valido() -> str:
    conta = db.obter_tokens_spotify()
    if not conta:
        raise SpotifyNaoConectadoError()

    if datetime.now(timezone.utc) < datetime.fromisoformat(conta["expires_at"]):
        return conta["access_token"]

    dados_post = {
        "grant_type": "refresh_token",
        "refresh_token": conta["refresh_token"],
        "client_id": SPOTIFY_CLIENT_ID,
    }
    if SPOTIFY_CLIENT_SECRET:
        dados_post["client_secret"] = SPOTIFY_CLIENT_SECRET
    resp = requests.post(TOKEN_URL, data=dados_post, timeout=10)
    _levantar_se_erro(resp)
    dados = resp.json()
    novo_access = dados["access_token"]
    # O Spotify nem sempre manda um refresh_token novo — quando não manda,
    # o antigo continua valendo.
    novo_refresh = dados.get("refresh_token", conta["refresh_token"])
    nova_expira = (datetime.now(timezone.utc) + timedelta(seconds=dados["expires_in"] - 60)).isoformat()
    db.salvar_tokens_spotify(conta["spotify_user_id"], novo_access, novo_refresh, nova_expira)
    return novo_access


def _headers() -> dict:
    return {"Authorization": f"Bearer {_access_token_valido()}"}


# ── Busca (nunca confia em id inventado pelo modelo) ─────────────────────
def _buscar_faixa(query: str) -> dict | None:
    resp = requests.get(
        f"{API_BASE}/search", headers=_headers(), params={"q": query, "type": "track", "limit": 1}, timeout=10
    )
    _levantar_se_erro(resp)
    itens = resp.json().get("tracks", {}).get("items", [])
    if not itens:
        return None
    faixa = itens[0]
    return {
        "id": faixa["id"],
        "uri": faixa["uri"],
        "nome": faixa["name"],
        "artista": ", ".join(a["name"] for a in faixa["artists"]),
    }


def _listar_playlists() -> list[dict]:
    playlists: list[dict] = []
    url: str | None = f"{API_BASE}/me/playlists"
    params: dict | None = {"limit": 50}
    while url:
        resp = requests.get(url, headers=_headers(), params=params, timeout=10)
        _levantar_se_erro(resp)
        dados = resp.json()
        playlists.extend({"id": p["id"], "nome": p["name"]} for p in dados.get("items", []))
        url = dados.get("next")
        params = None  # a URL de "next" já vem com querystring própria
    return playlists


def _achar_playlist(nome_busca: str) -> dict | None:
    alvo = nome_busca.strip().lower()
    playlists = _listar_playlists()
    for p in playlists:  # match exato primeiro
        if p["nome"].strip().lower() == alvo:
            return p
    for p in playlists:  # depois substring
        if alvo in p["nome"].strip().lower():
            return p
    return None


def listar_dispositivos() -> list[dict]:
    resp = requests.get(f"{API_BASE}/me/player/devices", headers=_headers(), timeout=10)
    _levantar_se_erro(resp)
    return [
        {"id": d["id"], "nome": d["name"], "tipo": d["type"], "ativo": d["is_active"]}
        for d in resp.json().get("devices", [])
    ]


def _achar_dispositivo(nome_busca: str) -> dict | None:
    alvo = nome_busca.strip().lower()
    dispositivos = listar_dispositivos()
    for d in dispositivos:
        if d["nome"].strip().lower() == alvo:
            return d
    for d in dispositivos:
        if alvo in d["nome"].strip().lower():
            return d
    return None


def obter_musica_atual() -> dict | None:
    resp = requests.get(f"{API_BASE}/me/player/currently-playing", headers=_headers(), timeout=10)
    if resp.status_code == 204 or not resp.content:
        return None
    _levantar_se_erro(resp)
    item = resp.json().get("item")
    if not item:
        return None
    return {"nome": item["name"], "artista": ", ".join(a["name"] for a in item["artists"]), "uri": item["uri"]}


# ── Ações (chamadas pelas tools em tools_registry.py) ────────────────────
def adicionar_musica_playlist(nome_musica: str, nome_playlist: str) -> str:
    if not esta_conectado():
        return "O Sofos ainda não tá conectado ao Spotify — peça pra eu conectar primeiro."
    try:
        faixa = _buscar_faixa(nome_musica)
    except Exception as e:
        return f"Não consegui buscar essa música no Spotify: {e}"
    if faixa is None:
        return f"Não achei nenhuma música parecida com '{nome_musica}' no Spotify."

    try:
        playlist = _achar_playlist(nome_playlist)
    except Exception as e:
        return f"Não consegui listar suas playlists do Spotify: {e}"
    if playlist is None:
        return f"Não achei nenhuma playlist sua parecida com '{nome_playlist}'."

    try:
        resp = requests.post(
            f"{API_BASE}/playlists/{playlist['id']}/tracks", headers=_headers(), json={"uris": [faixa["uri"]]}, timeout=10
        )
        _levantar_se_erro(resp)
    except Exception as e:
        return f"Achei \"{faixa['nome']} — {faixa['artista']}\", mas não consegui adicionar na playlist: {e}"
    return f"Adicionei \"{faixa['nome']} — {faixa['artista']}\" na playlist \"{playlist['nome']}\"."


def remover_musica_playlist(nome_musica: str, nome_playlist: str) -> str:
    if not esta_conectado():
        return "O Sofos ainda não tá conectado ao Spotify — peça pra eu conectar primeiro."
    try:
        faixa = _buscar_faixa(nome_musica)
    except Exception as e:
        return f"Não consegui buscar essa música no Spotify: {e}"
    if faixa is None:
        return f"Não achei nenhuma música parecida com '{nome_musica}' no Spotify."

    try:
        playlist = _achar_playlist(nome_playlist)
    except Exception as e:
        return f"Não consegui listar suas playlists do Spotify: {e}"
    if playlist is None:
        return f"Não achei nenhuma playlist sua parecida com '{nome_playlist}'."

    try:
        resp = requests.delete(
            f"{API_BASE}/playlists/{playlist['id']}/tracks",
            headers=_headers(),
            json={"tracks": [{"uri": faixa["uri"]}]},
            timeout=10,
        )
        _levantar_se_erro(resp)
    except Exception as e:
        return f"Achei \"{faixa['nome']} — {faixa['artista']}\", mas não consegui remover da playlist: {e}"
    return f"Removi \"{faixa['nome']} — {faixa['artista']}\" da playlist \"{playlist['nome']}\"."


def musica_atual_texto() -> str:
    if not esta_conectado():
        return "O Sofos ainda não tá conectado ao Spotify."
    try:
        atual = obter_musica_atual()
    except Exception as e:
        return f"Não consegui ver o que tá tocando no Spotify: {e}"
    if atual is None:
        return "Não tem nada tocando no Spotify agora."
    return f"Tocando agora: \"{atual['nome']}\" — {atual['artista']}."


def adicionar_atual_playlist(nome_playlist: str) -> str:
    if not esta_conectado():
        return "O Sofos ainda não tá conectado ao Spotify — peça pra eu conectar primeiro."
    try:
        atual = obter_musica_atual()
    except Exception as e:
        return f"Não consegui ver o que tá tocando no Spotify: {e}"
    if atual is None:
        return "Não tem nenhuma música tocando no Spotify agora pra eu adicionar."

    try:
        playlist = _achar_playlist(nome_playlist)
    except Exception as e:
        return f"Não consegui listar suas playlists do Spotify: {e}"
    if playlist is None:
        return f"Não achei nenhuma playlist sua parecida com '{nome_playlist}'."

    try:
        resp = requests.post(
            f"{API_BASE}/playlists/{playlist['id']}/tracks", headers=_headers(), json={"uris": [atual["uri"]]}, timeout=10
        )
        _levantar_se_erro(resp)
    except Exception as e:
        return f"Vi que tá tocando \"{atual['nome']}\", mas não consegui adicionar na playlist: {e}"
    return f"Adicionei \"{atual['nome']} — {atual['artista']}\" (a que tá tocando agora) na playlist \"{playlist['nome']}\"."


def proxima_faixa() -> str:
    if not esta_conectado():
        return "O Sofos ainda não tá conectado ao Spotify — peça pra eu conectar primeiro."
    try:
        resp = requests.post(f"{API_BASE}/me/player/next", headers=_headers(), timeout=10)
        _levantar_se_erro(resp)
    except Exception as e:
        if "404" in str(e):
            return "Não tem nenhum dispositivo do Spotify ativo agora pra pular de música."
        return f"Não consegui pular pra próxima música: {e}"

    try:
        atual = obter_musica_atual()
    except Exception:
        atual = None
    return f"Próxima: \"{atual['nome']}\" — {atual['artista']}." if atual else "Pulei pra próxima música."


def faixa_anterior() -> str:
    """Simétrico a proxima_faixa (ver feedback sobre cobertura simétrica
    afirmativo/negativo do projeto) — "volta a música" merece o mesmo
    tratamento de "próxima música", não só uma direção."""
    if not esta_conectado():
        return "O Sofos ainda não tá conectado ao Spotify — peça pra eu conectar primeiro."
    try:
        resp = requests.post(f"{API_BASE}/me/player/previous", headers=_headers(), timeout=10)
        _levantar_se_erro(resp)
    except Exception as e:
        if "404" in str(e):
            return "Não tem nenhum dispositivo do Spotify ativo agora pra voltar a música."
        return f"Não consegui voltar pra música anterior: {e}"

    try:
        atual = obter_musica_atual()
    except Exception:
        atual = None
    return f"Voltando: \"{atual['nome']}\" — {atual['artista']}." if atual else "Voltei pra música anterior."


def dispositivos_texto() -> str:
    if not esta_conectado():
        return "O Sofos ainda não tá conectado ao Spotify."
    try:
        dispositivos = listar_dispositivos()
    except Exception as e:
        return f"Não consegui ver os dispositivos do Spotify: {e}"
    if not dispositivos:
        return "Não achei nenhum dispositivo do Spotify disponível agora — abre o app do Spotify em algum aparelho primeiro."
    linhas = [
        f"- {d['nome']} ({d['tipo']}){' — tocando agora' if d['ativo'] else ''}" for d in dispositivos
    ]
    return "Dispositivos do Spotify disponíveis:\n" + "\n".join(linhas)


def tocar_musica_dispositivo(nome_musica: str, nome_dispositivo: str) -> str:
    if not esta_conectado():
        return "O Sofos ainda não tá conectado ao Spotify — peça pra eu conectar primeiro."
    try:
        faixa = _buscar_faixa(nome_musica)
    except Exception as e:
        return f"Não consegui buscar essa música no Spotify: {e}"
    if faixa is None:
        return f"Não achei nenhuma música parecida com '{nome_musica}' no Spotify."

    try:
        dispositivo = _achar_dispositivo(nome_dispositivo)
    except Exception as e:
        return f"Não consegui ver os dispositivos do Spotify: {e}"
    if dispositivo is None:
        return (
            f"Não achei nenhum dispositivo do Spotify parecido com '{nome_dispositivo}' — "
            "ele precisa estar aberto/ativo em algum aparelho pra aparecer."
        )

    try:
        # Testado ao vivo (IronTrack, mesma API): mandar /play?device_id=X
        # direto pra um dispositivo que não é o ativo no momento costuma
        # voltar 404 "Not found" — precisa de uma transferência explícita de
        # playback antes. Alto-falantes tipo Amazon Echo (via integração da
        # Alexa) continuam rejeitando mesmo com essa transferência — nesse
        # caso o 404 é limitação da Amazon, não bug daqui.
        resp = requests.put(
            f"{API_BASE}/me/player", headers=_headers(), json={"device_ids": [dispositivo["id"]], "play": False}, timeout=10
        )
        _levantar_se_erro(resp)

        resp = requests.put(
            f"{API_BASE}/me/player/play",
            headers=_headers(),
            params={"device_id": dispositivo["id"]},
            json={"uris": [faixa["uri"]]},
            timeout=10,
        )
        _levantar_se_erro(resp)
    except Exception as e:
        return f"Achei \"{faixa['nome']} — {faixa['artista']}\", mas não consegui tocar em {dispositivo['nome']}: {e}"
    return f"Tocando \"{faixa['nome']} — {faixa['artista']}\" em {dispositivo['nome']}."


def tocar_musica(nome_musica: str) -> str:
    """"Toca X" sem dizer em qual dispositivo — usa o dispositivo ATIVO no
    momento (Spotify assume isso sozinho quando device_id não é passado).
    Diferente de tocar_musica_dispositivo: sem dispositivo pra resolver,
    não precisa da transferência explícita de playback antes."""
    if not esta_conectado():
        return "O Sofos ainda não tá conectado ao Spotify — peça pra eu conectar primeiro."
    try:
        faixa = _buscar_faixa(nome_musica)
    except Exception as e:
        return f"Não consegui buscar essa música no Spotify: {e}"
    if faixa is None:
        return f"Não achei nenhuma música parecida com '{nome_musica}' no Spotify."

    try:
        resp = requests.put(f"{API_BASE}/me/player/play", headers=_headers(), json={"uris": [faixa["uri"]]}, timeout=10)
        _levantar_se_erro(resp)
    except Exception as e:
        detalhe = str(e)
        if "NO_ACTIVE_DEVICE" in detalhe or "404" in detalhe:
            return (
                f"Achei \"{faixa['nome']} — {faixa['artista']}\", mas não tem nenhum dispositivo do Spotify "
                "ativo agora — abre o app em algum aparelho primeiro (ou diz em qual dispositivo tocar)."
            )
        return f"Achei \"{faixa['nome']} — {faixa['artista']}\", mas não consegui tocar: {e}"
    return f"Tocando \"{faixa['nome']} — {faixa['artista']}\"."


def tocar_playlist(nome_playlist: str, aleatorio: bool = False, musica_inicial: str | None = None) -> str:
    """Toca a playlist inteira (context_uri, não uma lista de faixas) —
    diferente de tocar_musica/tocar_musica_dispositivo, que tocam UMA
    faixa. musica_inicial vira o "offset" de onde a playlist começa;
    aleatorio liga o shuffle ANTES de mandar tocar (Spotify recomenda essa
    ordem — ligar depois de já estar tocando é menos confiável)."""
    if not esta_conectado():
        return "O Sofos ainda não tá conectado ao Spotify — peça pra eu conectar primeiro."
    try:
        playlist = _achar_playlist(nome_playlist)
    except Exception as e:
        return f"Não consegui listar suas playlists do Spotify: {e}"
    if playlist is None:
        return f"Não achei nenhuma playlist sua parecida com '{nome_playlist}'."

    faixa_inicial = None
    if musica_inicial:
        try:
            faixa_inicial = _buscar_faixa(musica_inicial)
        except Exception as e:
            return f"Não consegui buscar '{musica_inicial}' no Spotify: {e}"
        if faixa_inicial is None:
            return (
                f"Achei a playlist \"{playlist['nome']}\", mas não achei nenhuma música parecida com "
                f"'{musica_inicial}' nela pra começar por ela."
            )

    try:
        if aleatorio:
            resp = requests.put(f"{API_BASE}/me/player/shuffle", headers=_headers(), params={"state": "true"}, timeout=10)
            _levantar_se_erro(resp)

        corpo: dict = {"context_uri": f"spotify:playlist:{playlist['id']}"}
        if faixa_inicial:
            corpo["offset"] = {"uri": faixa_inicial["uri"]}
        resp = requests.put(f"{API_BASE}/me/player/play", headers=_headers(), json=corpo, timeout=10)
        _levantar_se_erro(resp)
    except Exception as e:
        return f"Achei a playlist \"{playlist['nome']}\", mas não consegui tocar: {e}"

    detalhes = []
    if aleatorio:
        detalhes.append("em ordem aleatória")
    if faixa_inicial:
        detalhes.append(f"começando por \"{faixa_inicial['nome']} — {faixa_inicial['artista']}\"")
    sufixo = f" ({', '.join(detalhes)})" if detalhes else ""
    return f"Tocando a playlist \"{playlist['nome']}\"{sufixo}."


def pausar() -> str:
    if not esta_conectado():
        return "O Sofos ainda não tá conectado ao Spotify — peça pra eu conectar primeiro."
    try:
        resp = requests.put(f"{API_BASE}/me/player/pause", headers=_headers(), timeout=10)
        _levantar_se_erro(resp)
    except Exception as e:
        if "404" in str(e):
            return "Não tem nenhum dispositivo do Spotify ativo agora pra pausar."
        return f"Não consegui pausar: {e}"
    return "Pausei o Spotify."


def retomar() -> str:
    """Sem uris/context_uri no corpo — o Spotify retoma de onde parou
    sozinho (diferente de tocar_musica, que sempre troca pra uma faixa
    NOVA)."""
    if not esta_conectado():
        return "O Sofos ainda não tá conectado ao Spotify — peça pra eu conectar primeiro."
    try:
        resp = requests.put(f"{API_BASE}/me/player/play", headers=_headers(), timeout=10)
        _levantar_se_erro(resp)
    except Exception as e:
        if "404" in str(e):
            return "Não tem nenhum dispositivo do Spotify ativo agora pra retomar."
        return f"Não consegui retomar a música: {e}"
    return "Retomei o Spotify."


def repetir(modo: str) -> str:
    """modo: "track" (repete só a música atual em loop), "context" (repete
    a playlist/álbum inteiro), "off" (desliga o repeat)."""
    if modo not in ("track", "context", "off"):
        return f"Modo de repeat inválido: '{modo}' (use música, playlist ou desligado)."
    if not esta_conectado():
        return "O Sofos ainda não tá conectado ao Spotify — peça pra eu conectar primeiro."
    try:
        resp = requests.put(f"{API_BASE}/me/player/repeat", headers=_headers(), params={"state": modo}, timeout=10)
        _levantar_se_erro(resp)
    except Exception as e:
        if "404" in str(e):
            return "Não tem nenhum dispositivo do Spotify ativo agora pra mexer no repeat."
        return f"Não consegui mudar o repeat: {e}"
    frase = {"track": "Repeat ligado só nessa música.", "context": "Repeat ligado pra playlist/álbum inteiro.", "off": "Repeat desligado."}
    return frase[modo]


def adicionar_fila(nome_musica: str) -> str:
    """Diferente de tocar_musica: entra DEPOIS da faixa atual, sem
    interromper o que já está tocando."""
    if not esta_conectado():
        return "O Sofos ainda não tá conectado ao Spotify — peça pra eu conectar primeiro."
    try:
        faixa = _buscar_faixa(nome_musica)
    except Exception as e:
        return f"Não consegui buscar essa música no Spotify: {e}"
    if faixa is None:
        return f"Não achei nenhuma música parecida com '{nome_musica}' no Spotify."

    try:
        resp = requests.post(
            f"{API_BASE}/me/player/queue", headers=_headers(), params={"uri": faixa["uri"]}, timeout=10
        )
        _levantar_se_erro(resp)
    except Exception as e:
        if "404" in str(e):
            return (
                f"Achei \"{faixa['nome']} — {faixa['artista']}\", mas não tem nenhum dispositivo do Spotify "
                "ativo agora pra colocar na fila."
            )
        return f"Achei \"{faixa['nome']} — {faixa['artista']}\", mas não consegui colocar na fila: {e}"
    return f"Coloquei \"{faixa['nome']} — {faixa['artista']}\" na fila."


def listar_playlists_texto() -> str:
    if not esta_conectado():
        return "O Sofos ainda não tá conectado ao Spotify."
    try:
        playlists = _listar_playlists()
    except Exception as e:
        return f"Não consegui listar suas playlists do Spotify: {e}"
    if not playlists:
        return "Você não tem nenhuma playlist no Spotify."
    linhas = "\n".join(f"- {p['nome']}" for p in playlists)
    return f"Suas playlists do Spotify:\n{linhas}"


def historico_recente_texto() -> str:
    if not esta_conectado():
        return "O Sofos ainda não tá conectado ao Spotify."
    try:
        resp = requests.get(f"{API_BASE}/me/player/recently-played", headers=_headers(), params={"limit": 10}, timeout=10)
        _levantar_se_erro(resp)
    except Exception as e:
        return f"Não consegui ver o histórico do Spotify: {e}"
    itens = resp.json().get("items", [])
    if not itens:
        return "Não achei nenhuma música no seu histórico recente do Spotify."
    linhas = []
    for item in itens:
        faixa = item.get("track", {})
        nome = faixa.get("name", "?")
        artistas = ", ".join(a["name"] for a in faixa.get("artists", []))
        linhas.append(f"- {nome} — {artistas}")
    return "Últimas músicas que você ouviu no Spotify:\n" + "\n".join(linhas)


def mais_ouvidas_texto() -> str:
    if not esta_conectado():
        return "O Sofos ainda não tá conectado ao Spotify."
    try:
        resp = requests.get(
            f"{API_BASE}/me/top/tracks", headers=_headers(), params={"limit": 10, "time_range": "short_term"}, timeout=10
        )
        _levantar_se_erro(resp)
    except Exception as e:
        return f"Não consegui ver suas músicas mais ouvidas: {e}"
    itens = resp.json().get("items", [])
    if not itens:
        return "Não achei dados suficientes de escuta recente pra saber suas músicas mais ouvidas."
    linhas = [f"- {faixa['name']} — {', '.join(a['name'] for a in faixa.get('artists', []))}" for faixa in itens]
    return "Suas músicas mais ouvidas no Spotify (últimas semanas):\n" + "\n".join(linhas)


# ── Regex fast-path (chat/voz, ver widget.py) ────────────────────────────
# Mesmo motivo de matematica.py's eh_pedido_de_resolver_matematica: testado
# ao vivo que o modelo local (qwen2.5:7b) às vezes só CONVERSA sobre
# Spotify em vez de chamar a ferramenta (ex: "vou conectar pra você, qual
# música quer ouvir?" sem executar nada) — cobrir as frases mais comuns
# aqui garante execução determinística antes de depender do tool-calling.
# Frases fora desse vocabulário ainda caem no tool-calling do Ollama como
# segunda tentativa (ver widget.py).
_PEDIDO_CONECTAR = re.compile(r"\b(conecta|loga|autoriza)r?\s+(o\s+)?spotify\b", re.IGNORECASE)
_PEDIDO_DESCONECTAR = re.compile(r"\b(desconecta|desvincula|desloga)r?\s+(o\s+)?spotify\b", re.IGNORECASE)

_PEDIDO_MUSICA_ATUAL = re.compile(
    r"\b(o\s+que\s+(t[áa]|est[áa])\s+tocando|qual\s+(a\s+)?m[úu]sica\s+(t[áa]|est[áa])\s+tocando|"
    r"que\s+m[úu]sica\s+[ée]\s+essa)\b",
    re.IGNORECASE,
)

_PEDIDO_LISTAR_DISPOSITIVOS = re.compile(
    r"\bdispositivos?\b.*\bspotify\b|\bspotify\b.*\bdispositivos?\b", re.IGNORECASE
)

_PEDIDO_PROXIMA_FAIXA = re.compile(
    r"\b(pr[óo]xima\s+(m[úu]sica|faixa)|pul(a|ar)\s+(essa\s+|a\s+)?m[úu]sica|passa\s+(essa\s+|a\s+)?m[úu]sica)\b",
    re.IGNORECASE,
)

# Simétrico a _PEDIDO_PROXIMA_FAIXA de propósito (ver feedback do projeto
# sobre cobertura simétrica afirmativo/negativo) — "volta"/"anterior"
# merecem o mesmo cuidado de regex que "próxima"/"pula".
_PEDIDO_FAIXA_ANTERIOR = re.compile(
    r"\b(m[úu]sica\s+anterior|faixa\s+anterior|volt(a|ar)\s+(essa\s+|a\s+)?m[úu]sica)\b", re.IGNORECASE
)

_PEDIDO_PAUSAR = re.compile(r"\bpausa[r]?\s+(a\s+m[úu]sica|o\s+spotify)\b|\bp[áa]ra\s+(a\s+)?m[úu]sica\b", re.IGNORECASE)

_PEDIDO_RETOMAR = re.compile(
    r"\b(continua|retoma|despausa)[r]?\s+(a\s+m[úu]sica|o\s+spotify|tocando)\b|\bcontinua\s+tocando\b", re.IGNORECASE
)

# Checado ANTES de _PEDIDO_REPETIR_PLAYLIST/_PEDIDO_REPETIR_OFF de
# propósito: "repete a playlist"/"tira o repeat" não podem cair aqui.
_PEDIDO_REPETIR_MUSICA = re.compile(
    r"\brepet(e|ir)\s+(essa\s+|a\s+)?m[úu]sica\b|\b(fica|ficar)\s+repetindo\s+(essa\s+|a\s+)?m[úu]sica\b|"
    r"\bcoloca\s+(essa\s+)?m[úu]sica\s+em\s+loop\b",
    re.IGNORECASE,
)

_PEDIDO_REPETIR_PLAYLIST = re.compile(
    r"\brepet(e|ir)\s+(a\s+)?playlist\b|\brepet(e|ir)\s+tudo\b|\b(fica|ficar)\s+repetindo\s+(a\s+)?playlist\b",
    re.IGNORECASE,
)

_PEDIDO_REPETIR_OFF = re.compile(
    r"\b(tira|desliga|desativa)[r]?\s+o\s+repeat\b|\bpara\s+de\s+repetir\b|\bsai\s+do\s+repeat\b", re.IGNORECASE
)

# Checado ANTES de _PEDIDO_ADICIONAR_MUSICA de propósito: "coloca X na
# FILA" é um pedido diferente de "coloca X na PLAYLIST" — fila não mexe em
# playlist nenhuma, só entra depois da faixa atual sem interromper.
_PEDIDO_ADICIONAR_FILA = re.compile(
    r"\b(coloca|adiciona|bota|p[õo]e)\s+(a\s+m[úu]sica\s+)?(?P<musica>.+?)\s+na\s+fila\s*[.!?]*\s*$",
    re.IGNORECASE,
)

_PEDIDO_LISTAR_PLAYLISTS = re.compile(
    r"\b(quais|que)\s+playlists?\s+eu\s+tenho\b|\bminhas\s+playlists?\b|\blista[r]?\s+(minhas\s+)?playlists?\b",
    re.IGNORECASE,
)

_PEDIDO_HISTORICO_RECENTE = re.compile(
    r"\b([úu]ltimas?\s+m[úu]sicas?\s+(que\s+)?(eu\s+)?ouvi|o\s+que\s+eu\s+ouvi\s+antes|hist[óo]rico\s+(do\s+)?spotify)\b",
    re.IGNORECASE,
)

_PEDIDO_MAIS_OUVIDAS = re.compile(
    r"\bm[úu]sicas?\s+mais\s+(ouvidas?|tocadas?|escutadas?)\b|\btop\s+m[úu]sicas?\b", re.IGNORECASE
)

# Checado ANTES de _PEDIDO_ADICIONAR_MUSICA de propósito: "bota essa
# música/a que eu tô ouvindo na playlist X" não tem nome de faixa nenhum
# pra buscar — sem essa ordem, o padrão genérico abaixo tentaria (e
# falharia) buscar "essa música" ou "a música que eu tô ouvindo" no
# Spotify literalmente.
_PEDIDO_ADICIONAR_ATUAL = re.compile(
    r"\b(adiciona|coloca|bota|p[õo]e)\s+"
    r"(essa\s+m[úu]sica|a\s+m[úu]sica\s+(que\s+)?(eu\s+)?(t[óo]|estou|to)\s+ouvindo|a\s+(m[úu]sica\s+)?atual)\b"
    r".*?\b(na|pra|para|em|a)\s+(minha\s+)?playlist\s+(?P<playlist>.+?)\s*[.!?]*\s*$",
    re.IGNORECASE,
)

_PEDIDO_REMOVER_MUSICA = re.compile(
    r"\b(remove|tira|exclui|apaga)\s+(a\s+m[úu]sica\s+)?(?P<musica>.+?)\s+"
    r"da\s+(minha\s+)?playlist\s+(?P<playlist>.+?)\s*[.!?]*\s*$",
    re.IGNORECASE,
)

_PEDIDO_ADICIONAR_MUSICA = re.compile(
    r"\b(adiciona|coloca|bota|p[õo]e)\s+(a\s+m[úu]sica\s+)?(?P<musica>.+?)\s+"
    r"(na|pra|para|em|a)\s+(minha\s+)?playlist\s+(?P<playlist>.+?)\s*[.!?]*\s*$",
    re.IGNORECASE,
)

# Checadas ANTES de _PEDIDO_TOCAR_DISPOSITIVO/_PEDIDO_TOCAR_MUSICA de
# propósito: a palavra "playlist" torna a intenção inequívoca (tocar a
# PLAYLIST inteira via context_uri, não uma faixa via uris) — sem checar
# antes, "toca a playlist Rap" cairia no padrão genérico de tocar UMA
# música e tentaria buscar "a playlist Rap" como nome de faixa.
_PEDIDO_TOCAR_PLAYLIST_INICIO = re.compile(
    r"\btoca[r]?\s+(a\s+|minha\s+)?playlist\s+(?P<playlist>.+?)\s+"
    r"(come[çc]ando\s+(por|com|de)|a\s+partir\s+d[ae])\s+(?P<musica_inicial>.+?)\s*[.!?]*\s*$",
    re.IGNORECASE,
)

_PEDIDO_TOCAR_PLAYLIST_ALEATORIA = re.compile(
    r"\btoca[r]?\s+(a\s+|minha\s+)?playlist\s+(?P<playlist>.+?)\s+"
    r"(aleat[óo]ri[oa]|embaralhad[ao]|no\s+shuffle|com\s+shuffle)\s*[.!?]*\s*$",
    re.IGNORECASE,
)

_PEDIDO_TOCAR_PLAYLIST = re.compile(
    r"\btoca[r]?\s+(a\s+|minha\s+)?playlist\s+(?P<playlist>.+?)\s*[.!?]*\s*$", re.IGNORECASE
)

_PEDIDO_TOCAR_DISPOSITIVO = re.compile(
    r"\btoca[r]?\s+(a\s+m[úu]sica\s+)?(?P<musica>.+?)\s+(no|na|em)\s+(?P<dispositivo>.+?)\s*[.!?]*\s*$",
    re.IGNORECASE,
)

# Checado DEPOIS de _PEDIDO_TOCAR_DISPOSITIVO de propósito: só cai aqui
# quando não tem "no/na/em <dispositivo>" nenhum — toca no dispositivo
# ATIVO no momento (mesmo padrão de omitir device_id na API do Spotify).
_PEDIDO_TOCAR_MUSICA = re.compile(
    r"\btoca[r]?\s+(a\s+m[úu]sica\s+)?(?P<musica>.+?)\s*[.!?]*\s*$", re.IGNORECASE
)


def eh_pedido_spotify(texto: str) -> bool:
    return bool(
        _PEDIDO_CONECTAR.search(texto)
        or _PEDIDO_DESCONECTAR.search(texto)
        or _PEDIDO_ADICIONAR_ATUAL.search(texto)
        or _PEDIDO_REMOVER_MUSICA.search(texto)
        or _PEDIDO_ADICIONAR_FILA.search(texto)
        or _PEDIDO_ADICIONAR_MUSICA.search(texto)
        or _PEDIDO_TOCAR_PLAYLIST_INICIO.search(texto)
        or _PEDIDO_TOCAR_PLAYLIST_ALEATORIA.search(texto)
        or _PEDIDO_TOCAR_PLAYLIST.search(texto)
        or _PEDIDO_TOCAR_DISPOSITIVO.search(texto)
        or _PEDIDO_TOCAR_MUSICA.search(texto)
        or _PEDIDO_LISTAR_DISPOSITIVOS.search(texto)
        or _PEDIDO_MUSICA_ATUAL.search(texto)
        or _PEDIDO_PROXIMA_FAIXA.search(texto)
        or _PEDIDO_FAIXA_ANTERIOR.search(texto)
        or _PEDIDO_PAUSAR.search(texto)
        or _PEDIDO_RETOMAR.search(texto)
        or _PEDIDO_REPETIR_MUSICA.search(texto)
        or _PEDIDO_REPETIR_PLAYLIST.search(texto)
        or _PEDIDO_REPETIR_OFF.search(texto)
        or _PEDIDO_LISTAR_PLAYLISTS.search(texto)
        or _PEDIDO_HISTORICO_RECENTE.search(texto)
        or _PEDIDO_MAIS_OUVIDAS.search(texto)
    )


_ASPAS = '"“”\'‘’'


def _limpar(valor: str) -> str:
    """Tira espaço e aspas (retas ou curvas) das bordas — testado ao vivo
    que colar o comando com aspas ao redor (copiando um exemplo, ex: "Sofos,
    adiciona X na playlist Y") gruda a aspa de fechamento no último grupo
    capturado (ex: playlist='Rap"'), fazendo a busca falhar por um caractere
    a mais que o usuário nem quis dizer."""
    return valor.strip().strip(_ASPAS).strip()


def resolver_pedido_spotify(texto: str) -> str | None:
    """None se o texto não bater com nenhum pedido de Spotify conhecido —
    quem chama (widget.py) segue pro próximo caso do dispatch."""
    texto = _limpar(texto)

    if _PEDIDO_CONECTAR.search(texto):
        return iniciar_login()
    if _PEDIDO_DESCONECTAR.search(texto):
        return desconectar()

    m = _PEDIDO_ADICIONAR_ATUAL.search(texto)
    if m:
        return adicionar_atual_playlist(_limpar(m.group("playlist")))

    m = _PEDIDO_REMOVER_MUSICA.search(texto)
    if m:
        return remover_musica_playlist(_limpar(m.group("musica")), _limpar(m.group("playlist")))

    m = _PEDIDO_ADICIONAR_FILA.search(texto)
    if m:
        return adicionar_fila(_limpar(m.group("musica")))

    m = _PEDIDO_ADICIONAR_MUSICA.search(texto)
    if m:
        return adicionar_musica_playlist(_limpar(m.group("musica")), _limpar(m.group("playlist")))

    m = _PEDIDO_TOCAR_PLAYLIST_INICIO.search(texto)
    if m:
        return tocar_playlist(_limpar(m.group("playlist")), musica_inicial=_limpar(m.group("musica_inicial")))

    m = _PEDIDO_TOCAR_PLAYLIST_ALEATORIA.search(texto)
    if m:
        return tocar_playlist(_limpar(m.group("playlist")), aleatorio=True)

    m = _PEDIDO_TOCAR_PLAYLIST.search(texto)
    if m:
        return tocar_playlist(_limpar(m.group("playlist")))

    m = _PEDIDO_TOCAR_DISPOSITIVO.search(texto)
    if m:
        return tocar_musica_dispositivo(_limpar(m.group("musica")), _limpar(m.group("dispositivo")))

    m = _PEDIDO_TOCAR_MUSICA.search(texto)
    if m:
        return tocar_musica(_limpar(m.group("musica")))

    if _PEDIDO_LISTAR_DISPOSITIVOS.search(texto):
        return dispositivos_texto()

    if _PEDIDO_MUSICA_ATUAL.search(texto):
        return musica_atual_texto()

    if _PEDIDO_PROXIMA_FAIXA.search(texto):
        return proxima_faixa()

    if _PEDIDO_FAIXA_ANTERIOR.search(texto):
        return faixa_anterior()

    if _PEDIDO_PAUSAR.search(texto):
        return pausar()

    if _PEDIDO_RETOMAR.search(texto):
        return retomar()

    if _PEDIDO_REPETIR_MUSICA.search(texto):
        return repetir("track")

    if _PEDIDO_REPETIR_PLAYLIST.search(texto):
        return repetir("context")

    if _PEDIDO_REPETIR_OFF.search(texto):
        return repetir("off")

    if _PEDIDO_LISTAR_PLAYLISTS.search(texto):
        return listar_playlists_texto()

    if _PEDIDO_HISTORICO_RECENTE.search(texto):
        return historico_recente_texto()

    if _PEDIDO_MAIS_OUVIDAS.search(texto):
        return mais_ouvidas_texto()

    return None


# ── Tools (tool-calling do LLM, ver tools_registry.py) ───────────────────
# Cada uma força o modelo a extrair só os NOMES em texto livre — quem
# resolve pra id de verdade é sempre o código acima (_buscar_faixa,
# _achar_playlist, _achar_dispositivo), nunca o modelo.

SPOTIFY_CONECTAR_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_conectar",
        "description": (
            "Inicia o login do Sofos no Spotify, abrindo o navegador do Pedro pra ele autorizar. "
            "Use quando o usuário pedir pra conectar/logar/autorizar o Spotify, ou quando outra "
            "ferramenta do Spotify disser que ele ainda não está conectado."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

SPOTIFY_DESCONECTAR_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_desconectar",
        "description": "Desconecta o Sofos do Spotify (apaga os tokens salvos). Use quando o usuário pedir pra desconectar/desvincular o Spotify.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

SPOTIFY_ADICIONAR_MUSICA_PLAYLIST_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_adicionar_musica_playlist",
        "description": (
            "Busca uma música pelo nome no Spotify e adiciona numa playlist do usuário. Use quando "
            "o usuário pedir pra adicionar/colocar/botar uma música ESPECÍFICA (que ele nomeou) numa playlist."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "nome_musica": {"type": "string", "description": "Nome da música (e artista, se souber) a buscar no Spotify."},
                "nome_playlist": {"type": "string", "description": "Nome (ou parte do nome) da playlist do usuário."},
            },
            "required": ["nome_musica", "nome_playlist"],
        },
    },
}

SPOTIFY_REMOVER_MUSICA_PLAYLIST_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_remover_musica_playlist",
        "description": "Busca uma música pelo nome no Spotify e remove de uma playlist do usuário.",
        "parameters": {
            "type": "object",
            "properties": {
                "nome_musica": {"type": "string", "description": "Nome da música (e artista, se souber) a buscar no Spotify."},
                "nome_playlist": {"type": "string", "description": "Nome (ou parte do nome) da playlist do usuário."},
            },
            "required": ["nome_musica", "nome_playlist"],
        },
    },
}

SPOTIFY_MUSICA_ATUAL_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_musica_atual",
        "description": "Diz qual música está tocando agora no Spotify do usuário. Não recebe argumento nenhum.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

SPOTIFY_ADICIONAR_ATUAL_PLAYLIST_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_adicionar_atual_playlist",
        "description": (
            "Pega a música que está tocando AGORA no Spotify (sem o usuário precisar dizer o nome) e "
            "adiciona numa playlist. Use quando o usuário disser algo como 'bota essa música na playlist X' "
            "ou 'adiciona a música que eu tô ouvindo em tal playlist', sem nomear a música."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "nome_playlist": {"type": "string", "description": "Nome (ou parte do nome) da playlist do usuário."},
            },
            "required": ["nome_playlist"],
        },
    },
}

SPOTIFY_LISTAR_DISPOSITIVOS_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_listar_dispositivos",
        "description": "Lista os dispositivos do Spotify disponíveis agora (alto-falantes, celulares, PCs com o app aberto). Não recebe argumento nenhum.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

SPOTIFY_PROXIMA_FAIXA_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_proxima_faixa",
        "description": "Pula pra próxima música da fila no Spotify. Não recebe argumento nenhum.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

SPOTIFY_FAIXA_ANTERIOR_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_faixa_anterior",
        "description": "Volta pra música anterior no Spotify. Não recebe argumento nenhum.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

SPOTIFY_TOCAR_MUSICA_DISPOSITIVO_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_tocar_musica_dispositivo",
        "description": (
            "Busca uma música pelo nome no Spotify e manda tocar em um dispositivo específico "
            "(ex: 'toca Sicko Mode no Echo Pop de Pedro'). O dispositivo precisa estar aberto/ativo."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "nome_musica": {"type": "string", "description": "Nome da música (e artista, se souber) a buscar no Spotify."},
                "nome_dispositivo": {"type": "string", "description": "Nome (ou parte do nome) do dispositivo/alto-falante do Spotify."},
            },
            "required": ["nome_musica", "nome_dispositivo"],
        },
    },
}

SPOTIFY_TOCAR_MUSICA_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_tocar_musica",
        "description": (
            "Busca uma música pelo nome no Spotify e manda tocar no dispositivo ATIVO no momento "
            "(sem o usuário dizer qual dispositivo). Use pra 'toca X', sem menção a nenhum aparelho específico — "
            "se o usuário citar um dispositivo, use spotify_tocar_musica_dispositivo em vez desta."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "nome_musica": {"type": "string", "description": "Nome da música (e artista, se souber) a buscar no Spotify."},
            },
            "required": ["nome_musica"],
        },
    },
}

SPOTIFY_TOCAR_PLAYLIST_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_tocar_playlist",
        "description": (
            "Toca uma playlist INTEIRA do usuário (não uma música só). Use quando o usuário pedir pra tocar/"
            "colocar uma playlist, opcionalmente em ordem aleatória (shuffle) e/ou começando por uma música "
            "específica dentro dela."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "nome_playlist": {"type": "string", "description": "Nome (ou parte do nome) da playlist do usuário."},
                "aleatorio": {
                    "type": "boolean",
                    "description": "true se o usuário pediu ordem aleatória/embaralhada/shuffle.",
                },
                "musica_inicial": {
                    "type": "string",
                    "description": "Nome da música pra começar a playlist por ela, se o usuário especificou uma. Omita se não foi pedido.",
                },
            },
            "required": ["nome_playlist"],
        },
    },
}

SPOTIFY_PAUSAR_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_pausar",
        "description": "Pausa o que está tocando no Spotify agora. Não recebe argumento nenhum.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

SPOTIFY_RETOMAR_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_retomar",
        "description": "Retoma/continua o que estava pausado no Spotify, de onde parou. Não recebe argumento nenhum.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

SPOTIFY_REPETIR_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_repetir",
        "description": "Liga ou desliga o repeat (loop) no Spotify.",
        "parameters": {
            "type": "object",
            "properties": {
                "modo": {
                    "type": "string",
                    "enum": ["track", "context", "off"],
                    "description": (
                        "'track' repete só a música atual em loop, 'context' repete a playlist/álbum "
                        "inteiro, 'off' desliga o repeat."
                    ),
                },
            },
            "required": ["modo"],
        },
    },
}

SPOTIFY_ADICIONAR_FILA_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_adicionar_fila",
        "description": (
            "Busca uma música pelo nome no Spotify e coloca na FILA — toca depois da faixa atual, sem "
            "interromper o que já está tocando agora. Diferente de spotify_tocar_musica, que troca a faixa na hora."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "nome_musica": {"type": "string", "description": "Nome da música (e artista, se souber) a buscar no Spotify."},
            },
            "required": ["nome_musica"],
        },
    },
}

SPOTIFY_LISTAR_PLAYLISTS_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_listar_playlists",
        "description": "Lista os NOMES de todas as playlists do usuário no Spotify. Não recebe argumento nenhum.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

SPOTIFY_HISTORICO_RECENTE_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_historico_recente",
        "description": "Lista as últimas músicas que o usuário ouviu no Spotify. Não recebe argumento nenhum.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}

SPOTIFY_MAIS_OUVIDAS_TOOL = {
    "type": "function",
    "function": {
        "name": "spotify_mais_ouvidas",
        "description": "Lista as músicas mais ouvidas do usuário no Spotify nas últimas semanas. Não recebe argumento nenhum.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


def spotify_adicionar_musica_playlist(nome_musica: str, nome_playlist: str) -> str:
    return adicionar_musica_playlist(nome_musica, nome_playlist)


def spotify_remover_musica_playlist(nome_musica: str, nome_playlist: str) -> str:
    return remover_musica_playlist(nome_musica, nome_playlist)


def spotify_musica_atual() -> str:
    return musica_atual_texto()


def spotify_adicionar_atual_playlist(nome_playlist: str) -> str:
    return adicionar_atual_playlist(nome_playlist)


def spotify_listar_dispositivos() -> str:
    return dispositivos_texto()


def spotify_proxima_faixa() -> str:
    return proxima_faixa()


def spotify_faixa_anterior() -> str:
    return faixa_anterior()


def spotify_tocar_musica_dispositivo(nome_musica: str, nome_dispositivo: str) -> str:
    return tocar_musica_dispositivo(nome_musica, nome_dispositivo)


def spotify_tocar_musica(nome_musica: str) -> str:
    return tocar_musica(nome_musica)


def spotify_tocar_playlist(nome_playlist: str, aleatorio: bool = False, musica_inicial: str | None = None) -> str:
    return tocar_playlist(nome_playlist, aleatorio=aleatorio, musica_inicial=musica_inicial)


def spotify_pausar() -> str:
    return pausar()


def spotify_retomar() -> str:
    return retomar()


def spotify_repetir(modo: str) -> str:
    return repetir(modo)


def spotify_adicionar_fila(nome_musica: str) -> str:
    return adicionar_fila(nome_musica)


def spotify_listar_playlists() -> str:
    return listar_playlists_texto()


def spotify_historico_recente() -> str:
    return historico_recente_texto()


def spotify_mais_ouvidas() -> str:
    return mais_ouvidas_texto()
