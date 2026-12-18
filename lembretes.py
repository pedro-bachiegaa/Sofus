"""Lembretes com horário ("lembra às 15h de ligar pro dentista").

Detecção e extração de data/hora 100% determinísticas (regex), mesmo
motivo do downloads.py — um modelo pequeno rodando local é ruim de
propósito em aritmética de data ("amanhã" vs hoje, que dia é sexta que
vem), e aqui não sobra ambiguidade real pra justificar passar por ele.

Avisa de três jeitos, cada um conferido a cada minuto:
  - Desktop: toast do Windows, na hora exata do lembrete (thread de fundo
    em widget.py, ver lembretes_checar_e_notificar).
  - Web Push: notificação de verdade no celular (push.py), mesmo com o
    app fechado — na hora do lembrete (dá pra adiantar com
    LEMBRETE_ANTECEDENCIA_PUSH_MINUTOS em config.py). Exige o celular ter
    aceitado notificações uma vez no /mobile.
    Roda no relógio do servidor sempre ligado (relogio.py), não no widget.
  - Celular (banner): aparece no /mobile toda vez que abrir, futuros e
    vencidos juntos, até confirmar (ver db.listar_lembretes_pendentes) —
    complementa o push pra quando você tiver desativado notificação ou
    ainda não aceitou no aparelho.
"""

import re
import unicodedata
from datetime import datetime, timedelta

from config import LEMBRETE_ANTECEDENCIA_PUSH_MINUTOS
from db import (
    apagar_lembrete,
    atualizar_lembrete,
    criar_lembrete,
    listar_lembretes_pendentes,
    listar_lembretes_pendentes_desktop,
    listar_lembretes_pendentes_push,
    marcar_notificado_desktop,
    marcar_push_notificado,
)
from push import enviar_push

DIAS_SEMANA = {
    "domingo": 6,
    "segunda": 0,
    "segunda-feira": 0,
    "terca": 1,
    "terça": 1,
    "terca-feira": 1,
    "terça-feira": 1,
    "quarta": 2,
    "quarta-feira": 2,
    "quinta": 3,
    "quinta-feira": 3,
    "sexta": 4,
    "sexta-feira": 4,
    "sabado": 5,
    "sábado": 5,
}

_VERBO_LEMBRAR = re.compile(r"\b(me\s+)?lembr\w*\b", re.IGNORECASE)
# "a" opcional e número por extenso aceito além de dígito — visto ao vivo
# por voz (ditado, não digitado): "daqui um minuto" (sem o "a", número
# escrito por extenso) não batia aqui e caía sem gatilho nenhum pro
# Ollama, que inventava uma resposta em vez de criar o lembrete de
# verdade. Só os números pequenos mais comuns num pedido desses (1-10) —
# ninguém fala "daqui trinta e sete minutos" por extenso na prática.
_NUMEROS_POR_EXTENSO = {
    "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "três": 3, "quatro": 4,
    "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9, "dez": 10,
}
_DAQUI_A = re.compile(
    r"\bdaqui\s+(?:a\s+)?(\d+|um|uma|dois|duas|tr[êe]s|quatro|cinco|seis|sete|oito|nove|dez)"
    r"\s*(minuto|min|hora|dia)s?\b",
    re.IGNORECASE,
)
# "a\s?manh[ãa]" (não só "amanh[ãa]") de propósito — visto ao vivo (por
# voz, mais de uma vez) o Whisper transcrevendo "amanhã" como duas
# palavras separadas, "a manhã" — sem essa tolerância o pedido perdia a
# data e virava lixo silenciosamente. Continua exigindo o "a" na frente
# (não casa "manhã" sozinho) pra não colidir com o uso comum da palavra
# como período do dia (ver _PERIODO_DIA logo abaixo, ex: "lembra manhã
# de ligar" nunca teve esse sentido de qualquer forma, mas ainda assim).
_DEPOIS_DE_AMANHA = re.compile(r"\bdepois\s+de\s+(?:a\s?)?manh[ãa]\b", re.IGNORECASE)
_AMANHA = re.compile(r"\ba\s?manh[ãa]\b", re.IGNORECASE)
_HOJE = re.compile(r"\bhoje\b", re.IGNORECASE)
_DIA_SEMANA = re.compile(
    r"\b(domingo|segunda(?:-feira)?|ter[çc]a(?:-feira)?|quarta(?:-feira)?|"
    r"quinta(?:-feira)?|sexta(?:-feira)?|s[áa]bado)\b",
    re.IGNORECASE,
)
# Fallback quando não tem hora exata — "lembra segunda de manhã" sem "às Xh"
_PERIODO_DIA = re.compile(r"\b(?:de\s+|[àa]\s+)?(manh[ãa]|tarde|noite)\b", re.IGNORECASE)
_HORA_POR_PERIODO = {"manha": 9, "manhã": 9, "tarde": 15, "noite": 20}
# "às 15h", "as 15:30", "15h", "15:30h" — a hora sozinha só conta como
# marcador de horário quando tem "às/as" na frente OU o "h" depois, pra não
# confundir com qualquer número solto na frase ("liga pro 15589...").
_HORA = re.compile(r"\b(?:[àa]s\s*)?(\d{1,2})(?:[:h](\d{2}))?h?\b(?=\s|$)", re.IGNORECASE)
_HORA_EXIGE_MARCADOR = re.compile(r"\b[àa]s\s*\d{1,2}|\b\d{1,2}[:h]\d{2}|\b\d{1,2}h\b", re.IGNORECASE)
# Com marcador, o horário é o número MARCADO, não o primeiro da frase —
# visto ao vivo (2026-10-04): "...comprar pão e (espera uns 2 segundos)
# leite amanhã às 8" virou lembrete às 02:00. "pagar 2 contas amanhã às 8"
# teria o mesmo problema. Ordem: "14:30"/"15h" (inconfundível), "às N" com
# acento, "as N" sem acento ("levar as 3 caixas" — "as" ali é artigo, por
# isso perde do acentuado), e só então um número solto.
# "(?:\s*horas?|h)?": "às 14 horas de pegar a roupa" deixava "horas" no
# título ("horas de pegar a roupa") — o "horas" sai junto com o número.
# O "às" opcional na frente sai junto — senão "às 14 horas" deixava "às" no título.
_HORA_COM_FORMATO = re.compile(r"(?:\b[àa]s\s*)?\b(\d{1,2})(?:[:h](\d{2})|h|\s*horas?)(?=\s|$|[.,!?])", re.IGNORECASE)
_HORA_COM_AS_ACENTO = re.compile(r"\bàs\s*(\d{1,2})(?:[:h](\d{2}))?(?:\s*horas?|h)?(?=\s|$|[.,!?])", re.IGNORECASE)
_HORA_COM_AS = re.compile(r"\bas\s*(\d{1,2})(?:[:h](\d{2}))?(?:\s*horas?|h)?(?=\s|$|[.,!?])", re.IGNORECASE)

# Conectores soltos no início do texto restante depois de tirar o verbo e
# a expressão de data/hora — "lembra às 15h DE ligar" só deixa "ligar" se
# tirar esse "de" também.
_CONECTOR_INICIAL = re.compile(r"^\s*(de|que|pra|para|sobre)\s+", re.IGNORECASE)
# Mesmo problema quando a data/hora vem no FIM: "ler spy family PARA as
# 18:18", "comprar pão ATÉ as 17h" — tirar o horário deixava o conector
# pendurado no final do título.
_CONECTOR_FINAL = re.compile(r"\s+(pra|para|at[ée])\s*$", re.IGNORECASE)


def _proxima_ocorrencia_dia_semana(base: datetime, dia_semana_alvo: int) -> datetime:
    # dias_ate pode dar 0 (hoje é o dia da semana pedido) — nesse caso
    # ainda não dá pra saber se "sexta às 18h" dito numa sexta de manhã é
    # hoje ou semana que vem sem saber a hora ainda, então deixa hoje como
    # candidato válido aqui; quem chama empurra 7 dias se, com a hora já
    # somada, o resultado cair no passado (ver interpretar_pedido).
    dias_ate = (dia_semana_alvo - base.weekday()) % 7
    return base + timedelta(days=dias_ate)


def resolver_referencia_de_dia(texto: str, agora: datetime | None = None):
    """Acha uma referência de dia solta no texto (hoje/amanhã/depois de
    amanhã/dia da semana) — devolve (data, texto sem essa referência) ou
    None se não achar nenhuma. Extraído separado de interpretar_pedido
    (que é especificamente sobre CRIAR lembrete, com sua própria lógica de
    "empurra 7 dias se já passou" ligada ao horário) pra dar pra reusar em
    consultas que só precisam da DATA, tipo agenda.py perguntando "que
    horas é meu compromisso segunda" — sem duplicar/arriscar mexer na
    lógica de lembretes já testada."""
    agora = agora or datetime.now()

    m = _DEPOIS_DE_AMANHA.search(texto)
    if m:
        return (agora + timedelta(days=2)).date(), _remover_trecho(texto, m)

    m = _AMANHA.search(texto)
    if m:
        return (agora + timedelta(days=1)).date(), _remover_trecho(texto, m)

    m = _DIA_SEMANA.search(texto)
    if m:
        alvo = DIAS_SEMANA[m.group(1).lower()]
        data = _proxima_ocorrencia_dia_semana(agora, alvo).date()
        return data, _remover_trecho(texto, m)

    m = _HOJE.search(texto)
    if m:
        return agora.date(), _remover_trecho(texto, m)

    return None


def _remover_trecho(texto: str, match: re.Match) -> str:
    return (texto[: match.start()] + " " + texto[match.end() :]).strip()


def interpretar_pedido(texto: str, agora: datetime | None = None):
    """Tenta extrair (quando: datetime, conteudo: str) de um pedido de
    lembrete em português natural. Devolve None se não achar nenhum
    marcador de data/hora reconhecido (nesse caso, não é um pedido de
    lembrete com horário — pode ser "lembra que" de memória comum, por
    exemplo, que segue pro fluxo normal)."""
    agora = agora or datetime.now()
    restante = texto

    m = _DAQUI_A.search(restante)
    if m:
        bruto = m.group(1).lower()
        quantidade = int(bruto) if bruto.isdigit() else _NUMEROS_POR_EXTENSO[bruto]
        unidade = m.group(2).lower()
        if unidade.startswith("min"):
            delta = timedelta(minutes=quantidade)
        elif unidade.startswith("hora"):
            delta = timedelta(hours=quantidade)
        else:
            delta = timedelta(days=quantidade)
        quando = agora + delta
        restante = _remover_trecho(restante, m)
        conteudo = _limpar_conteudo(restante)
        return (quando, conteudo) if conteudo else None

    base_data = None
    veio_de_dia_semana = False

    m = _DEPOIS_DE_AMANHA.search(restante)
    if m:
        base_data = (agora + timedelta(days=2)).date()
        restante = _remover_trecho(restante, m)
    else:
        m = _AMANHA.search(restante)
        if m:
            base_data = (agora + timedelta(days=1)).date()
            restante = _remover_trecho(restante, m)
        else:
            m = _DIA_SEMANA.search(restante)
            if m:
                alvo = DIAS_SEMANA[m.group(1).lower()]
                base_data = _proxima_ocorrencia_dia_semana(agora, alvo).date()
                veio_de_dia_semana = True
                restante = _remover_trecho(restante, m)
            else:
                m = _HOJE.search(restante)
                if m:
                    base_data = agora.date()
                    restante = _remover_trecho(restante, m)

    hora, minuto = None, 0
    if _HORA_EXIGE_MARCADOR.search(restante):
        m = (
            _HORA_COM_FORMATO.search(restante)
            or _HORA_COM_AS_ACENTO.search(restante)
            or _HORA_COM_AS.search(restante)
            or _HORA.search(restante)
        )
        if m:
            hora = int(m.group(1))
            minuto = int(m.group(2)) if m.group(2) else 0
            restante = _remover_trecho(restante, m)
    if hora is None:
        m = _PERIODO_DIA.search(restante)
        if m:
            hora = _HORA_POR_PERIODO[m.group(1).lower()]
            restante = _remover_trecho(restante, m)

    if base_data is None and hora is None:
        return None  # nenhum sinal de data/hora — não é um pedido de lembrete com horário

    if hora is None:
        hora = 9  # data sem hora explícita ("lembra amanhã de X") — padrão 9h

    if base_data is None:
        quando = agora.replace(hour=hora, minute=minuto, second=0, microsecond=0)
        if quando <= agora:
            quando += timedelta(days=1)  # já passou hoje — assume amanhã
    else:
        quando = datetime.combine(base_data, datetime.min.time()).replace(hour=hora, minute=minuto)
        # "sexta às 18h" dito numa sexta de manhã é hoje mesmo; só empurra
        # 7 dias se, com a hora somada, já tiver passado (dito numa sexta
        # à noite, aí sim é semana que vem).
        if veio_de_dia_semana and quando <= agora:
            quando += timedelta(days=7)

    conteudo = _limpar_conteudo(restante)
    return (quando, conteudo) if conteudo else None


def _limpar_conteudo(restante: str) -> str:
    # lstrip da pontuação antes do conector: "daqui a 2 minutos: testar
    # relógio" sobrava como ": testar relógio".
    sem_verbo = _VERBO_LEMBRAR.sub("", restante, count=1).strip().lstrip(":,-– ")
    sem_conector = _CONECTOR_INICIAL.sub("", sem_verbo).strip()
    sem_conector = _CONECTOR_FINAL.sub("", sem_conector)
    return re.sub(r"\s{2,}", " ", sem_conector).strip(" .,:")


def eh_pedido_de_lembrete(texto: str) -> bool:
    if not _VERBO_LEMBRAR.search(texto):
        return False
    return interpretar_pedido(texto) is not None


# "lembrete(s)" aqui é SUBSTANTIVO ("ver meus lembretes"), não o verbo
# "lembrar" que eh_pedido_de_lembrete detecta — os dois padrões não se
# confundem: um pedido de criar tem verbo + horário, um pedido de listar
# tem o substantivo + um verbo de consulta, sem nenhum marcador de
# data/hora novo (interpretar_pedido não entra em jogo aqui).
_SUBSTANTIVO_LEMBRETE = re.compile(r"\blembretes?\b", re.IGNORECASE)
_VERBO_CONSULTA = re.compile(r"\b(ver|ve|mostr\w*|quais?|list\w*|tenho|que)\b", re.IGNORECASE)


def eh_pedido_de_listar_lembretes(texto: str) -> bool:
    return bool(_SUBSTANTIVO_LEMBRETE.search(texto)) and bool(_VERBO_CONSULTA.search(texto))


def _formatar_quando(quando: datetime) -> str:
    hoje = datetime.now().date()
    hora_str = quando.strftime("%H:%M")
    if quando.date() == hoje:
        return f"hoje às {hora_str}"
    if quando.date() == hoje + timedelta(days=1):
        return f"amanhã às {hora_str}"
    dias = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]
    return f"{dias[quando.weekday()]} ({quando.strftime('%d/%m')}) às {hora_str}"


def resolver_lembrete(texto: str) -> str:
    """Chamado depois que eh_pedido_de_lembrete já confirmou que dá pra
    extrair data/hora — cria o lembrete e devolve a frase de confirmação
    (widget.py mostra e fala essa string, mesmo formato de
    resolver_download)."""
    resultado = interpretar_pedido(texto)
    if resultado is None:
        return "Entendi que é um lembrete, mas não consegui identificar o horário — tenta de novo dizendo um horário claro, tipo 'lembra às 15h de...' ou 'lembra amanhã de...'."

    quando, conteudo = resultado
    criar_lembrete(conteudo, quando.isoformat())
    return f"Beleza, vou te lembrar {_formatar_quando(quando)} de {conteudo}."


def resolver_listar_lembretes() -> str:
    """Resposta pra "ver meus lembretes"/"quais lembretes eu tenho" —
    direto do banco, sem passar pelo Ollama (senão ele inventa uma
    resposta plausível sem saber de verdade, como testado ao vivo: disse
    "nenhum lembrete registrado" quando na verdade tinha um marcado)."""
    pendentes = listar_lembretes_pendentes()
    if not pendentes:
        return "Você não tem nenhum lembrete pendente."

    itens = [f"{_formatar_quando(datetime.fromisoformat(l['quando']))}: {l['texto']}" for l in pendentes]
    if len(itens) == 1:
        return f"Você tem 1 lembrete — {itens[0]}."
    return f"Você tem {len(itens)} lembretes: " + "; ".join(itens) + "."


# ── Ferramentas pro chat livre (Groq, ver tools_registry.py) ────────────
# Visto ao vivo (2026-10-04): quando a frase não batia nas regras daqui
# ("criar um embrete" — Whisper —, ou só "amanhã às 14 horas de pegar a
# roupa"), o pedido ia pro Groq, que não tinha como criar lembrete e
# ensinava a usar o Calendário do Windows. Mesmo princípio do resto do
# arquivo: o modelo só entende o pedido e repassa o trecho em português; a
# DATA é sempre calculada aqui (interpretar_pedido), nunca pelo modelo.

CRIAR_LEMBRETE_TOOL = {
    "type": "function",
    "function": {
        "name": "criar_lembrete",
        "description": (
            "Cria um lembrete no Sofos (avisa no PC e no celular na hora). Use sempre "
            "que o usuário pedir pra lembrar/avisar de algo num dia ou horário — "
            "nunca ensine a usar o Calendário do Windows ou outro programa."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "pedido": {
                    "type": "string",
                    "description": "Quando e o quê, em português, do jeito que o usuário falou. Ex: 'amanhã às 14h pegar a roupa na tia Lúcia', 'daqui a 30 minutos tirar o bolo'.",
                },
            },
            "required": ["pedido"],
        },
    },
}

LISTAR_LEMBRETES_TOOL = {
    "type": "function",
    "function": {
        "name": "listar_lembretes",
        "description": "Lista os lembretes pendentes do usuário, com dia e horário.",
        "parameters": {"type": "object", "properties": {}},
    },
}

ALTERAR_LEMBRETE_TOOL = {
    "type": "function",
    "function": {
        "name": "alterar_lembrete",
        "description": (
            "Muda o horário e/ou o texto de um lembrete que já existe (mudar, adiar, "
            "antecipar, trocar a hora ou o dia)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "qual": {"type": "string", "description": "Palavras do lembrete atual pra achar ele. Ex: 'ração', 'roupa tia Lúcia'."},
                "novo_quando": {
                    "type": "string",
                    "description": "Novo dia/horário em português, se for mudar. Ex: 'às 16h', 'amanhã às 10h', 'sexta', 'daqui a 1 hora'.",
                },
                "novo_texto": {"type": "string", "description": "Novo texto do lembrete, se for mudar."},
            },
            "required": ["qual"],
        },
    },
}

APAGAR_LEMBRETE_TOOL = {
    "type": "function",
    "function": {
        "name": "apagar_lembrete",
        "description": "Apaga/cancela um lembrete que já existe.",
        "parameters": {
            "type": "object",
            "properties": {
                "qual": {"type": "string", "description": "Palavras do lembrete pra achar ele. Ex: 'ração'."},
            },
            "required": ["qual"],
        },
    },
}


def criar_lembrete_por_pedido(pedido: str) -> str:
    resultado = interpretar_pedido(pedido)
    if resultado is None:
        return "Pra criar o lembrete preciso saber quando — me diz o dia e/ou o horário."
    quando, conteudo = resultado
    criar_lembrete(conteudo, quando.isoformat())
    return f"Beleza, vou te lembrar {_formatar_quando(quando)} de {conteudo}."


def _sem_acento(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto.lower()) if not unicodedata.combining(c))


def _achar_lembrete(qual: str):
    """(lembrete, None) se achou um só; (None, mensagem) se nenhum ou vários.
    Determinístico: conta quantas palavras de `qual` aparecem no texto de
    cada lembrete pendente — nunca deixa o modelo escolher um id."""
    pendentes = listar_lembretes_pendentes(limite=200)
    if not pendentes:
        return None, "Você não tem nenhum lembrete pendente."
    palavras = [p for p in re.findall(r"\w+", _sem_acento(qual)) if len(p) >= 3]
    pontos = []
    for l in pendentes:
        texto = _sem_acento(l["texto"])
        pontos.append((sum(p in texto for p in palavras), l))
    melhor = max(p for p, _ in pontos)
    if melhor == 0:
        return None, f"Não achei nenhum lembrete com \"{qual}\". " + resolver_listar_lembretes()
    candidatos = [l for p, l in pontos if p == melhor]
    if len(candidatos) > 1:
        opcoes = "; ".join(f"{_formatar_quando(datetime.fromisoformat(l['quando']))}: {l['texto']}" for l in candidatos)
        return None, f"Achei mais de um lembrete com \"{qual}\" — qual deles? {opcoes}."
    return candidatos[0], None


def _novo_horario(novo_quando: str, atual: datetime, agora: datetime) -> datetime | None:
    """Novo datetime a partir de um trecho em português. Só a hora ("às
    16h") mantém o DIA do lembrete; só o dia ("sexta") mantém a HORA dele."""
    # "aviso": interpretar_pedido exige um conteúdo (e "lembrete" não serve —
    # ele tira o verbo lembrar do texto e sobraria vazio).
    lido = interpretar_pedido(f"{novo_quando} aviso", agora)
    if lido is None:
        return None
    quando, _ = lido
    if _DAQUI_A.search(novo_quando):
        return quando
    tem_dia = any(p.search(novo_quando) for p in (_DEPOIS_DE_AMANHA, _AMANHA, _DIA_SEMANA, _HOJE))
    tem_hora = bool(_HORA_EXIGE_MARCADOR.search(novo_quando) or _PERIODO_DIA.search(novo_quando))
    if tem_dia and not tem_hora:
        return datetime.combine(quando.date(), atual.time())
    if tem_hora and not tem_dia:
        novo = datetime.combine(atual.date(), quando.time())
        return novo if novo > agora else quando  # o dia do lembrete já passou: vale a próxima ocorrência
    return quando


def alterar_lembrete_por_pedido(qual: str, novo_quando: str = "", novo_texto: str = "") -> str:
    lembrete, problema = _achar_lembrete(qual)
    if problema:
        return problema
    if not (novo_quando or novo_texto):
        return "O que você quer mudar nesse lembrete — o horário ou o texto?"
    atual = datetime.fromisoformat(lembrete["quando"])
    quando = None
    if novo_quando:
        quando = _novo_horario(novo_quando, atual, datetime.now())
        if quando is None:
            return f"Não entendi o novo horário \"{novo_quando}\" — fala tipo 'às 16h', 'amanhã às 10h' ou 'sexta'."
    texto = novo_texto.strip() or None
    atualizar_lembrete(lembrete["id"], texto=texto, quando_iso=quando.isoformat() if quando else None)
    final_texto = texto or lembrete["texto"]
    final_quando = quando or atual
    return f"Pronto, o lembrete de {final_texto} agora é {_formatar_quando(final_quando)}."


def apagar_lembrete_por_pedido(qual: str) -> str:
    lembrete, problema = _achar_lembrete(qual)
    if problema:
        return problema
    apagar_lembrete(lembrete["id"])
    return f"Apaguei o lembrete de {lembrete['texto']} ({_formatar_quando(datetime.fromisoformat(lembrete['quando']))})."


def listar_lembretes_de_hoje() -> list[str]:
    """Usado pelo resumo.py (resumo do dia) — só os de hoje, formatados
    como "HH:MM: texto", já que quem chama monta a frase inteira."""
    hoje = datetime.now().date()
    itens = []
    for l in listar_lembretes_pendentes(limite=50):
        quando = datetime.fromisoformat(l["quando"])
        if quando.date() == hoje:
            itens.append(f"{quando.strftime('%H:%M')}: {l['texto']}")
    return itens


def lembretes_checar_e_notificar(entregar=lambda chave, aviso: aviso()) -> int:
    """Chamado periodicamente (thread de fundo em widget.py) — dispara um
    toast do Windows pra cada lembrete vencido ainda não notificado e
    devolve quantos foram (o widget mostra o mascote em alerta). O push
    pro celular é do servidor (lembretes_checar_push)."""
    vencidos = listar_lembretes_pendentes_desktop(datetime.now().isoformat())
    for lembrete in vencidos:
        entregar(f"lembrete:{lembrete['id']}", lambda t=lembrete["texto"]: _notificar_desktop(t))
        marcar_notificado_desktop(lembrete["id"])
    return len(vencidos)


def lembretes_checar_push() -> None:
    """Manda um Web Push pro celular pra cada lembrete que já entrou na
    janela de antecedência (ver LEMBRETE_ANTECEDENCIA_PUSH_MINUTOS).
    Chamado pelo relógio do servidor (relogio.py), não pelo widget."""
    agora = datetime.now()
    for lembrete in listar_lembretes_pendentes_push():
        quando = datetime.fromisoformat(lembrete["quando"])
        gatilho = quando - timedelta(minutes=LEMBRETE_ANTECEDENCIA_PUSH_MINUTOS)
        if gatilho <= agora:
            _notificar_push(lembrete["texto"], quando, agora)
            marcar_push_notificado(lembrete["id"])


def _notificar_desktop(texto: str) -> None:
    try:
        from winotify import Notification

        toast = Notification(app_id="Sofos", title="Lembrete", msg=texto)
        toast.show()
    except Exception as exc:
        print(f"[lembretes] não consegui mostrar o toast do Windows: {exc}")


def _notificar_push(texto: str, quando: datetime, agora: datetime) -> None:
    if quando <= agora:
        corpo = texto  # já venceu quando o servidor conferiu (ex: ficou desligado) — sem "daqui a"
    else:
        corpo = f"{texto} — {_formatar_quando(quando)}"
    try:
        enviar_push("Lembrete", corpo)
    except Exception as exc:
        print(f"[lembretes] não consegui mandar o Web Push: {exc}")
