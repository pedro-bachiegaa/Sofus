"""Motor de rotina — expectativas semanais de escola/trabalho/curso do
Pedro comparadas com gastos reais já registrados no financeiro
(financas.py, que por sua vez lê o mesmo Firestore que o Nexo sincroniza).

Princípio central (nunca violar): rotina esperada != gasto confirmado. Um
item da ROTINA_SEMANAL nunca é tratado como "aconteceu" só porque era
esperado — só vira REGISTRADO quando (a) uma transação real bate com ele,
ou (b) o Pedro confirma duas vezes (aconteceu -> quer registrar). Fluxo
sempre: DETECTA -> PERGUNTA -> CONFIRMA(aconteceu) -> SUGERE(registrar) ->
CONFIRMA(registrar) -> EXECUTA. Nunca cria gasto sozinho.

Duas camadas de confirmação:
- Camada 1 ("isso aconteceu?"): estado próprio deste módulo, em memória,
  por processo (_pendencia_aberta) — respostas em linguagem natural
  ("sim"/"não fui"/"meu pai me buscou"...) reconhecidas por regex, nunca
  pelo modelo.
- Camada 2 ("quer que eu registre?"): reaproveita o Permission Manager
  (permissions.py) que o resto do app já usa pra qualquer ação
  consequente — mesmo "sim"/"não" que widget.py/llm_client.py já tratam
  hoje pra outras ferramentas.

100% determinístico — nenhuma função aqui chama Ollama. Toda função
pública engole qualquer exceção e devolve um valor seguro (None/False):
essa camada nunca pode derrubar inicialização, chat, voz, financeiro,
widget ou mobile."""

import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable

import db
import financas
import permissions
from tarefas import _DIAS_SEMANA

# ── Configuração (opcional — .env.example documenta, nada obrigatório) ──

_ROTINA_ATIVADA = os.getenv("SOFOS_ROTINA_ATIVADA", "true").lower() == "true"
_TOLERANCIA_MINUTOS_PADRAO = int(os.getenv("SOFOS_ROTINA_TOLERANCIA_MINUTOS", "60"))
_MAX_INTERVENCOES_SESSAO = int(os.getenv("SOFOS_ROTINA_MAX_INTERVENCOES_SESSAO", "1"))
# Quantos dias pra trás, além de hoje, reconciliar_hoje() confere — o
# Sofos não fica de pé o tempo todo (widget fechado, PC desligado), então
# sem isso um dia em que ele simplesmente não rodou durante a janela de
# conferência nunca geraria pendência nenhuma, mesmo o gasto real tendo
# ficado sem registrar.
_LOOKBACK_DIAS = int(os.getenv("SOFOS_ROTINA_LOOKBACK_DIAS", "3"))

# Não repergunta a MESMA pendência antes disso, mesmo que ainda esteja
# pendente — evita perguntar de novo a cada mensagem só porque ainda não
# foi respondida.
_REASK_GAP_MINUTOS = 120

# Silêncio de menções (não perguntas do Pedro, MENÇÕES espontâneas deste
# módulo) maior que isso reseta o contador de "intervenções por sessão" —
# conceito próprio deste módulo, em memória, não compartilhado com
# personality.py de propósito (acoplar aos dois exigiria coordenar ordem
# de execução entre os dois módulos só por um efeito cosmético).
_LIMIAR_NOVA_SESSAO_SEGUNDOS = 1800


# ── Dados: rotina semanal ────────────────────────────────────────────

SEGUNDA, TERCA, QUARTA, QUINTA, SEXTA, SABADO, DOMINGO = range(7)


@dataclass(frozen=True)
class ItemRotina:
    id: str
    weekday: int
    tipo: str                              # "escola" | "metro" | "onibus" | "curso"
    direcao: str | None                    # "ida" | "volta" | None
    descricao: str                         # rótulo humano, usado nas perguntas
    categoria_esperada: str                # id de financas.CATEGORIAS
    keywords_descricao: tuple[str, ...]    # sinal PRIMÁRIO de match contra gasto real
    hora_minima_conferencia: str           # "HH:MM" — nunca pergunta antes disso
    valor_esperado: float | None = None    # sinal SECUNDÁRIO — nunca obrigatório pro match
    forma_pagamento_esperada: str | None = "top"
    tolerancia_sync_min: int = _TOLERANCIA_MINUTOS_PADRAO


# Valores/horários confirmados pelo Pedro (2026-09-02, revisado no mesmo
# dia): escola/curso R$5,80, metrô R$5,92 (ida e volta), ônibus R$6,40 (só
# na volta — o pai leva até o metrô na ida, nunca há ônibus de ida). Curso
# de quinta é o Jovem Aprendiz (manhã, 08:00-12:00), não tem nada a ver com
# o trabalho de seg/qua (tarde) nem com a escola (agora à noite, 18:40,
# inclusive quinta).
_ITENS: list[ItemRotina] = [
    ItemRotina("seg_trabalho_metro_ida", SEGUNDA, "metro", "ida", "metrô (ida pro trabalho)",
               "trans", ("metro", "metrô"), "07:00", valor_esperado=5.92),
    ItemRotina("seg_trabalho_metro_volta", SEGUNDA, "metro", "volta", "metrô (volta do trabalho)",
               "trans", ("metro", "metrô"), "14:30", valor_esperado=5.92),
    ItemRotina("seg_trabalho_onibus_volta", SEGUNDA, "onibus", "volta", "ônibus (volta do trabalho)",
               "trans", ("onibus", "ônibus"), "15:00", valor_esperado=6.40),
    ItemRotina("seg_escola", SEGUNDA, "escola", None, "transporte da escola",
               "edu", ("escola",), "18:40", valor_esperado=5.80),

    ItemRotina("ter_escola", TERCA, "escola", None, "transporte da escola",
               "edu", ("escola",), "18:40", valor_esperado=5.80),

    ItemRotina("qua_trabalho_metro_ida", QUARTA, "metro", "ida", "metrô (ida pro trabalho)",
               "trans", ("metro", "metrô"), "07:00", valor_esperado=5.92),
    ItemRotina("qua_trabalho_metro_volta", QUARTA, "metro", "volta", "metrô (volta do trabalho)",
               "trans", ("metro", "metrô"), "14:30", valor_esperado=5.92),
    ItemRotina("qua_trabalho_onibus_volta", QUARTA, "onibus", "volta", "ônibus (volta do trabalho)",
               "trans", ("onibus", "ônibus"), "15:00", valor_esperado=6.40),
    ItemRotina("qua_escola", QUARTA, "escola", None, "transporte da escola",
               "edu", ("escola",), "18:40", valor_esperado=5.80),

    ItemRotina("qui_curso_ida", QUINTA, "curso", "ida", "transporte do curso (ida)",
               "edu", ("curso",), "08:00", valor_esperado=5.80, tolerancia_sync_min=30),
    ItemRotina("qui_curso_volta", QUINTA, "curso", "volta", "transporte do curso (volta)",
               "edu", ("curso",), "12:00", valor_esperado=5.80, tolerancia_sync_min=30),
    ItemRotina("qui_escola", QUINTA, "escola", None, "transporte da escola",
               "edu", ("escola",), "18:40", valor_esperado=5.80),

    ItemRotina("sex_escola", SEXTA, "escola", None, "transporte da escola",
               "edu", ("escola",), "18:40", valor_esperado=5.80),
]

ROTINA_SEMANAL: dict[int, list[ItemRotina]] = {}
for _i in _ITENS:
    ROTINA_SEMANAL.setdefault(_i.weekday, []).append(_i)

_ITENS_POR_ID: dict[str, ItemRotina] = {i.id: i for i in _ITENS}


# ── Estado em memória (por processo — widget.py e o servidor mobile são
#    processos separados, cada um com sua própria pendência aberta, mesmo
#    padrão de permissions._pendente) ────────────────────────────────

@dataclass
class _PendenciaAberta:
    data: str
    item_ids: list[str]
    aguardando_valor_de: str | None = None


_pendencia_aberta: _PendenciaAberta | None = None
_ultima_mencao_em: datetime | None = None
_intervencoes_desde_nova_sessao = 0


def _agora_iso() -> str:
    return datetime.now().isoformat()


# ── Reconciliação (determinístico, sem LLM) ──────────────────────────

def _hora_liberada(item: ItemRotina, dia: date) -> datetime:
    hora, minuto = (int(p) for p in item.hora_minima_conferencia.split(":"))
    base = datetime(dia.year, dia.month, dia.day, hora, minuto)
    return base + timedelta(minutes=item.tolerancia_sync_min)


def _buscar_transacao(item: ItemRotina, gastos: list[dict]) -> dict | None:
    """Match por descrição (primário), desempatado por categoria e só
    então por valor (±R$0,05) — nunca usa valor sozinho, pra não gerar
    falso positivo (ex: outro gasto de R$5,80 que não tem nada a ver)."""
    candidatos = [
        g for g in gastos
        if any(kw in (g.get("description") or "").lower() for kw in item.keywords_descricao)
    ]
    if not candidatos:
        return None
    if len(candidatos) == 1:
        return candidatos[0]
    por_categoria = [g for g in candidatos if g.get("category") == item.categoria_esperada] or candidatos
    if item.valor_esperado is not None:
        exatos = [g for g in por_categoria if abs((g.get("amount") or 0) - item.valor_esperado) < 0.05]
        if exatos:
            return exatos[0]
    return por_categoria[0]


def _reconciliar_dia(dia: date, agora: datetime) -> None:
    """Mesmo algoritmo pra um dia específico (hoje ou um dos últimos
    _LOOKBACK_DIAS) — pra um dia passado, _hora_liberada(item, dia) já
    ficou pra trás há muito, então o item nunca é considerado "cedo
    demais", só falta mesmo a transação."""
    dia_iso = dia.isoformat()
    if db.esta_em_periodo_suspenso(dia_iso):
        return

    try:
        gastos = financas.listar_gastos_do_dia(dia_iso)
    except Exception:
        return  # financeiro fora do ar — não inventa nada, só não confere agora

    itens = [
        item for item in ROTINA_SEMANAL.get(dia.weekday(), [])
        if not db.excecao_permanente_ativa(dia.weekday(), item.id)
    ]
    # Cópia que vai perdendo itens conforme casam — sem isso, um único
    # gasto de metrô bateria com "metrô ida" E "metrô volta" ao mesmo
    # tempo (mesmas keywords_descricao, o texto real não distingue
    # sentido), fazendo os dois virarem REGISTRADO com uma perna só.
    gastos_disponiveis = list(gastos)
    for item in itens:
        status = db.obter_status_item(dia_iso, item.id)
        if status and status["status"] == "registrado":
            # Já resolvido (nessa chamada ou numa anterior) — ainda assim
            # consome a transação que bateu com ele de gastos_disponiveis,
            # senão um irmão com as mesmas keywords_descricao (ex: metrô
            # ida/volta) reivindicaria a MESMA transação de novo numa
            # passada futura.
            anterior = _buscar_transacao(item, gastos_disponiveis)
            if anterior is not None:
                gastos_disponiveis.remove(anterior)
            continue
        if status and status["status"] in ("nao_ocorreu", "ignorado"):
            continue  # terminal — nunca reabre sozinho
        if status and status["status"] == "confirmado":
            continue  # já confirmado, esperando o passo 2 (registro), não repergunta

        candidato = _buscar_transacao(item, gastos_disponiveis)
        if candidato is not None:
            gastos_disponiveis.remove(candidato)
            db.marcar_status(dia_iso, item.id, "registrado", _agora_iso(), observacao="transação encontrada")
            continue  # resolve sozinho, sem nunca perguntar

        if agora < _hora_liberada(item, dia):
            continue  # cedo demais, nem cria pendência ainda

        if status is None:
            db.criar_pendencia(dia_iso, item.id, _agora_iso())


def reconciliar_hoje(agora: datetime | None = None) -> None:
    """Confere a rotina de hoje E dos últimos _LOOKBACK_DIAS dias contra
    os gastos reais — resolve sozinho (REGISTRADO) o que já bate com uma
    transação real, cria pendência (PENDENTE) só pro que passou da
    janela+tolerância e ainda não tem linha nenhuma, e nunca reabre um
    status terminal.

    O lookback existe porque o Sofos não fica rodando o tempo todo (widget
    fechado, computador desligado) — sem olhar pra trás, um dia em que o
    Sofos simplesmente não estava de pé durante a janela de conferência
    ficaria pra sempre sem pendência nenhuma, mesmo o gasto genuinamente
    tendo ficado sem registrar. Chamado tanto pelo loop periódico do
    widget quanto por talvez_mencao_pendencia() (que roda isso antes de
    decidir o que dizer)."""
    if not _ROTINA_ATIVADA:
        return
    try:
        agora = agora or datetime.now()
        for dias_atras in range(_LOOKBACK_DIAS + 1):
            _reconciliar_dia(agora.date() - timedelta(days=dias_atras), agora)
    except Exception:
        pass


# ── Menção espontânea (widget.py/llm_client.py chamam só isso) ───────

def _pode_perguntar_de_novo(status_row: dict, agora: datetime) -> bool:
    ultima = status_row.get("ultima_pergunta_em")
    if not ultima:
        return True
    try:
        ultima_dt = datetime.fromisoformat(ultima)
    except ValueError:
        return True
    return (agora - ultima_dt).total_seconds() >= _REASK_GAP_MINUTOS * 60


def _registrar_mencao(agora: datetime) -> None:
    global _ultima_mencao_em, _intervencoes_desde_nova_sessao
    if _ultima_mencao_em is None or (agora - _ultima_mencao_em).total_seconds() >= _LIMIAR_NOVA_SESSAO_SEGUNDOS:
        _intervencoes_desde_nova_sessao = 0
    _intervencoes_desde_nova_sessao += 1
    _ultima_mencao_em = agora


def _quando_dizer(dia: date, hoje: date) -> str:
    diferenca = (hoje - dia).days
    if diferenca <= 0:
        return "hoje"
    if diferenca == 1:
        return "ontem"
    return f"dia {dia.strftime('%d/%m')}"


def _compor_pergunta(itens: list[ItemRotina], dia: date, hoje: date) -> str:
    quando = _quando_dizer(dia, hoje)
    if len(itens) == 1:
        return f"Não encontrei o {itens[0].descricao} de {quando}. Aconteceu normalmente?"
    nomes = ", ".join(i.descricao for i in itens[:-1]) + f" e {itens[-1].descricao}"
    return f"Ficaram alguns transportes de {quando} sem confirmação: {nomes}. Foi tudo normal?"


def talvez_mencao_pendencia(agora: datetime | None = None) -> str | None:
    """Única função que decide se vale mencionar algo agora — devolve
    None na maior parte das vezes. Respeita: janela+tolerância já
    passada, no máximo SOFOS_ROTINA_MAX_INTERVENCOES_SESSAO menções
    espontâneas por "sessão" (silêncio de _LIMIAR_NOVA_SESSAO_SEGUNDOS
    reseta o contador), e não repergunta a mesma pendência antes de
    _REASK_GAP_MINUTOS. Agrupa tudo que está pronto pra perguntar numa
    frase só, nunca um interrogatório item a item.

    Procura pendência do dia mais ANTIGO primeiro dentro do lookback
    (ver reconciliar_hoje) — evita empilhar "hoje" por cima de um "ontem"
    que nunca chegou a ser perguntado, e nomeia o dia na pergunta
    ("ontem"/"dia DD/MM") sempre que não for hoje, pra nunca soar como se
    fosse sobre agora."""
    if not _ROTINA_ATIVADA:
        return None
    try:
        agora = agora or datetime.now()
        reconciliar_hoje(agora)
        hoje = agora.date()

        if _ultima_mencao_em is not None and (agora - _ultima_mencao_em).total_seconds() < _LIMIAR_NOVA_SESSAO_SEGUNDOS:
            if _intervencoes_desde_nova_sessao >= _MAX_INTERVENCOES_SESSAO:
                return None

        for dias_atras in range(_LOOKBACK_DIAS, -1, -1):
            dia = hoje - timedelta(days=dias_atras)
            dia_iso = dia.isoformat()
            pendentes = [
                s for s in db.listar_status_do_dia(dia_iso)
                if s["status"] == "pendente" and _pode_perguntar_de_novo(s, agora)
            ]
            if not pendentes:
                continue

            itens = [i for i in (_ITENS_POR_ID.get(s["item_id"]) for s in pendentes) if i is not None]
            if not itens:
                continue

            texto = _compor_pergunta(itens, dia, hoje)

            global _pendencia_aberta
            _pendencia_aberta = _PendenciaAberta(data=dia_iso, item_ids=[i.id for i in itens])
            for item in itens:
                db.marcar_pergunta_feita(dia_iso, item.id, agora.isoformat())
            _registrar_mencao(agora)
            return texto

        return None
    except Exception:
        return None


# ── Camada 1: "isso aconteceu?" (linguagem natural, sem LLM) ─────────

_CONFIRMA_TUDO = re.compile(r"\b(sim|foi normal|pode registrar)\b|(?<!n[ãa]o )\bfui\b", re.IGNORECASE)
# "não" sozinho precisa contar como negação completa, igual "sim" sozinho já
# conta como confirmação completa (_CONFIRMA_TUDO acima) — sem isso, um
# "não" seco não batia em nada aqui, caía no chat genérico e o modelo
# inventava uma resposta sem relação nenhuma com a pergunta (achado ao
# vivo: pergunta sobre ônibus perdido, resposta "não", e o Ollama devolveu
# um parágrafo sobre o processador do PlayStation 2).
_NEGA_TUDO = re.compile(
    r"\b(n[ãa]o fui|faltei|n[ãa]o teve aula|n[ãa]o tive aula|cancelaram|"
    r"fiquei em casa|home office|feriado|n[ãa]o)\b",
    re.IGNORECASE,
)


def _pred_onibus_volta(item: ItemRotina) -> bool:
    return item.tipo == "onibus" and item.direcao == "volta"


def _pred_metro_ida(item: ItemRotina) -> bool:
    return item.tipo == "metro" and item.direcao == "ida"


def _pred_volta(item: ItemRotina) -> bool:
    return item.direcao == "volta"


def _pred_qualquer_direcao(item: ItemRotina) -> bool:
    return item.direcao in ("ida", "volta")


def _pred_transporte(item: ItemRotina) -> bool:
    return item.tipo in ("metro", "onibus")


# Checados em ordem — mais específico primeiro. "peguei outro
# ônibus"/"usei outro cartão" só se aplica a pernas de transporte
# (metrô/ônibus), nunca à escola/curso em si, mesmo que estejam no
# mesmo grupo de pergunta.
_EXCECOES_DIRECIONAIS: list[tuple[re.Pattern, Callable[[ItemRotina], bool]]] = [
    (re.compile(r"\bpai me busc|\bm[ãa]e me busc", re.IGNORECASE), _pred_onibus_volta),
    (re.compile(r"\bpai me lev|\bm[ãa]e me lev", re.IGNORECASE), _pred_metro_ida),
    (re.compile(r"\bvoltei de carro\b", re.IGNORECASE), _pred_volta),
    (re.compile(r"\bfui de carro\b", re.IGNORECASE), _pred_qualquer_direcao),
    (re.compile(r"peguei outro (?:[oô]nibus)|usei outro cart[ãa]o", re.IGNORECASE), _pred_transporte),
]

_PERMANENTE_PATTERN = re.compile(
    r"\b(agora toda|agora todo|sempre|de agora em diante|a partir de agora)\b", re.IGNORECASE
)

_VALOR_SIMPLES = re.compile(r"(\d+(?:[.,]\d{1,2})?)")


# Resposta de verdade a "foi tudo normal?" é curta ("não fui, meu pai me
# buscou"). Visto ao vivo (2026-10-04): 60+ palavras de conversa de fundo
# captadas pela escuta contínua continham "eu acho que não" e marcaram um
# transporte como não ocorrido, com a conversa inteira de observação.
MAX_PALAVRAS_RESPOSTA = 20


def tem_pendencia_aberta() -> bool:
    """Tem pergunta da rotina esperando resposta (o widget usa pra deixar
    responder sem repetir "Sofos")."""
    return _pendencia_aberta is not None


def eh_resposta_a_pendencia(texto: str) -> bool:
    """True só se existir pendência aberta E o texto bater num padrão
    reconhecido — nunca engole uma mensagem só porque existe pendência
    aberta; texto não reconhecido segue pro fluxo normal, intocado."""
    try:
        if _pendencia_aberta is None:
            return False
        if len(texto.split()) > MAX_PALAVRAS_RESPOSTA:
            return False
        if _pendencia_aberta.aguardando_valor_de is not None:
            return bool(_VALOR_SIMPLES.search(texto))
        return bool(
            _CONFIRMA_TUDO.search(texto)
            or _NEGA_TUDO.search(texto)
            or any(padrao.search(texto) for padrao, _pred in _EXCECOES_DIRECIONAIS)
        )
    except Exception:
        return False


def _mensagem_nao_ocorreu(itens: list[ItemRotina]) -> str:
    if len(itens) == 1:
        return f"Entendido, marquei {itens[0].descricao} como não ocorrido hoje."
    nomes = ", ".join(i.descricao for i in itens)
    return f"Entendido, marquei {nomes} como não ocorridos hoje."


def _mensagem_resolucao_parcial(resolvidos: list[ItemRotina], restantes: list[ItemRotina]) -> str:
    nomes_resolvidos = ", ".join(i.descricao for i in resolvidos)
    nomes_restantes = ", ".join(i.descricao for i in restantes)
    return f"Entendido sobre {nomes_resolvidos}. E o {nomes_restantes}, aconteceu normalmente?"


def _talvez_sugerir_mudanca_permanente(texto: str, item: ItemRotina, weekday: int) -> str | None:
    """"Agora toda quarta meu pai me busca" — diferente de uma exceção
    pontual (só vale pra hoje), isso muda a rotina padrão. Só confirma
    via Permission Manager, nunca aplica direto."""
    if not _PERMANENTE_PATTERN.search(texto):
        return None
    dia_nome = _DIAS_SEMANA[weekday]

    def _callback() -> str:
        db.criar_excecao_permanente(weekday, item.id, _agora_iso())
        return f"Pronto, não vou mais esperar {item.descricao} às {dia_nome}s."

    try:
        return permissions.executar(
            "rotina.alterar_excecao_permanente",
            f"parar de esperar {item.descricao} toda {dia_nome}",
            _callback,
        )
    except permissions.PrecisaConfirmacao as exc:
        return exc.mensagem


def _sugerir_registro(itens: list[ItemRotina], data: str) -> str:
    """Camada 2 — nunca registra sozinho, sempre passa por
    permissions.executar (Nivel.CONFIRMAR). Itens sem valor_esperado
    (não deveria acontecer hoje, já que escola/metrô/ônibus/curso têm
    valor cadastrado, mas fica como rede de segurança) entram numa
    pergunta separada pedindo o valor antes de sugerir registrar."""
    com_valor = [i for i in itens if i.valor_esperado is not None]
    sem_valor = [i for i in itens if i.valor_esperado is None]

    partes: list[str] = []

    if com_valor:
        def _callback() -> str:
            resultados = [
                financas.registrar_gasto_estruturado(
                    i.valor_esperado, i.descricao, i.categoria_esperada,
                    i.forma_pagamento_esperada or "top", data,
                )
                for i in com_valor
            ]
            for i in com_valor:
                db.marcar_status(data, i.id, "registrado", _agora_iso())
            return " ".join(resultados)

        if len(com_valor) == 1:
            valor_fmt = f"{com_valor[0].valor_esperado:.2f}".replace(".", ",")
            detalhe = f"registrar R$ {valor_fmt} de {com_valor[0].descricao}"
        else:
            total_fmt = f"{sum(i.valor_esperado for i in com_valor):.2f}".replace(".", ",")
            nomes = ", ".join(i.descricao for i in com_valor)
            detalhe = f"registrar {nomes} (R$ {total_fmt} no total)"

        try:
            partes.append(permissions.executar("financas.registrar_gasto_rotina", detalhe, _callback))
        except permissions.PrecisaConfirmacao as exc:
            partes.append(exc.mensagem)

    if sem_valor:
        global _pendencia_aberta
        item = sem_valor[0]
        _pendencia_aberta = _PendenciaAberta(
            data=data, item_ids=[i.id for i in sem_valor], aguardando_valor_de=item.id
        )
        partes.append(f"Quanto foi o {item.descricao}?")

    return " ".join(partes)


def _processar_valor_informado(texto: str) -> str | None:
    global _pendencia_aberta
    if _pendencia_aberta is None or _pendencia_aberta.aguardando_valor_de is None:
        return None
    m = _VALOR_SIMPLES.search(texto)
    if not m:
        return None
    valor = float(m.group(1).replace(",", "."))
    item = _ITENS_POR_ID.get(_pendencia_aberta.aguardando_valor_de)
    data = _pendencia_aberta.data
    restantes = [iid for iid in _pendencia_aberta.item_ids if iid != _pendencia_aberta.aguardando_valor_de]
    _pendencia_aberta = _PendenciaAberta(data=data, item_ids=restantes) if restantes else None
    if item is None:
        return None

    def _callback() -> str:
        resultado = financas.registrar_gasto_estruturado(
            valor, item.descricao, item.categoria_esperada, item.forma_pagamento_esperada or "top", data,
        )
        db.marcar_status(data, item.id, "registrado", _agora_iso())
        return resultado

    valor_fmt = f"{valor:.2f}".replace(".", ",")
    try:
        return permissions.executar(
            "financas.registrar_gasto_rotina", f"registrar R$ {valor_fmt} de {item.descricao}", _callback,
        )
    except permissions.PrecisaConfirmacao as exc:
        return exc.mensagem


def processar_resposta_pendencia(texto: str) -> str | None:
    """Resolve a pendência aberta com base numa resposta em linguagem
    natural. None se não houver pendência aberta ou o texto não bater em
    nada reconhecido (a mensagem, nesse caso, nunca é considerada
    'consumida' — quem chama deve deixá-la seguir pro fluxo normal)."""
    global _pendencia_aberta
    try:
        if _pendencia_aberta is None:
            return None

        if _pendencia_aberta.aguardando_valor_de is not None:
            return _processar_valor_informado(texto)

        data = _pendencia_aberta.data
        weekday = datetime.fromisoformat(data).weekday()
        itens = [i for i in (_ITENS_POR_ID.get(iid) for iid in _pendencia_aberta.item_ids) if i is not None]
        if not itens:
            _pendencia_aberta = None
            return None

        for padrao, predicado in _EXCECOES_DIRECIONAIS:
            if not padrao.search(texto):
                continue
            alvo = [i for i in itens if predicado(i)] or itens  # item único sem direção: aplica a ele mesmo
            for item in alvo:
                db.marcar_status(data, item.id, "nao_ocorreu", _agora_iso(), observacao=texto.strip())
            restantes = [i for i in itens if i not in alvo]

            resposta = _mensagem_resolucao_parcial(alvo, restantes) if restantes else _mensagem_nao_ocorreu(alvo)
            mudanca_permanente = _talvez_sugerir_mudanca_permanente(texto, alvo[0], weekday)

            _pendencia_aberta = _PendenciaAberta(data=data, item_ids=[i.id for i in restantes]) if restantes else None
            return f"{resposta} {mudanca_permanente}" if mudanca_permanente else resposta

        if _NEGA_TUDO.search(texto):
            for item in itens:
                db.marcar_status(data, item.id, "nao_ocorreu", _agora_iso(), observacao=texto.strip())
            _pendencia_aberta = None
            return _mensagem_nao_ocorreu(itens)

        if _CONFIRMA_TUDO.search(texto):
            for item in itens:
                db.marcar_status(data, item.id, "confirmado", _agora_iso())
            _pendencia_aberta = None
            return _sugerir_registro(itens, data)

        return None
    except Exception:
        return None
