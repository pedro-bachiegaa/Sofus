"""Gerenciador de tarefas pelo chat (fase 5): "coloca essa tarefa como
prioridade alta", "adiciona uma atualização na tarefa do otorrino
dizendo...", "o que falta na tarefa do otorrino?", "quais tarefas estão
atrasadas?", "marca a subtarefa X como concluída", "resume o andamento da
tarefa Y".

Como funciona:
  - eh_pedido_de_gerenciar_tarefa (regex) reconhece que o pedido é sobre
    tarefa — checado ANTES da lista antiga (tarefas_pessoais.py), que
    pegaria "coloca essa tarefa como prioridade alta" como "adicionar".
  - resolver_pedido manda pro Groq SÓ as ferramentas de tarefa, com
    tool_choice obrigatório: o modelo escolhe a ferramenta e os
    argumentos; quem executa e responde é o código daqui (a resposta é o
    retorno da ferramenta, nunca o modelo narrando). Sem Groq, resposta
    honesta de "não consegui" — nunca o Ollama inventando "feito!".
  - As mesmas ferramentas ficam no tools_registry, então o chat livre
    também consegue usá-las quando a frase não bate na regex.
  - "essa tarefa"/"ela" = a última tarefa mexida (context_manager, slot
    "task"); nome parcial ("do otorrino") é procurado nos títulos, e
    ambiguidade vira pergunta, nunca chute.
  - Excluir passa pelo Permission Manager (tarefas.excluir = CONFIRMAR).
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta

import context_manager
import tarefas_store
import tasks
from lembretes import _DAQUI_A, _HORA_EXIGE_MARCADOR, _PERIODO_DIA, interpretar_pedido, resolver_referencia_de_dia

# ── Reconhecer o pedido ─────────────────────────────────────────────────
_PALAVRA_TAREFA = re.compile(r"\b(sub)?tarefas?\b", re.IGNORECASE)
_ASSUNTO_GERENCIAR = re.compile(
    r"\b(subtarefas?|atualiza\w*|coment\w*|anota\w*\s+na\s+tarefa|prioridade|urgente|prazo|venc\w*|"
    r"status|andamento|bloquead\w*|progresso|resum\w*|atrasad\w*|categoria|descri\w*|"
    r"cri[ae]\w*|exclu\w*|apag\w*|delet\w*|conclu\w*|termin\w*|reabr\w*|lembr\w*|"
    r"hoje|amanh[ãa]|semana|depend\w*)\b"
    r"|\bo\s+que\s+falta\s+(?:n|d)[ao]s?\s+tarefa"
    r"|\b(?:ess|est|ness|dess|dest|naquel|daquel|aquel)[ae]\s+tarefa"
    r"|\btarefa\s+(?:d[oa]s?|#?\d+)\b"
    r"|\bcomo\s+(?:est[aá]|anda|vai)\b",
    re.IGNORECASE,
)


def eh_pedido_de_gerenciar_tarefa(texto: str) -> bool:
    if not (_PALAVRA_TAREFA.search(texto) and _ASSUNTO_GERENCIAR.search(texto)):
        return False
    # O que o tasks.py já resolve sozinho, sem IA, continua lá: criar com
    # data/hora, por evento, cancelar por número, listar agendadas.
    return not (
        tasks.eh_pedido_de_criar_task(texto)
        or tasks.eh_pedido_de_criar_task_evento(texto)
        or tasks.eh_pedido_de_cancelar_task(texto)
        or tasks.eh_pedido_de_listar_tasks(texto)
    )


# ── Achar a tarefa citada ───────────────────────────────────────────────
_REF_CONTEXTO = re.compile(
    r"^\s*(?:(?:ess|est|aquel)[ae]s?|el[ae]|dess[ae]|nessa|dela|nela|a\s+tarefa|tarefa|"
    r"(?:a\s+)?(?:ess|est|aquel)[ae]\s+tarefa|(?:a\s+)?(?:[uú]ltima|mesma)(?:\s+tarefa)?)?\s*$",
    re.IGNORECASE,
)
_PALAVRAS_VAZIAS = {
    "a", "o", "as", "os", "um", "uma", "de", "do", "da", "dos", "das", "no", "na", "nos", "nas", "pra", "para",
    "com", "e", "tarefa", "tarefas", "subtarefa", "minha", "meu", "que", "sobre", "em",
}


def _normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode("ascii").lower()
    return " ".join(re.findall(r"[a-z0-9]+", texto))


def _palavras(texto: str) -> list[str]:
    return [p for p in _normalizar(texto).split() if p not in _PALAVRAS_VAZIAS]


def _melhores(candidatos: list[dict], ref: str, campo: str) -> tuple[list[dict], list[dict]]:
    """(completos, parciais): completos têm TODAS as palavras da
    referência — só eles podem ser escolhidos, porque a escolha vira ação.
    Parciais (os com mais palavras em comum) só viram sugestão: visto no
    teste, "ligar pra clínica" já feita concluía "Ligar para o
    consultório" de outra tarefa só por causa do "ligar"."""
    palavras = _palavras(ref)
    if not palavras:
        return [], []
    alvo = {c["id"]: set(_normalizar(c[campo]).split()) for c in candidatos}

    def bate(p: str, palavras_alvo: set[str]) -> bool:
        # prefixo cobre plural/variação: "otorrino" ~ "otorrinolaringologista"
        return any(w.startswith(p) or p.startswith(w) for w in palavras_alvo if len(w) >= 3) or p in palavras_alvo

    pontos = {c["id"]: sum(bate(p, alvo[c["id"]]) for p in palavras) for c in candidatos}
    completos = [c for c in candidatos if pontos[c["id"]] == len(palavras)]
    maximo = max(pontos.values(), default=0)
    parciais = [] if completos else [c for c in candidatos if maximo and pontos[c["id"]] == maximo]
    return completos, parciais


def _lista_curta(tarefas: list[dict]) -> str:
    return "; ".join(f"#{t['id']} {t['titulo']}" for t in tarefas[:6])


def achar_tarefa(ref: str | None) -> tuple[dict | None, str | None]:
    """(tarefa, None) ou (None, frase explicando — pergunta se ambíguo)."""
    ref = (ref or "").strip()
    if _REF_CONTEXTO.match(ref):
        item = context_manager.get_context("task")
        if item is not None and item.resource_type == "tarefa":
            tarefa = tarefas_store.obter_tarefa(int(item.resource_id))
            if tarefa is not None:
                return tarefa, None
        return None, "Não sei de qual tarefa você está falando — me diz o nome ou o número dela."

    m = re.fullmatch(r"(?:a\s+)?(?:tarefa\s+)?(?:n[uú]mero\s+)?#?(\d+)", ref, re.IGNORECASE)
    if m:
        tarefa = tarefas_store.obter_tarefa(int(m.group(1)))
        return (tarefa, None) if tarefa else (None, f"Não achei a tarefa #{m.group(1)}.")

    pendentes = tarefas_store.listar_tarefas()
    achadas, parecidas = _melhores(pendentes, ref, "titulo")
    if not achadas:  # talvez já concluída
        concluidas = [t for t in tarefas_store.listar_tarefas(incluir_concluidas=True) if t["status"] == "concluida"]
        achadas, _ = _melhores(concluidas, ref, "titulo")
    if len(achadas) > 1:
        # "otorrino" com #7 "Otorrino" e #11 "Marcar consulta no otorrino":
        # o título que é exatamente o que ele falou ganha.
        exatas = [t for t in achadas if _palavras(t["titulo"]) == _palavras(ref)]
        if len(exatas) == 1:
            achadas = exatas
    if len(achadas) == 1:
        return tarefas_store.obter_tarefa(achadas[0]["id"]), None
    if len(achadas) > 1:
        return None, f"Achei mais de uma tarefa com \"{ref}\" — qual delas? {_lista_curta(achadas)}."
    if parecidas:
        return None, f"Não achei uma tarefa \"{ref}\". Você quis dizer: {_lista_curta(parecidas)}?"
    return None, f"Não achei nenhuma tarefa parecida com \"{ref}\"."


def _lembrar_contexto(tarefa: dict) -> None:
    context_manager.update_from_result("task", "tarefa", str(tarefa["id"]), {"id": tarefa["id"], "title": tarefa["titulo"]})


# ── Valores falados → valores do banco ──────────────────────────────────
_PRIORIDADES = {"alta": "alta", "urgente": "alta", "media": "media", "média": "media", "normal": "media", "baixa": "baixa"}
_STATUS = {
    "a_fazer": "a_fazer", "a fazer": "a_fazer", "pendente": "a_fazer", "aberta": "a_fazer",
    "em_andamento": "em_andamento", "em andamento": "em_andamento", "fazendo": "em_andamento",
    "bloqueada": "bloqueada", "travada": "bloqueada", "parada": "bloqueada",
    "concluida": "concluida", "concluída": "concluida", "feita": "concluida", "pronta": "concluida",
}
_SEM_PRAZO = re.compile(r"^\s*(sem\s+prazo|nenhum|remover|tirar|tira|apagar|sem)\s*$", re.IGNORECASE)


_ONTEM = re.compile(r"\bontem\b", re.IGNORECASE)
_DATA_EXPLICITA = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b")
_DATA_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


def prazo_do_texto(texto: str, agora: datetime | None = None) -> str | None:
    """"sexta" → "AAAA-MM-DD" (só data, vence no fim do dia); "amanhã
    14h" → com hora. Diferente de lembrete, prazo pode estar no passado
    ("ontem", "10/10") — é assim que se registra uma tarefa já atrasada.
    ValueError com frase pro Pedro se não entender."""
    agora = agora or datetime.now()
    texto = (texto or "").strip()
    if _SEM_PRAZO.match(texto):
        return None
    if tasks._extrair_recorrencia(texto)[0] is not None:
        raise ValueError("Prazo é uma data só — pra algo que repete, peça um lembrete.")

    dia, resto = None, texto
    for padrao, montar in (
        (_DATA_ISO, lambda m: datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()),
        (_DATA_EXPLICITA, lambda m: datetime(
            (int(m.group(3)) + (2000 if int(m.group(3)) < 100 else 0)) if m.group(3) else agora.year,
            int(m.group(2)), int(m.group(1)),
        ).date()),
        (_ONTEM, lambda m: (agora - timedelta(days=1)).date()),
    ):
        m = padrao.search(resto)
        if m:
            try:
                dia = montar(m)
            except ValueError as e:
                raise ValueError("Essa data não existe.") from e
            resto = (resto[: m.start()] + " " + resto[m.end():]).strip()
            break
    if dia is None:
        ref = resolver_referencia_de_dia(resto, agora)
        if ref is not None:
            dia, resto = ref

    hora = tasks._hora_do_texto(resto, agora) if (_HORA_EXIGE_MARCADOR.search(resto) or _PERIODO_DIA.search(resto)) else None
    if dia is None and hora is None:
        # "daqui a 3 dias" e afins: o parser dos lembretes resolve
        lido = interpretar_pedido(f"{texto} aviso", agora)
        if lido is None:
            raise ValueError("Não entendi o prazo — tenta tipo 'sexta', 'amanhã 14h' ou '20/10'.")
        daqui = _DAQUI_A.search(texto)
        com_hora = daqui is not None and not daqui.group(2).lower().startswith("dia")  # "daqui a 2 horas"
        return lido[0].isoformat(timespec="minutes") if com_hora else lido[0].date().isoformat()
    if dia is None:  # só a hora: hoje
        dia = agora.date()
    if hora is None:
        return dia.isoformat()
    return datetime.combine(dia, datetime.min.time()).replace(hour=hora[0], minute=hora[1]).isoformat(timespec="minutes")


# ── Ferramentas ─────────────────────────────────────────────────────────
def _tool(nome: str, descricao: str, propriedades: dict, obrigatorios: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": nome,
            "description": descricao,
            "parameters": {"type": "object", "properties": propriedades, "required": obrigatorios},
        },
    }


_ARG_TAREFA = {
    "type": "string",
    "description": "Qual tarefa, do jeito que o Pedro falou: parte do nome ('otorrino'), o número só se ele "
    "disse um número ('7'), ou 'essa' quando ele diz essa/esta/ela.",
}

CRIAR_TAREFA_TOOL = _tool(
    "criar_tarefa",
    "Cria uma tarefa na lista do Pedro (aba Tarefas).",
    {
        "titulo": {"type": "string", "description": "Título curto, sem a data e sem 'cria uma tarefa'."},
        "descricao": {"type": "string", "description": "Detalhes, se ele deu."},
        "prioridade": {"type": "string", "enum": ["alta", "media", "baixa"]},
        "categoria": {"type": "string", "description": "Ex: Pessoal, Trabalho, Escola, Compras, Saúde."},
        "prazo": {"type": "string", "description": "Do jeito que ele falou: 'sexta', 'amanhã 14h', '20/10'."},
    },
    ["titulo"],
)
EDITAR_TAREFA_TOOL = _tool(
    "editar_tarefa",
    "Muda propriedades de uma tarefa existente: status (inclusive concluir ou reabrir), prioridade, prazo, "
    "categoria, título ou descrição. Só passe os campos que o Pedro pediu pra mudar.",
    {
        "tarefa": _ARG_TAREFA,
        "titulo": {"type": "string"},
        "descricao": {"type": "string"},
        "status": {"type": "string", "enum": ["a_fazer", "em_andamento", "bloqueada", "concluida"]},
        "prioridade": {"type": "string", "enum": ["alta", "media", "baixa"]},
        "categoria": {"type": "string"},
        "prazo": {"type": "string", "description": "'sexta', 'amanhã 14h', '20/10', ou 'sem prazo' pra tirar."},
    },
    ["tarefa"],
)
COMENTAR_TAREFA_TOOL = _tool(
    "comentar_tarefa",
    "Adiciona uma atualização (comentário) no histórico de uma tarefa.",
    {"tarefa": _ARG_TAREFA, "texto": {"type": "string", "description": "O conteúdo da atualização, sem 'dizendo que'."}},
    ["tarefa", "texto"],
)
CONSULTAR_TAREFA_TOOL = _tool(
    "consultar_tarefa",
    "Mostra a situação de UMA tarefa: o que falta (subtarefas pendentes), status, prazo, últimas "
    "atualizações. Use pra 'o que falta na tarefa X', 'resume o andamento de X', 'como está X'.",
    {"tarefa": _ARG_TAREFA},
    ["tarefa"],
)
LISTAR_TAREFAS_TOOL = _tool(
    "listar_tarefas",
    "Lista tarefas pendentes, com filtro opcional.",
    {
        "filtro": {"type": "string", "enum": ["todas", "atrasadas", "hoje", "semana", "alta", "bloqueadas", "concluidas"]},
        "categoria": {"type": "string"},
    },
    [],
)
ADICIONAR_SUBTAREFA_TOOL = _tool(
    "adicionar_subtarefa",
    "Adiciona uma subtarefa (passo) dentro de uma tarefa.",
    {"tarefa": _ARG_TAREFA, "texto": {"type": "string"}},
    ["tarefa", "texto"],
)
CONCLUIR_SUBTAREFA_TOOL = _tool(
    "concluir_subtarefa",
    "Marca uma subtarefa como concluída (ou reabre, com concluida=false).",
    {
        "subtarefa": {"type": "string", "description": "Parte do texto da subtarefa, do jeito que o Pedro falou."},
        "tarefa": {"type": "string", "description": "Opcional: a tarefa onde ela está."},
        "concluida": {"type": "boolean"},
    },
    ["subtarefa"],
)
LEMBRAR_TAREFA_TOOL = _tool(
    "lembrar_tarefa",
    "Cria um lembrete ligado a uma tarefa ('me lembra dessa tarefa amanhã às 9h').",
    {"tarefa": _ARG_TAREFA, "quando": {"type": "string", "description": "'amanhã 9h', 'toda segunda 8h', '20/10 14h'."}},
    ["tarefa", "quando"],
)
EXCLUIR_TAREFA_TOOL = _tool(
    "excluir_tarefa",
    "Exclui (tira da lista) uma tarefa. Só quando o Pedro pedir pra excluir/apagar — pra terminar use editar_tarefa.",
    {"tarefa": _ARG_TAREFA},
    ["tarefa"],
)


def criar_tarefa(titulo: str, descricao: str = "", prioridade: str = "media", categoria: str = "", prazo: str = "") -> str:
    titulo = titulo.strip()
    titulo = titulo[:1].upper() + titulo[1:]  # o modelo copia "comprar presente..." da frase falada
    try:
        prazo_iso = prazo_do_texto(prazo) if prazo else None
        tarefa_id = tarefas_store.criar_tarefa(
            titulo, descricao=descricao, prioridade=_PRIORIDADES.get(prioridade, "media"), categoria=categoria or None, prazo=prazo_iso
        )
    except ValueError as e:
        return str(e)
    tarefa = tarefas_store.obter_tarefa(tarefa_id)
    _lembrar_contexto(tarefa)
    extras = []
    if tarefa["prazo"]:
        extras.append(f"prazo {tarefas_store.formatar_prazo(tarefa['prazo'])}")
    if tarefa["prioridade"] != "media":
        extras.append(f"prioridade {tarefas_store.PRIORIDADES[tarefa['prioridade']].lower()}")
    if tarefa["categoria"]:
        extras.append(tarefa["categoria"])
    return f"Tarefa #{tarefa_id} criada: {tarefa['titulo']}" + (f" ({', '.join(extras)})." if extras else ".")


def editar_tarefa(tarefa: str, **campos) -> str:
    alvo, erro = achar_tarefa(tarefa)
    if erro:
        return erro
    mudancas = {}
    try:
        for chave in ("titulo", "descricao", "categoria"):
            if chave in campos:
                mudancas[chave] = campos[chave]
        if "prioridade" in campos:
            mudancas["prioridade"] = _PRIORIDADES.get(_normalizar(campos["prioridade"]), campos["prioridade"])
        if "status" in campos:
            falado = campos["status"].strip().lower()
            mudancas["status"] = _STATUS.get(falado) or _STATUS.get(falado.replace("_", " "), falado)
        if "prazo" in campos:
            mudancas["prazo"] = prazo_do_texto(campos["prazo"])
        if not mudancas:
            return "Não entendi o que mudar nessa tarefa."
        depois = tarefas_store.atualizar_tarefa(alvo["id"], **mudancas)
    except (ValueError, LookupError) as e:
        return str(e)
    _lembrar_contexto(depois)
    partes = []
    if "status" in mudancas:
        partes.append("concluída" if depois["status"] == "concluida" else f"status {tarefas_store.STATUS[depois['status']].lower()}")
    if "prioridade" in mudancas:
        partes.append(f"prioridade {tarefas_store.PRIORIDADES[depois['prioridade']].lower()}")
    if "prazo" in mudancas:
        partes.append(f"prazo {tarefas_store.formatar_prazo(depois['prazo'])}")
    if "categoria" in mudancas:
        partes.append(f"categoria {depois['categoria'] or 'removida'}")
    if "titulo" in mudancas:
        partes.append("título novo")
    if "descricao" in mudancas:
        partes.append("descrição atualizada")
    return f"Tarefa #{depois['id']} ({depois['titulo']}): {', '.join(partes)}."


def comentar_tarefa(tarefa: str, texto: str) -> str:
    alvo, erro = achar_tarefa(tarefa)
    if erro:
        return erro
    try:
        tarefas_store.adicionar_comentario(alvo["id"], texto)
    except ValueError as e:
        return str(e)
    _lembrar_contexto(alvo)
    return f"Atualização adicionada na tarefa #{alvo['id']} ({alvo['titulo']})."


def _quando_curto(iso: str) -> str:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().strftime("%d/%m")


def consultar_tarefa(tarefa: str) -> str:
    alvo, erro = achar_tarefa(tarefa)
    if erro:
        return erro
    t = tarefas_store.detalhe_tarefa(alvo["id"])
    _lembrar_contexto(t)
    frases = []
    situacao = f"#{t['id']} {t['titulo']}: {tarefas_store.STATUS[t['status']].lower()}"
    if t["prioridade"] != "media":
        situacao += f", prioridade {tarefas_store.PRIORIDADES[t['prioridade']].lower()}"
    if t["prazo"]:
        situacao += f", prazo {tarefas_store.formatar_prazo(t['prazo'])}" + (" (atrasada)" if t["atrasada"] else "")
    frases.append(situacao + ".")

    subs = t["subtarefas"]
    if subs:
        faltam = [s["texto"] for s in subs if not s["concluida"]]
        feitas = len(subs) - len(faltam)
        if faltam:
            frases.append(f"Subtarefas: {feitas} de {len(subs)} feitas. Falta: " + "; ".join(faltam) + ".")
        else:
            frases.append("A subtarefa está feita." if len(subs) == 1 else f"Todas as {len(subs)} subtarefas estão feitas.")
    elif t["status"] != "concluida":
        frases.append("Não tem subtarefas.")
    pendentes_dep = [d for d in t["dependencias"] if d["status"] != "concluida"]
    if pendentes_dep:
        frases.append("Esperando: " + "; ".join(f"#{d['id']} {d['titulo']}" for d in pendentes_dep) + ".")
    comentarios = [i for i in t["timeline"] if i["tipo"] == "comentario"][-2:]
    if comentarios:
        rotulo = "Última atualização" if len(comentarios) == 1 else "Últimas atualizações"
        frases.append(f"{rotulo}: " + " | ".join(f"{_quando_curto(c['criado_em'])}: {c['texto']}" for c in comentarios))
    if t["lembretes"]:
        frases.append("Lembrete: " + tasks.descrever_lembrete(t["lembretes"][0]) + ".")
    try:
        import tarefas_ia

        guardada = tarefas_ia._guardada(t["id"])  # só a já calculada — consultar não chama a IA
        if guardada and guardada["estado"] == "pendente" and guardada["sugestao"] and not any(
            not s["concluida"] for s in subs
        ):
            frases.append(f"Próxima ação sugerida: {guardada['sugestao']}.")
    except Exception:
        pass
    return " ".join(frases)


def listar_tarefas(filtro: str = "todas", categoria: str = "") -> str:
    agora = datetime.now()
    if filtro == "concluidas":
        tarefas = [t for t in tarefas_store.listar_tarefas(incluir_concluidas=True) if t["status"] == "concluida"]
        tarefas.sort(key=lambda t: t["concluida_em"] or "", reverse=True)
        tarefas = tarefas[:10]
    else:
        tarefas = tarefas_store.listar_tarefas()
    if categoria:
        tarefas = [t for t in tarefas if _normalizar(t["categoria"] or "") == _normalizar(categoria)]

    def limite(t):
        return tarefas_store.prazo_como_datetime(t["prazo"])

    filtros = {
        "atrasadas": lambda t: t["atrasada"],
        "hoje": lambda t: limite(t) is not None and limite(t).date() <= agora.date(),
        "semana": lambda t: limite(t) is not None and limite(t) <= agora + timedelta(days=7),
        "alta": lambda t: t["prioridade"] == "alta",
        "bloqueadas": lambda t: t["status"] == "bloqueada",
    }
    if filtro in filtros:
        tarefas = [t for t in tarefas if filtros[filtro](t)]
    # (singular, plural) — "1 tarefa atrasada", "2 tarefas atrasadas", "2 tarefas pra hoje"
    rotulos = {
        "atrasadas": ("atrasada", "atrasadas"), "hoje": ("pra hoje", "pra hoje"),
        "semana": ("pros próximos 7 dias", "pros próximos 7 dias"), "alta": ("de prioridade alta", "de prioridade alta"),
        "bloqueadas": ("bloqueada", "bloqueadas"), "concluidas": ("concluída", "concluídas"),
    }
    singular, plural = rotulos.get(filtro, ("pendente", "pendentes"))
    em = f" em {categoria}" if categoria else ""
    if not tarefas:
        return f"Nenhuma tarefa {singular}{em}."

    def item(t):
        extra = []
        if t["prazo"] and filtro != "concluidas":
            extra.append(("atrasada desde " if t["atrasada"] else "até ") + tarefas_store.formatar_prazo(t["prazo"]))
        if t["status"] in ("em_andamento", "bloqueada"):
            extra.append(tarefas_store.STATUS[t["status"]].lower())
        if t.get("subtarefas_total"):
            extra.append(f"{t['subtarefas_feitas']}/{t['subtarefas_total']}")
        return f"#{t['id']} {t['titulo']}" + (f" ({', '.join(extra)})" if extra else "")

    if filtro != "concluidas":
        tarefas.sort(key=lambda t: (not t["atrasada"], limite(t) or datetime.max, t["id"]))
    cabeca = f"1 tarefa {singular}" if len(tarefas) == 1 else f"{len(tarefas)} tarefas {plural}"
    return f"{cabeca}{em}: " + "; ".join(item(t) for t in tarefas) + "."


def adicionar_subtarefa(tarefa: str, texto: str) -> str:
    alvo, erro = achar_tarefa(tarefa)
    if erro:
        return erro
    try:
        tarefas_store.adicionar_subtarefa(alvo["id"], texto)
    except (ValueError, LookupError) as e:
        return str(e)
    _lembrar_contexto(alvo)
    return f"Subtarefa \"{texto.strip()}\" adicionada na tarefa #{alvo['id']} ({alvo['titulo']})."


def achar_subtarefa(texto: str, tarefa: str | None = None, concluida: bool = True) -> tuple[dict | None, dict | None, str | None]:
    """(subtarefa, tarefa, None) ou (None, None, frase). Procura nas
    tarefas pendentes; marcando como feita, só entre as não feitas."""
    if tarefa:
        dona, erro = achar_tarefa(tarefa)
        if erro:
            return None, None, erro
        donas = [dona]
    else:
        donas = tarefas_store.listar_tarefas()
    candidatas = []
    for d in donas:
        for s in tarefas_store.listar_subtarefas(d["id"]):
            if bool(s["concluida"]) != concluida:  # só as que vão mudar de estado
                candidatas.append({**s, "_tarefa": d})
    achadas, parecidas = _melhores(candidatas, texto, "texto")

    def opcoes(subs):
        return "; ".join(f"\"{s['texto']}\" (#{s['_tarefa']['id']} {s['_tarefa']['titulo']})" for s in subs[:5])

    if len(achadas) == 1:
        return achadas[0], achadas[0]["_tarefa"], None
    if len(achadas) > 1:
        return None, None, f"Achei mais de uma subtarefa assim — qual? {opcoes(achadas)}."
    estado = "pendente" if concluida else "feita"
    if parecidas:
        return None, None, f"Não achei uma subtarefa {estado} \"{texto}\". Você quis dizer: {opcoes(parecidas)}?"
    return None, None, f"Não achei nenhuma subtarefa {estado} parecida com \"{texto}\"."


def concluir_subtarefa(subtarefa: str, tarefa: str = "", concluida: bool = True) -> str:
    sub, dona, erro = achar_subtarefa(subtarefa, tarefa or None, concluida)
    if erro:
        return erro
    tarefas_store.atualizar_subtarefa(sub["id"], concluida=concluida)
    _lembrar_contexto(dona)
    restantes = [s for s in tarefas_store.listar_subtarefas(dona["id"]) if not s["concluida"]]
    fim = " Era a última subtarefa dela." if concluida and not restantes else ""
    acao = "concluída" if concluida else "reaberta"
    return f"Subtarefa \"{sub['texto']}\" {acao} na tarefa #{dona['id']} ({dona['titulo']}).{fim}"


def lembrar_tarefa(tarefa: str, quando: str) -> str:
    alvo, erro = achar_tarefa(tarefa)
    if erro:
        return erro
    try:
        task_id = tasks.criar_lembrete_da_tarefa(alvo["id"], quando)
    except (ValueError, LookupError) as e:
        return str(e)
    _lembrar_contexto(alvo)
    from db import obter_task

    return f"Lembrete da tarefa #{alvo['id']} ({alvo['titulo']}): {tasks.descrever_lembrete(obter_task(task_id))}."


def excluir_tarefa(tarefa: str) -> str:
    """Quem chama é o tools_registry, DEPOIS do Permission Manager
    confirmar — e a referência já veio resolvida pra "#id" (ver
    tools_registry._resolver_tarefa_excluir), então o que foi confirmado
    é o que é excluído."""
    alvo, erro = achar_tarefa(tarefa)
    if erro:
        return erro
    tarefas_store.excluir_tarefa(alvo["id"])
    context_manager.clear_type("task")
    return f"Tarefa #{alvo['id']} ({alvo['titulo']}) excluída."


def detalhe_confirmacao_excluir(args: dict) -> str:
    alvo, _ = achar_tarefa(args.get("tarefa"))
    return f"excluir a tarefa #{alvo['id']} ({alvo['titulo']})" if alvo else f"excluir a tarefa {args.get('tarefa')}"


FERRAMENTAS = {
    "criar_tarefa": (CRIAR_TAREFA_TOOL, criar_tarefa),
    "editar_tarefa": (EDITAR_TAREFA_TOOL, editar_tarefa),
    "comentar_tarefa": (COMENTAR_TAREFA_TOOL, comentar_tarefa),
    "consultar_tarefa": (CONSULTAR_TAREFA_TOOL, consultar_tarefa),
    "listar_tarefas": (LISTAR_TAREFAS_TOOL, listar_tarefas),
    "adicionar_subtarefa": (ADICIONAR_SUBTAREFA_TOOL, adicionar_subtarefa),
    "concluir_subtarefa": (CONCLUIR_SUBTAREFA_TOOL, concluir_subtarefa),
    "lembrar_tarefa": (LEMBRAR_TAREFA_TOOL, lembrar_tarefa),
    "excluir_tarefa": (EXCLUIR_TAREFA_TOOL, excluir_tarefa),
}


# ── Pedido completo (rota da regex) ─────────────────────────────────────
# Sem a lista de tarefas no prompt, de propósito: com ela o modelo
# escolhia um número sozinho quando o nome batia com mais de uma (visto no
# teste: "tarefa do otorrino" foi pra #11 num pedido e pra #7 no
# seguinte). Ele só copia o que o Pedro falou; quem acha a tarefa — e
# pergunta se ficar ambíguo — é achar_tarefa. De quebra o pedido fica
# menor (limite de tokens por minuto da Groq).
_SISTEMA = (
    "Você traduz o pedido do Pedro numa chamada de ferramenta do gerenciador de tarefas do Sofos. "
    "Escolha exatamente uma ferramenta. Copie nomes, datas e textos do jeito que ele falou, sem "
    "inventar nem completar informação."
)

# Modelo menor primeiro: limite de tokens por minuto separado do chat
# livre (que usa o 120b). Se ele falhar, o maior tenta.
MODELOS = ("openai/gpt-oss-20b", "openai/gpt-oss-120b")


def resolver_pedido(texto: str) -> str:
    """Pode levantar permissions.PrecisaConfirmacao (excluir) — quem chama
    devolve a mensagem dela pro Pedro, igual às outras confirmações."""
    import groq_client
    import tools_registry

    schemas = [schema for schema, _ in FERRAMENTAS.values()]
    mensagens = [{"role": "system", "content": _SISTEMA}, {"role": "user", "content": texto}]
    for modelo in MODELOS:
        try:
            nome, args = groq_client.escolher_ferramenta(mensagens, schemas, modelo)
            break
        except Exception as exc:
            print(f"[tarefas_chat] {modelo} não respondeu: {exc}")
    else:
        return (
            "Não consegui falar com a IA agora pra entender esse pedido de tarefa. "
            "Tenta de novo daqui a pouco, ou faz direto na aba Tarefas."
        )
    if nome not in FERRAMENTAS:
        return "Não entendi o que fazer com a tarefa — pode falar de outro jeito?"
    args = {k: v for k, v in args.items() if v not in (None, "")}
    return tools_registry.executar_ferramenta(nome, args)
