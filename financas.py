"""Integração com o Nexo (app pessoal de finanças, static/../financas-pessoais/
index.html) — Sofos lê e grava direto no mesmo documento Firestore que o
Nexo sincroniza (users/{uid}/appdata/main), então qualquer coisa criada por
voz aqui aparece no app na próxima vez que ele abrir (e vice-versa).

Extração de valor/categoria/forma de pagamento é 100% determinística (regex
+ mapa de palavras-chave), mesma filosofia do downloads.py/lembretes.py —
dinheiro é dado demais pra deixar um LLM "chutar" categoria ou valor.

RISCO DE CONCORRÊNCIA: o Nexo sincroniza o documento inteiro de uma vez
(sem merge/transação do lado dele) — se você tiver o Nexo aberto no
navegador E pedir pro Sofos registrar um gasto ao mesmo tempo, o próximo
`save()` do navegador pode sobrescrever o que o Sofos acabou de gravar.
Sofos usa uma transação do Firestore pra minimizar a janela (lê e grava
atômico do lado dele), mas não tem como proteger contra o navegador
sobrescrever depois — isso é uma limitação do próprio Nexo, não do Sofos.
"""

import calendar
import re
import time
import random
from datetime import date, datetime, timedelta

import firebase_admin
from firebase_admin import credentials, auth, firestore

from config import BASE_DIR, NEXO_GOOGLE_EMAIL

_CRED_PATH = BASE_DIR / "secrets" / "financas-firebase-adminsdk.json"

_app = None
_uid_cache = None


def _garantir_app():
    global _app
    if _app is None:
        try:
            _app = firebase_admin.get_app()
        except ValueError:
            cred = credentials.Certificate(str(_CRED_PATH))
            _app = firebase_admin.initialize_app(cred)
    return _app


def _uid() -> str:
    global _uid_cache
    if _uid_cache is None:
        _garantir_app()
        _uid_cache = auth.get_user_by_email(NEXO_GOOGLE_EMAIL).uid
    return _uid_cache


def _doc_ref():
    _garantir_app()
    db = firestore.client()
    return db.document(f"users/{_uid()}/appdata/main")


def financas_configurado() -> bool:
    return _CRED_PATH.exists() and bool(NEXO_GOOGLE_EMAIL)


def _mk(d: datetime | None = None) -> str:
    d = d or datetime.now()
    return f"{d.year:04d}-{d.month:02d}"


def _uid_gasto() -> str:
    # mesmo esquema do uid() em index.html (Date.now base36 + sufixo
    # aleatório) — não precisa ser idêntico, só único e no mesmo "formato"
    # dos ids que o próprio Nexo já gera, pra não destoar no app.
    return _base36(int(time.time() * 1000)) + "".join(random.choices("abcdefghijklmnopqrstuvwxyz0123456789", k=5))


def _base36(n: int) -> str:
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    if n == 0:
        return "0"
    out = []
    while n:
        n, r = divmod(n, 36)
        out.append(digits[r])
    return "".join(reversed(out))


# ── Categorias e formas de pagamento (mesmos ids do CATS/PAYS em index.html) ──

CATEGORIAS = {
    "food": ["comida", "alimenta", "restaurante", "ifood", "lanchonete", "lanche"],
    "market": ["mercado", "supermercado", "feira", "hortifruti"],
    "trans": ["transporte", "onibus", "ônibus", "uber", "99", "taxi", "táxi", "gasolina", "combustivel", "combustível", "estacionamento"],
    "house": ["casa", "aluguel", "condominio", "condomínio", "luz", "agua", "água", "internet", "gas", "gás"],
    "health": ["saude", "saúde", "remedio", "remédio", "farmacia", "farmácia", "medico", "médico", "consulta", "plano de saude", "plano de saúde"],
    "leisure": ["lazer", "cinema", "bar", "balada", "viagem", "passeio", "show"],
    "shop": ["compras", "roupa", "loja", "shopping", "sapato", "tenis", "tênis"],
    "subs": ["assinatura", "netflix", "spotify", "amazon prime", "streaming", "disney"],
    "edu": ["educa", "curso", "faculdade", "livro", "escola"],
}

FORMAS_PAGAMENTO = {
    "pix": ["pix"],
    "cash": ["dinheiro", "espécie", "especie"],
    "debit": ["debito", "débito"],
    "credit": ["credito", "crédito"],
    "vr": ["vale refeicao", "vale refeição", "vale-refeicao", "vale-refeição", "vr"],
    "top": ["vale transporte", "cartao top", "cartão top", "top"],
}

_NOMES_CATEGORIA = {
    "food": "Alimentação", "market": "Mercado", "trans": "Transporte", "house": "Casa",
    "health": "Saúde", "leisure": "Lazer", "shop": "Compras", "subs": "Assinaturas",
    "edu": "Educação", "other": "Outros",
}
_NOMES_PAGAMENTO = {
    "cash": "dinheiro", "debit": "débito", "credit": "crédito", "pix": "PIX",
    "vr": "vale refeição", "top": "cartão TOP",
}


def _contem_palavra(texto_low: str, palavra: str) -> bool:
    # \b não serve pra frases com espaço dentro da palavra-chave ("vale
    # refeicao") nem pra palavras acentuadas nas bordas, então escapa e
    # troca o espaço interno por \s+, com lookaround em vez de \b puro.
    padrao = r"(?<![\wÀ-ÿ])" + re.escape(palavra.strip()).replace(r"\ ", r"\s+") + r"(?![\wÀ-ÿ])"
    return re.search(padrao, texto_low) is not None


def _detectar_categoria(descricao: str) -> str:
    # Roda na DESCRIÇÃO JÁ LIMPA (sem o verbo "gastei"), não no texto
    # bruto — "gastei" contém "gas" como substring, o que já causou um
    # gasto sem categoria nenhuma cair errado em "Casa" (keyword "gas" de
    # conta de gás) antes dessa função ganhar limite de palavra.
    texto_low = f" {descricao.lower()} "
    for cat_id, palavras in CATEGORIAS.items():
        if any(_contem_palavra(texto_low, p) for p in palavras):
            return cat_id
    return "other"


def _detectar_forma_pagamento(descricao: str) -> str:
    texto_low = f" {descricao.lower()} "
    for forma_id, palavras in FORMAS_PAGAMENTO.items():
        if any(_contem_palavra(texto_low, p) for p in palavras):
            return forma_id
    return "pix"  # forma mais comum quando não especificado


# ── Registrar gasto por voz ──────────────────────────────────────────────

_VALOR = re.compile(r"(\d+(?:[.,]\d{1,2})?)\s*(?:reais|real|r\$)?", re.IGNORECASE)
_VERBO_GASTO = re.compile(r"\bgast(ei|o|ar)\b", re.IGNORECASE)
# "registra(r) uma compra/gasto de..." — jeito alternativo de pedir a
# mesma coisa que "gastei X" (visto na prática: "resgitrar compra de 50
# reais no mercado" caiu no Ollama, que INVENTOU ter registrado uma
# compra que nunca existiu, porque só "gast(ei|o|ar)" não cobria essa
# frase, nem o "reg[is]{0,2}strar?" original — a troca de letras em
# "resgitrar" nem começa com "reg"). Tolerante a essa transposição
# específica (g/s trocados) e outras grafias próximas.
_VERBO_REGISTRAR_COMPRA = re.compile(
    r"\bre[gs][gis]{1,3}trar?\b.{0,20}\b(compra|gasto)\b", re.IGNORECASE
)
_ONTEM = re.compile(r"\bontem\b", re.IGNORECASE)
_HOJE = re.compile(r"\bhoje\b", re.IGNORECASE)
_PARENTESES = re.compile(r"\(([^)]+)\)")


def eh_pedido_de_registrar_gasto(texto: str) -> bool:
    tem_verbo = bool(_VERBO_GASTO.search(texto)) or bool(_VERBO_REGISTRAR_COMPRA.search(texto))
    return tem_verbo and bool(_VALOR.search(texto))


def _limpar_descricao(texto: str, valor_match: re.Match) -> str:
    resto = texto[: valor_match.start()] + " " + texto[valor_match.end() :]
    resto = _VERBO_REGISTRAR_COMPRA.sub("", resto)
    resto = _VERBO_GASTO.sub("", resto)
    resto = _ONTEM.sub("", resto)
    resto = _HOJE.sub("", resto)
    resto = re.sub(r"\breais?\b|\br\$\b", "", resto, flags=re.IGNORECASE)
    # +, não só uma vez: "registrar um gasto DE 30 reais NA farmacia" deixa
    # dois conectores empilhados ("de" sobrando da frase + "na" natural),
    # um sub() sem + só tirava o primeiro e sobrava "na farmacia" inteiro.
    resto = re.sub(r"^\s*(?:(?:em|no|na|de|com|pra|para)\s+)+", "", resto.strip(), flags=re.IGNORECASE)
    resto = re.sub(r"\s{2,}", " ", resto).strip(" .,")
    return resto or "gasto"


def resolver_registrar_gasto(texto: str) -> str:
    if not financas_configurado():
        return "A integração com o Nexo ainda não está configurada."

    # "gastei 5,80 (C3 - Escola) no top" — o que tá entre parênteses vira a
    # descrição direto (mesma convenção que o próprio Nexo usa nos gastos
    # importados por e-mail, tipo "078 - Escola"), e some do texto antes de
    # detectar categoria/forma de pagamento pra não confundir palavra do
    # nome do gasto com palavra-chave de categoria (ex: "Escola" batendo
    # com a categoria Educação por engano num gasto que é de transporte).
    m_parenteses = _PARENTESES.search(texto)
    descricao_manual = m_parenteses.group(1).strip() if m_parenteses else None
    texto_sem_parenteses = _PARENTESES.sub(" ", texto)

    m = _VALOR.search(texto_sem_parenteses)
    if not m:
        return "Não consegui identificar o valor do gasto — tenta falar tipo 'gastei 50 reais no mercado'."

    valor = float(m.group(1).replace(",", "."))
    texto_limpo = _limpar_descricao(texto_sem_parenteses, m)
    categoria = _detectar_categoria(texto_limpo)
    forma = _detectar_forma_pagamento(texto_limpo)
    if categoria == "other":
        # forma de pagamento já entrega a categoria de graça quando é
        # benefício de uso restrito — TOP só paga transporte, VR só paga
        # comida (mesmo padrão da própria importação de e-mail do Nexo).
        if forma == "top":
            categoria = "trans"
        elif forma == "vr":
            categoria = "food"
    descricao = descricao_manual or texto_limpo
    data_gasto = datetime.now()
    if _ONTEM.search(texto):
        data_gasto -= timedelta(days=1)
    data_iso = data_gasto.strftime("%Y-%m-%d")
    mes = _mk(data_gasto)

    gasto = {
        "id": _uid_gasto(),
        "createdAt": int(time.time() * 1000),
        "amount": valor,
        "description": descricao,
        "category": categoria,
        "paymentMethod": forma,
        "date": data_iso,
        "notes": "",
    }
    _gravar_gasto(gasto, mes)

    return (
        f"Registrado: {_NOMES_CATEGORIA.get(categoria, categoria)} — "
        f"R$ {valor:.2f}".replace(".", ",") + f" ({descricao}), via {_NOMES_PAGAMENTO.get(forma, forma)}."
    )


def _gravar_gasto(gasto: dict, mes: str) -> None:
    """Núcleo de escrita no Firestore, compartilhado por
    resolver_registrar_gasto (voz, já detectou categoria/forma por regex)
    e registrar_gasto_estruturado (rotina.py, já sabe exatamente o que
    quer gravar) — só um lugar decide como o documento é atualizado."""
    ref = _doc_ref()

    @firestore.transactional
    def _gravar(transaction):
        snap = ref.get(transaction=transaction)
        dados = snap.to_dict() or {}
        dados.setdefault("data", {})
        dados["data"].setdefault(mes, _mes_vazio())
        dados["data"][mes].setdefault("expenses", [])
        dados["data"][mes]["expenses"].insert(0, gasto)
        transaction.set(ref, dados)

    _garantir_app()
    transaction = firestore.client().transaction()
    _gravar(transaction)


def registrar_gasto_estruturado(
    valor: float, descricao: str, categoria: str, forma_pagamento: str, data_iso: str
) -> str:
    """Grava um gasto já resolvido por outro módulo (rotina.py, depois de
    confirmação explícita do Pedro) — sem regex, sem inferir categoria/
    forma de pagamento, reaproveitando o mesmo núcleo de escrita que
    resolver_registrar_gasto usa. Quem chama isso já decidiu tudo; esta
    função só grava."""
    if not financas_configurado():
        return "A integração com o Nexo ainda não está configurada."

    data_gasto = datetime.strptime(data_iso, "%Y-%m-%d")
    mes = _mk(data_gasto)
    gasto = {
        "id": _uid_gasto(),
        "createdAt": int(time.time() * 1000),
        "amount": valor,
        "description": descricao,
        "category": categoria,
        "paymentMethod": forma_pagamento,
        "date": data_iso,
        "notes": "",
    }
    _gravar_gasto(gasto, mes)

    return (
        f"Registrado: {_NOMES_CATEGORIA.get(categoria, categoria)} — "
        f"R$ {valor:.2f}".replace(".", ",") + f" ({descricao}), via {_NOMES_PAGAMENTO.get(forma_pagamento, forma_pagamento)}."
    )


def listar_gastos_do_dia(data_iso: str) -> list[dict]:
    """Só leitura — usado por rotina.py pra reconciliar o que já foi
    gasto hoje contra o que era esperado. [] quando não configurado ou o
    Firestore está fora do ar — quem chama trata isso como "não dá pra
    confirmar nada agora", nunca como "nada aconteceu"."""
    if not financas_configurado():
        return []
    try:
        snap = _doc_ref().get()
    except Exception:
        return []
    if not snap.exists:
        return []
    dados = snap.to_dict()
    mes = _mk(datetime.strptime(data_iso, "%Y-%m-%d"))
    md = (dados.get("data") or {}).get(mes) or {}
    return [e for e in md.get("expenses", []) if e.get("date") == data_iso]


def _mes_vazio() -> dict:
    return {
        "salary": {}, "expenses": [], "fixedBills": [],
        "vr": {"received": 0, "receivedDate": None},
        "top": {"startBalance": 0, "recharges": []},
        "investments": [], "extraIncome": [],
    }


# ── Consultas (leitura) ──────────────────────────────────────────────────

_PALAVRA_VR = re.compile(r"\bv[ae]le[-\s]?refei[cç][aã]o\b|\bvr\b", re.IGNORECASE)
_PALAVRA_TOP = re.compile(r"\bv[ae]le[-\s]?transporte\b|\btop\b", re.IGNORECASE)
_PALAVRA_CONTAS_FIXAS = re.compile(r"\bcontas?\s+fixas?\b", re.IGNORECASE)
_PALAVRA_GASTO = re.compile(r"\bgast(ei|o|os)\b|\bquanto\b", re.IGNORECASE)
_PALAVRA_FINANCAS = re.compile(r"\bfinan[cç]as?\b|\bnexo\b", re.IGNORECASE)


def eh_pedido_de_resumo_financeiro(texto: str) -> bool:
    if _PALAVRA_VR.search(texto) or _PALAVRA_TOP.search(texto) or _PALAVRA_CONTAS_FIXAS.search(texto):
        return True
    return bool(_PALAVRA_GASTO.search(texto)) and bool(_PALAVRA_FINANCAS.search(texto) or "mes" in texto.lower() or "mês" in texto.lower())


def _mes_anterior(mes: str) -> str:
    ano, mo = (int(p) for p in mes.split("-"))
    if mo == 1:
        return f"{ano - 1:04d}-12"
    return f"{ano:04d}-{mo - 1:02d}"


# Limite de profundidade da recursão de carry-over — rede de segurança
# contra dado malformado (nunca deveria bater na prática, cada passo sobe
# um mês real). 24 = 2 anos de histórico, bem mais que o suficiente.
_MAX_PROFUNDIDADE_CARRY_OVER = 24


def _calcular_vr_carry_over(dados: dict, mes: str, _profundidade: int = 0) -> float:
    """Espelha calcVRCarryOver do Nexo (financas-pessoais/index.html): usa
    vr.carryOver se alguém setou à mão, senão recorre pro saldo final do
    mês anterior (calcVRBal recursivo — ver _calcular_vr), 0 quando não
    existe mês anterior com dados."""
    md = (dados.get("data") or {}).get(mes) or {}
    vr = md.get("vr") or {}
    carry = vr.get("carryOver")
    if isinstance(carry, (int, float)):
        return carry
    if _profundidade >= _MAX_PROFUNDIDADE_CARRY_OVER:
        return 0.0
    anterior = _mes_anterior(mes)
    if anterior not in (dados.get("data") or {}):
        return 0.0
    return _calcular_vr(dados, anterior, _profundidade + 1)


def _calcular_vr(dados: dict, mes: str, _profundidade: int = 0) -> float:
    """Saldo de VR do mês — mesma fórmula do Nexo (calcVRBal): recebido do
    mês + o que sobrou do mês anterior (recursivo, ver
    _calcular_vr_carry_over) - gasto em VR no mês.

    Achado ao vivo (Pedro): antes disso só olhava "vr.carryOver" (campo
    que o app só grava quando alguém edita o saldo a mão — normalmente
    ausente) e caía pra 0 quando ausente, então o saldo falado só contava
    a última recarga, nunca o que sobrou de meses passados — diferente do
    que o próprio app mostra."""
    md = (dados.get("data") or {}).get(mes) or {}
    vr = md.get("vr") or {}
    recebido = vr.get("received") or 0
    gasto = sum(e["amount"] for e in md.get("expenses", []) if e.get("paymentMethod") == "vr")
    carry = _calcular_vr_carry_over(dados, mes, _profundidade)
    return max(0.0, carry + recebido - gasto)


def _calcular_top_carry_over(dados: dict, mes: str, _profundidade: int = 0) -> float:
    """Mesmo padrão de _calcular_vr_carry_over, mas pro TOP — carry-over
    que não existe no Nexo hoje (calcTOPBal lá só usa top.startBalance,
    campo 100% manual). Adicionado nos dois lados (Sofos e
    financas-pessoais/index.html) a pedido do Pedro, pra também carregar
    sozinho o saldo TOP de mês em mês, igual já acontecia só com o VR."""
    md = (dados.get("data") or {}).get(mes) or {}
    top = md.get("top") or {}
    carry = top.get("carryOver")
    if isinstance(carry, (int, float)):
        return carry
    if _profundidade >= _MAX_PROFUNDIDADE_CARRY_OVER:
        return 0.0
    anterior = _mes_anterior(mes)
    if anterior not in (dados.get("data") or {}):
        return 0.0
    return _calcular_top(dados, anterior, _profundidade + 1)


def _calcular_top(dados: dict, mes: str, _profundidade: int = 0) -> float:
    """Saldo de TOP do mês — startBalance (editado à mão, ver
    saveTOPBal no index.html) + o que sobrou do mês anterior (recursivo,
    ver _calcular_top_carry_over) + recargas do mês - gasto em TOP no
    mês."""
    md = (dados.get("data") or {}).get(mes) or {}
    top = md.get("top") or {}
    inicio = top.get("startBalance") or 0
    recargas = sum(r.get("amount", 0) for r in top.get("recharges", []))
    gasto = sum(e["amount"] for e in md.get("expenses", []) if e.get("paymentMethod") == "top")
    carry = _calcular_top_carry_over(dados, mes, _profundidade)
    return max(0.0, carry + inicio + recargas - gasto)


def _calcular_gasto_mes(dados: dict, mes: str) -> float:
    md = (dados.get("data") or {}).get(mes) or {}
    return sum(
        e["amount"] for e in md.get("expenses", [])
        if e.get("paymentMethod") not in ("vr", "top")
    )


def resolver_resumo_financeiro(texto: str) -> str:
    if not financas_configurado():
        return "A integração com o Nexo ainda não está configurada."

    try:
        snap = _doc_ref().get()
    except Exception as exc:
        return f"Não consegui acessar os dados do Nexo agora: {exc}"

    if not snap.exists:
        return "Não encontrei dados do Nexo pra essa conta."

    dados = snap.to_dict()
    mes = _mk()

    if _PALAVRA_VR.search(texto):
        return _formatar_saldo_vr(dados, mes)

    if _PALAVRA_TOP.search(texto):
        saldo = _calcular_top(dados, mes)
        return f"Seu saldo de vale transporte esse mês é R$ {saldo:.2f}".replace(".", ",") + "."

    if _PALAVRA_CONTAS_FIXAS.search(texto):
        md = (dados.get("data") or {}).get(mes) or {}
        pendentes = [b for b in md.get("fixedBills", []) if not b.get("paid")]
        if not pendentes:
            return "Nenhuma conta fixa pendente esse mês (ou você ainda não cadastrou nenhuma no Nexo)."
        itens = [f"{b['name']} (vence dia {b['dueDay']}): R$ {b['amount']:.2f}".replace(".", ",") for b in pendentes]
        return f"Contas fixas pendentes: " + "; ".join(itens) + "."

    total = _calcular_gasto_mes(dados, mes)
    return f"Você já gastou R$ {total:.2f}".replace(".", ",") + " esse mês (sem contar vale refeição/transporte)."


def _formatar_saldo_vr(dados: dict, mes: str) -> str:
    saldo = _calcular_vr(dados, mes)
    return f"Seu saldo de vale refeição é R$ {saldo:.2f}".replace(".", ",") + "."


def saldo_vr_frase() -> str | None:
    """Usado pelo resumo.py (resumo do dia) — None se não der pra
    calcular (Nexo não configurado, sem dados, Firestore fora do ar)."""
    if not financas_configurado():
        return None
    try:
        snap = _doc_ref().get()
    except Exception:
        return None
    if not snap.exists:
        return None
    return _formatar_saldo_vr(snap.to_dict(), _mk())


def contas_fixas_vencendo_hoje() -> list[dict]:
    """Usado pelo resumo.py — só as de HOJE (diferente de
    sincronizar_lembretes_contas_fixas, que olha os próximos
    DIAS_ANTECEDENCIA_CONTA_FIXA dias)."""
    if not financas_configurado():
        return []
    try:
        snap = _doc_ref().get()
    except Exception:
        return []
    if not snap.exists:
        return []
    dados = snap.to_dict()
    md = (dados.get("data") or {}).get(_mk()) or {}
    hoje = date.today().day
    return [b for b in md.get("fixedBills", []) if not b.get("paid") and b.get("dueDay") == hoje]


# ── Lembrete automático de contas fixas vencendo ─────────────────────────
# Reaproveita o lembretes.py que já existe em vez de inventar um segundo
# sistema de aviso — uma conta fixa perto de vencer vira um lembrete comum
# (toast + push + banner do /mobile), só criado automaticamente em vez de
# por pedido. Chamado pela mesma thread de fundo que já confere lembretes
# a cada minuto (ver widget.py's _checar_lembretes).

DIAS_ANTECEDENCIA_CONTA_FIXA = 3


def sincronizar_lembretes_contas_fixas() -> None:
    if not financas_configurado():
        return

    from db import criar_lembrete, listar_lembretes_pendentes

    try:
        snap = _doc_ref().get()
    except Exception as exc:
        print(f"[financas] não consegui checar contas fixas: {exc}")
        return

    if not snap.exists:
        return

    dados = snap.to_dict()
    mes = _mk()
    md = (dados.get("data") or {}).get(mes)
    if not md:
        return  # mês ainda não foi aberto no Nexo — nada a checar

    hoje = date.today()
    ultimo_dia_mes = calendar.monthrange(hoje.year, hoje.month)[1]
    ja_lembrados = {l["texto"] for l in listar_lembretes_pendentes(limite=200)}

    for bill in md.get("fixedBills", []):
        if bill.get("paid"):
            continue
        dia = min(int(bill.get("dueDay") or 1), ultimo_dia_mes)
        vencimento = date(hoje.year, hoje.month, dia)
        dias_faltando = (vencimento - hoje).days
        if not (0 <= dias_faltando <= DIAS_ANTECEDENCIA_CONTA_FIXA):
            continue

        valor_fmt = f"R$ {bill.get('amount', 0):.2f}".replace(".", ",")
        texto = f"conta fixa {bill.get('name', '?')} vence dia {dia} — {valor_fmt}"
        if texto in ja_lembrados:
            continue  # já criado numa checagem anterior, não duplica

        quando = datetime(hoje.year, hoje.month, dia, 9, 0)
        criar_lembrete(texto, quando.isoformat())
