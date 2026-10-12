"""'Próxima ação' sugerida pela IA na tela da tarefa (fase 4 do
gerenciador, tarefas_store.py).

Regras combinadas com o Pedro (2026-10-11):
  - usa a IA que o Sofos já tem: Groq (modelo menor, pra não dividir o
    limite por minuto do chat) e, se ele falhar, o Ollama local; se os dois
    falharem, simplesmente não aparece sugestão nenhuma;
  - não inventa: o modelo só vê o que está na tarefa e pode responder "sem
    sugestão"; além disso, sugestão com número (telefone, data, valor) que
    não está na tarefa é descartada aqui (_inventou_numero);
  - o Pedro aceita (vira subtarefa, podendo editar o texto antes) ou ignora;
  - atualiza quando surge informação nova: a sugestão fica guardada com uma
    assinatura do contexto da tarefa e só é pedida de novo quando esse
    contexto muda (abrir a tarefa de novo sem mudança nenhuma não gasta
    chamada). Ignorada continua escondida até a tarefa mudar.
"""

from __future__ import annotations

import hashlib
import json
import os
import re

import requests

import tarefas_store
from config import GROQ_API_KEY, OLLAMA_HOST, OLLAMA_MODEL
from db import _now, get_connection

# Modelo menor de propósito: o plano grátis da Groq limita tokens POR
# MODELO por minuto, e o chat livre já usa o 120b (ver pesquisa_web.py).
MODELO_GROQ = os.getenv("GROQ_MODELO_TAREFAS", "openai/gpt-oss-20b")
_URL_GROQ = "https://api.groq.com/openai/v1/chat/completions"
_MAX_SUGESTAO = 140
_MAX_COMENTARIOS = 8

_SCHEMA = {
    "type": "object",
    "properties": {
        "sugestao": {"type": ["string", "null"]},
        "motivo": {"type": ["string", "null"]},
    },
    "required": ["sugestao", "motivo"],
    "additionalProperties": False,
}

_INSTRUCOES = (
    "Você ajuda o Pedro a destravar tarefas pessoais. Recebe os dados de UMA tarefa e responde só "
    "o JSON pedido.\n"
    "- sugestao: a próxima ação concreta e pequena que ele pode fazer agora pra avançar a tarefa, "
    "começando com um verbo no infinitivo, em português, no máximo 12 palavras.\n"
    "- motivo: uma frase curta dizendo em que dado da tarefa a sugestão se baseia.\n"
    "Regras:\n"
    "- Use SÓ o que está nos dados. Nunca invente nome, telefone, endereço, data, horário, valor ou "
    "fato que não esteja lá.\n"
    "- Não repita uma subtarefa que já existe (pendente ou feita), nem só reescreva o título: a "
    "sugestão tem que ser um passo menor e mais concreto que a tarefa inteira.\n"
    "- Se a tarefa depende de outra ainda não concluída, a próxima ação pode ser sobre a outra.\n"
    "- Se os dados não deixam claro qual é o próximo passo, responda sugestao null e motivo null. "
    "É melhor não sugerir do que chutar."
)


def init_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tarefa_sugestoes (
            tarefa_id INTEGER PRIMARY KEY,
            assinatura TEXT NOT NULL,
            sugestao TEXT,
            motivo TEXT,
            estado TEXT NOT NULL DEFAULT 'pendente',
            criado_em TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


# ── Contexto ────────────────────────────────────────────────────────────
def contexto_da_tarefa(tarefa: dict) -> dict:
    """Só o que ajuda a decidir o próximo passo — sem ids nem horários de
    criação, que mudariam a assinatura à toa."""
    comentarios = [i["texto"] for i in tarefa["timeline"] if i["tipo"] == "comentario"][-_MAX_COMENTARIOS:]
    return {
        "titulo": tarefa["titulo"],
        "descricao": tarefa["descricao"] or None,
        "status": tarefas_store.STATUS[tarefa["status"]],
        "prioridade": tarefas_store.PRIORIDADES[tarefa["prioridade"]],
        "categoria": tarefa["categoria"],
        "prazo": tarefas_store.formatar_prazo(tarefa["prazo"]) if tarefa["prazo"] else None,
        "atrasada": tarefa["atrasada"],
        "subtarefas": [{"texto": s["texto"], "feita": bool(s["concluida"])} for s in tarefa["subtarefas"]],
        "depende_de": [
            {"titulo": d["titulo"], "status": tarefas_store.STATUS[d["status"]]} for d in tarefa["dependencias"]
        ],
        "anexos": [a["nome"] for a in tarefa["anexos"]],
        "atualizacoes": comentarios,
    }


def _assinatura(contexto: dict) -> str:
    return hashlib.sha256(json.dumps(contexto, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


# ── Chamada ao modelo ───────────────────────────────────────────────────
def _mensagens(contexto: dict) -> list[dict]:
    return [
        {"role": "system", "content": _INSTRUCOES},
        {"role": "user", "content": json.dumps(contexto, ensure_ascii=False, indent=1)},
    ]


def _perguntar_groq(contexto: dict) -> dict:
    if not GROQ_API_KEY:
        raise RuntimeError("sem GROQ_API_KEY")
    resp = requests.post(
        _URL_GROQ,
        headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
        json={
            "model": MODELO_GROQ,
            "temperature": 0.2,
            "messages": _mensagens(contexto),
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "proxima_acao", "strict": True, "schema": _SCHEMA},
            },
        },
        timeout=20,
    )
    resp.raise_for_status()
    return json.loads(resp.json()["choices"][0]["message"]["content"])


def _perguntar_ollama(contexto: dict) -> dict:
    import ollama

    cliente = ollama.Client(host=OLLAMA_HOST, timeout=60)
    resposta = cliente.chat(model=OLLAMA_MODEL, messages=_mensagens(contexto), format=_SCHEMA, options={"temperature": 0.2})
    return json.loads(resposta["message"]["content"])


def _perguntar(contexto: dict) -> dict | None:
    for nome, funcao in (("groq", _perguntar_groq), ("ollama", _perguntar_ollama)):
        try:
            return funcao(contexto)
        except Exception as exc:
            print(f"[tarefas_ia] {nome} não respondeu: {exc}")
    return None


# ── Validação (o "não inventa" que não depende do modelo obedecer) ───────
def _sem_acento(texto: str) -> str:
    import unicodedata

    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii").lower()


def _comparavel(texto: str) -> str:
    """Sem acento, minúsculo, só letras/números, sem artigos — "Comprar
    guarda-chuva" e "comprar um guarda chuva" ficam iguais."""
    palavras = re.findall(r"[a-z0-9]+", _sem_acento(texto))
    return " ".join(p for p in palavras if p not in {"a", "o", "um", "uma", "de", "do", "da", "pra", "para"})


def _inventou_numero(sugestao: str, contexto: dict) -> bool:
    """Telefone, data, horário, valor: todo número da sugestão precisa
    estar em algum lugar da tarefa."""
    texto_da_tarefa = json.dumps(contexto, ensure_ascii=False)
    return any(n not in texto_da_tarefa for n in re.findall(r"\d+", sugestao))


def validar(resposta: dict | None, contexto: dict) -> tuple[str | None, str | None]:
    if not isinstance(resposta, dict):
        return None, None
    sugestao = resposta.get("sugestao")
    if not isinstance(sugestao, str):
        return None, None
    sugestao = " ".join(sugestao.split()).strip(" .")
    if not sugestao or len(sugestao) > _MAX_SUGESTAO:
        return None, None
    if _inventou_numero(sugestao, contexto):
        return None, None
    # Repetir subtarefa ou o próprio título não ajuda em nada ("Comprar
    # guarda-chuva" pra tarefa "Quero que a de comprar um guarda chuva",
    # visto ao vivo).
    ja_existe = {_comparavel(s["texto"]) for s in contexto["subtarefas"]}
    so_o_titulo = f" {_comparavel(sugestao)} " in f" {_comparavel(contexto['titulo'])} "
    if _comparavel(sugestao) in ja_existe or so_o_titulo:
        return None, None
    sugestao = sugestao[0].upper() + sugestao[1:]
    motivo = resposta.get("motivo")
    motivo = " ".join(motivo.split()) if isinstance(motivo, str) and motivo.strip() else None
    return sugestao, motivo


# ── API pra rota ────────────────────────────────────────────────────────
def _guardada(tarefa_id: int) -> dict | None:
    conn = get_connection()
    row = conn.execute("SELECT * FROM tarefa_sugestoes WHERE tarefa_id = ?", (tarefa_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def _guardar(tarefa_id: int, assinatura: str, sugestao: str | None, motivo: str | None) -> None:
    conn = get_connection()
    conn.execute(
        "INSERT OR REPLACE INTO tarefa_sugestoes (tarefa_id, assinatura, sugestao, motivo, estado, criado_em) "
        "VALUES (?, ?, ?, ?, 'pendente', ?)",
        (tarefa_id, assinatura, sugestao, motivo, _now()),
    )
    conn.commit()
    conn.close()


def proxima_acao(tarefa_id: int) -> dict | None:
    """{"sugestao", "motivo"} pra mostrar, ou None (nada a mostrar: tarefa
    concluída, sem sugestão, ignorada, ou IA fora do ar)."""
    init_db()
    tarefa = tarefas_store.detalhe_tarefa(tarefa_id)
    if tarefa is None:
        raise LookupError(f"Tarefa #{tarefa_id} não existe.")
    if tarefa["status"] == "concluida":
        return None
    if any(not s["concluida"] for s in tarefa["subtarefas"]):
        # Subtarefa pendente já É a próxima ação. Visto ao vivo: logo depois
        # de aceitar "Marcar clínico geral na quinta", a IA sugeriu "Marcar
        # consulta com clínico geral na terça" — o mesmo passo de novo.
        return None
    contexto = contexto_da_tarefa(tarefa)
    assinatura = _assinatura(contexto)

    guardada = _guardada(tarefa_id)
    if guardada is None or guardada["assinatura"] != assinatura:
        resposta = _perguntar(contexto)
        if resposta is None:
            return None  # IA fora: não guarda nada, tenta de novo na próxima vez
        sugestao, motivo = validar(resposta, contexto)
        _guardar(tarefa_id, assinatura, sugestao, motivo)
        guardada = _guardada(tarefa_id)

    if guardada["estado"] != "pendente" or not guardada["sugestao"]:
        return None
    return {"sugestao": guardada["sugestao"], "motivo": guardada["motivo"]}


def aceitar(tarefa_id: int, texto: str | None = None) -> int:
    """Vira subtarefa (com o texto editado pelo Pedro, se ele mudou).
    Devolve o id da subtarefa."""
    init_db()
    guardada = _guardada(tarefa_id)
    texto = (texto or "").strip() or (guardada or {}).get("sugestao")
    if not texto:
        raise ValueError("Não há sugestão pra aceitar.")
    subtarefa_id = tarefas_store.adicionar_subtarefa(tarefa_id, texto)
    _marcar(tarefa_id, "aceita")
    return subtarefa_id


def ignorar(tarefa_id: int) -> None:
    init_db()
    if _guardada(tarefa_id) is None:
        raise LookupError("Não há sugestão pra essa tarefa.")
    _marcar(tarefa_id, "ignorada")


def _marcar(tarefa_id: int, estado: str) -> None:
    conn = get_connection()
    conn.execute("UPDATE tarefa_sugestoes SET estado = ? WHERE tarefa_id = ?", (estado, tarefa_id))
    conn.commit()
    conn.close()
