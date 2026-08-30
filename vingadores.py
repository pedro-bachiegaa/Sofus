"""Integração com o Doomsday (app pessoal de acompanhamento de maratona
MCU, repo github.com/pedro-bachiegaa/Vingadores, clonado em
../vingadores/) — Sofos lê/grava no mesmo Firestore que o app sincroniza
(mcu_users/{uid}), igual o financas.py faz com o Nexo.

A lista de filmes/séries/curtas em si NÃO fica em Firestore (só os ids
assistidos ficam) — mora hardcoded no index.html do próprio repo. Em vez
de duplicar essa lista aqui (e ela desatualizar sozinha toda vez que o
Pedro adicionar algo lá), scripts/extrair_mcu.js lê o index.html clonado e
devolve a lista em JSON — chamado via subprocess sempre que precisa,
depois de um `git pull` no clone local pra pegar edições recentes.

Ordem usada pra "próximo a assistir"/"último assistido" é a ORDEM
CRONOLÓGICA in-universe (campo `chr`), não a ordem de lançamento — é a
proposta central do app (guia de maratona na ordem dos eventos, não na
ordem que os filmes saíram no cinema). Itens com chr=0 (curtas bônus sem
lugar fixo na linha do tempo) ficam de fora dessa ordenação.
"""

import json
import re
import subprocess
from pathlib import Path

import firebase_admin
from firebase_admin import credentials, auth, firestore

from config import BASE_DIR, NEXO_GOOGLE_EMAIL

_REPO_DIR = BASE_DIR.parent / "vingadores"
_INDEX_HTML = _REPO_DIR / "index.html"
_EXTRATOR = BASE_DIR / "scripts" / "extrair_mcu.js"
_CRED_PATH = BASE_DIR / "secrets" / "vingadores-firebase-adminsdk.json"

_APP_NAME = "vingadores"
_app = None
_uid_cache = None


def vingadores_configurado() -> bool:
    return _CRED_PATH.exists() and bool(NEXO_GOOGLE_EMAIL) and _INDEX_HTML.exists()


def _garantir_app():
    global _app
    if _app is None:
        try:
            _app = firebase_admin.get_app(_APP_NAME)
        except ValueError:
            cred = credentials.Certificate(str(_CRED_PATH))
            _app = firebase_admin.initialize_app(cred, name=_APP_NAME)
    return _app


def _uid() -> str:
    global _uid_cache
    if _uid_cache is None:
        _garantir_app()
        _uid_cache = auth.get_user_by_email(NEXO_GOOGLE_EMAIL, app=_app).uid
    return _uid_cache


def _doc_ref():
    _garantir_app()
    db = firestore.client(app=_app)
    return db.document(f"mcu_users/{_uid()}")


def _atualizar_repo() -> None:
    try:
        subprocess.run(
            ["git", "pull", "--ff-only"],
            cwd=str(_REPO_DIR),
            capture_output=True,
            timeout=15,
        )
    except Exception:
        pass  # sem internet ou repo indisponível — segue com a cópia local que já tem


def carregar_mcu() -> list[dict]:
    _atualizar_repo()
    resultado = subprocess.run(
        ["node", str(_EXTRATOR), str(_INDEX_HTML)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
    )
    if resultado.returncode != 0:
        raise RuntimeError(f"não consegui extrair a lista MCU: {resultado.stderr.strip()}")
    return json.loads(resultado.stdout)


def _carregar_estado():
    snap = _doc_ref().get()
    if not snap.exists:
        return set(), {}, set()
    dados = snap.to_dict()
    return set(dados.get("watched") or []), dados.get("watchedEps") or {}, set(dados.get("irrelevant") or [])


def _salvar_watched(watched: set) -> None:
    _doc_ref().set({"watched": list(watched)}, merge=True)


def _normalizar(s: str) -> str:
    s = s.lower()
    troca = str.maketrans("áàâãéêíóôõúüç", "aaaaeeiooouuc")
    s = s.translate(troca)
    # transcrição de voz (ver /api/transcrever) insere vírgula/ponto que o
    # texto digitado não tem — "Demolidor, temporada 1" não batia com o
    # título real "Demolidor — Temporada 1" por causa só da vírgula.
    s = re.sub(r"[,.;:!?]", " ", s)
    return re.sub(r"\s{2,}", " ", s).strip()


_STOPWORDS_BUSCA = {"de", "da", "do", "das", "dos", "a", "o", "as", "os", "em", "no", "na", "com", "para", "pra"}


def _buscar_item(mcu: list[dict], busca: str) -> dict | None:
    alvo = _normalizar(busca)
    # match exato de substring primeiro; senão, todas as palavras da busca
    # precisam aparecer no título (mais tolerante a "de volta ao lar" vs
    # "homem-aranha de volta ao lar" na ordem errada de palavras) — tira
    # conectores soltos ("da temporada 2 DE jessica jones") que sobram da
    # extração de fala e nunca aparecem literalmente no título.
    candidatos = [it for it in mcu if alvo in _normalizar(it["title"])]
    if candidatos:
        return min(candidatos, key=lambda it: len(it["title"]))
    palavras = [p for p in alvo.split() if p not in _STOPWORDS_BUSCA]
    if not palavras:
        return None
    candidatos = [it for it in mcu if all(p in _normalizar(it["title"]) for p in palavras)]
    if candidatos:
        return min(candidatos, key=lambda it: len(it["title"]))
    return None


def _nome_tipo(tipo: str) -> str:
    return {"movie": "filme", "series": "série", "short": "curta", "special": "especial", "animated": "animação"}.get(tipo, tipo)


# ── Consultas ─────────────────────────────────────────────────────────────

def ultimo_assistido() -> str:
    if not vingadores_configurado():
        return "A integração com o Doomsday ainda não está configurada."
    watched, _, _ = _carregar_estado()
    if not watched:
        return "Você ainda não marcou nada como assistido."
    mcu = carregar_mcu()
    assistidos = [it for it in mcu if it["id"] in watched and it.get("chr", 0) > 0]
    if not assistidos:
        return "Você ainda não marcou nada como assistido."
    ultimo = max(assistidos, key=lambda it: it["chr"])
    return f"O último que você assistiu foi {_nome_tipo(ultimo['type'])} {ultimo['title']}."


def proximo_a_assistir() -> str:
    if not vingadores_configurado():
        return "A integração com o Doomsday ainda não está configurada."
    watched, _, irrelevant = _carregar_estado()
    mcu = carregar_mcu()
    pendentes = [
        it for it in mcu
        if it["id"] not in watched and it["id"] not in irrelevant and it.get("chr", 0) > 0
    ]
    if not pendentes:
        return "Você já assistiu tudo da lista! Só esperar sair coisa nova."
    proximo = min(pendentes, key=lambda it: it["chr"])
    return f"O próximo é {_nome_tipo(proximo['type'])} {proximo['title']}."


def quantos_faltam() -> str:
    if not vingadores_configurado():
        return "A integração com o Doomsday ainda não está configurada."
    watched, _, irrelevant = _carregar_estado()
    mcu = carregar_mcu()
    total = len(mcu)
    faltam = [it for it in mcu if it["id"] not in watched and it["id"] not in irrelevant]
    if not faltam:
        return f"Faltam 0 — você já assistiu tudo da lista ({total} no total)."
    return f"Faltam {len(faltam)} de {total} no total."


def marcar_assistido(busca: str) -> str:
    if not vingadores_configurado():
        return "A integração com o Doomsday ainda não está configurada."
    mcu = carregar_mcu()
    item = _buscar_item(mcu, busca)
    if item is None:
        return f"Não encontrei nada na lista parecido com '{busca}'."
    watched, _, _ = _carregar_estado()
    if item["id"] in watched:
        return f"{item['title']} já estava marcado como assistido."
    watched.add(item["id"])
    _salvar_watched(watched)
    return f"Marquei {_nome_tipo(item['type'])} {item['title']} como assistido."


def marcar_episodio_assistido(busca: str, numero_ep: int) -> str:
    """"Marca o episódio 3 de demolidor temporada 1" — grava em watchedEps
    (granular, por episódio), separado do marcar_assistido acima (que
    marca o item inteiro). Se depois de marcar esse episódio TODOS os da
    temporada ficarem marcados, a temporada inteira também entra em
    `watched` — combina os dois sinais que o próprio Doomsday guarda
    separados, pra "último assistido"/"próximo" (que só olham `watched`)
    continuarem fazendo sentido pra quem assiste episódio por episódio."""
    if not vingadores_configurado():
        return "A integração com o Doomsday ainda não está configurada."

    mcu = carregar_mcu()
    item = _buscar_item(mcu, busca)
    if item is None:
        return f"Não encontrei nenhuma série parecida com '{busca}'."
    episodios = item.get("episodes") or []
    # não trava em type=='series' — minisséries animadas (ex: Olhos de
    # Wakanda) vêm com type:'animated' mas têm episódios do mesmo jeito; o
    # que importa é ter a lista de episódios, não o rótulo do tipo.
    if not episodios:
        return f"{item['title']} não tem episódios pra marcar individualmente."
    if not any(e["n"] == numero_ep for e in episodios):
        return f"{item['title']} só tem {len(episodios)} episódios — não achei o episódio {numero_ep}."

    watched, watched_eps, _ = _carregar_estado()
    chave = f"{item['id']}_{numero_ep}"
    if watched_eps.get(chave):
        return f"O episódio {numero_ep} de {item['title']} já estava marcado."

    watched_eps[chave] = True
    todos_marcados = all(watched_eps.get(f"{item['id']}_{e['n']}") for e in episodios)
    if todos_marcados:
        watched.add(item["id"])

    _doc_ref().set({"watchedEps": watched_eps, "watched": list(watched)}, merge=True)

    if todos_marcados:
        return f"Marquei o episódio {numero_ep} — e com isso {item['title']} ficou completa!"
    return f"Marquei o episódio {numero_ep} de {item['title']} como assistido."


# ── Detecção de intenção (voz/chat) ─────────────────────────────────────

_PALAVRA_ASSISTIR = re.compile(r"\bassist[iíeo]\w*\b", re.IGNORECASE)
_PALAVRA_ULTIMO = re.compile(r"\b[uú]ltim[oa]\b", re.IGNORECASE)
_PALAVRA_PROXIMO = re.compile(r"\bpr[oó]xim[oa]\b|\bo que (eu )?(devo|posso) assistir\b|\bque(m|)\s+vem\s+depois\b", re.IGNORECASE)
_PALAVRA_QUANTOS_FALTAM = re.compile(r"\bquant[oa]s?\s+(filmes?|s[eé]ries?|)\s*(eu\s+)?falt(a|am)\b", re.IGNORECASE)
_PALAVRA_MARCAR = re.compile(r"\b(marca|marcar|acabei de assistir|terminei de assistir)\b", re.IGNORECASE)
_PALAVRA_MCU = re.compile(r"\bmcu\b|\bmarvel\b|\bvingador|\bdoomsday\b", re.IGNORECASE)


def eh_pedido_de_ultimo_assistido(texto: str) -> bool:
    return bool(_PALAVRA_ASSISTIR.search(texto)) and bool(_PALAVRA_ULTIMO.search(texto))


def eh_pedido_de_proximo_assistir(texto: str) -> bool:
    if bool(_PALAVRA_PROXIMO.search(texto)):
        return bool(_PALAVRA_ASSISTIR.search(texto)) or bool(_PALAVRA_MCU.search(texto))
    return False


def eh_pedido_de_quantos_faltam(texto: str) -> bool:
    return bool(_PALAVRA_QUANTOS_FALTAM.search(texto))


def eh_pedido_de_marcar_assistido(texto: str) -> bool:
    # "marca o episódio 5 da temporada 2 de jessica jones" não tem
    # nenhuma forma de "assistir" — mencionar episódio + o verbo marcar já
    # é inequívoco sozinho, não precisa do "como assistido" no final.
    if bool(_PALAVRA_MARCAR.search(texto)) and bool(_EPISODIO.search(texto)):
        return True
    return bool(_PALAVRA_MARCAR.search(texto)) and bool(_PALAVRA_ASSISTIR.search(texto))


_LIMPAR_MARCAR = re.compile(
    r"\b(marca|marcar|acabei de assistir|terminei de assistir|assisti|como assistido)\b", re.IGNORECASE
)
_EPISODIO = re.compile(r"\bepis[oó]dio\s+(\d+)\b", re.IGNORECASE)


def extrair_numero_episodio(texto: str) -> int | None:
    m = _EPISODIO.search(texto)
    return int(m.group(1)) if m else None


def extrair_titulo_para_marcar(texto: str) -> str:
    resto = _LIMPAR_MARCAR.sub("", texto)
    resto = _EPISODIO.sub("", resto)  # "episódio 3 de demolidor" -> sobra só "de demolidor"
    resto = re.sub(r"^\s*(?:(?:o|a|os|as|de|do|da)\s+)+", "", resto.strip(), flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", resto).strip(" .,")
