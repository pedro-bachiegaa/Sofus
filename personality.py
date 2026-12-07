"""Saudações e comentários variados/contextuais do Sofos — reutilizado
por widget.py (desktop) e llm_client.py (mobile/web), pra não duplicar
banco de frases nem lógica de seleção nas duas interfaces (mesma filosofia
de tarefas.py).

Tudo aqui é 100% determinístico e local — nunca chama Ollama, nunca faz
request externo, meta de <50ms por chamada. As frases em si vivem em
personality_data.py; este módulo só decide QUAL usar (horário, tempo desde
a última interação, dia da semana, sorteio de humor/curiosidade/frase
rara) e evita repetir a mesma frase — ou a mesma "vibe" — em sequência.

Persistência: só o timestamp da última interação precisa sobreviver entre
processos (widget.py e o servidor mobile rodam separados, só compartilham
sofos.db) — ver db.obter_ultima_interacao/marcar_interacao_agora, mesmo
padrão de resumo_diario. O histórico de frases/grupos recentes (anti-
repetição) fica só em memória, por processo: reiniciar "esquecer" as
últimas frases ditas é inofensivo, não vale a complexidade de compartilhar
isso entre processos."""

import os
import random
from collections import deque
from datetime import datetime, timedelta

import db
import personality_data as dados

# ── Configuração (todas opcionais — .env.example documenta, nenhuma
#    exigida de verdade, defaults seguros aqui mesmo) ──────────────────

_PERSONALIDADE_ATIVA = os.getenv("SOFOS_PERSONALIDADE", "true").lower() == "true"
_SAUDACAO_ATIVA = os.getenv("SOFOS_SAUDACAO", "true").lower() == "true"
_CHANCE_PIADA = float(os.getenv("SOFOS_CHANCE_PIADA", "0.05"))
_CHANCE_CURIOSIDADE = float(os.getenv("SOFOS_CHANCE_CURIOSIDADE", "0.08"))
_CHANCE_COMENTARIO = float(os.getenv("SOFOS_CHANCE_COMENTARIO", "0.20"))
_CHANCE_RARA = float(os.getenv("SOFOS_CHANCE_RARA", "0.02"))
# Frase de segunda/sexta-fds só entra às vezes — sempre soaria repetitivo
# e "roteirizado" (achado seguindo o próprio pedido do Pedro: "baixa
# frequência", "não quero frases bobas ou memes").
_CHANCE_DIA_SEMANA_ESPECIAL = 0.15

# < 90s: nada — é o que impede a saudação do boot e a resposta à primeira
# mensagem digo/falada logo em seguida de competirem pela vez de falar
# (registrar_interacao() no boot já marca "agora", então a mensagem
# seguinte cai naturalmente aqui).
_GAP_MINIMO_SEGUNDOS = 90
# Quanto tempo sem conversa até talvez_saudacao_de_retorno() achar que vale
# um "você voltou". Antes era o mesmo _GAP_MINIMO_SEGUNDOS acima, então
# qualquer pausa de 2 min entre duas perguntas ganhava um "De volta tão
# cedo?" na frente da resposta (visto em 13/10/2026: três seguidas em 10
# min) — contra o "baixa frequência" que o Pedro pediu.
_GAP_PARA_SAUDAR_SEGUNDOS = int(os.getenv("SOFOS_SAUDACAO_GAP_MINUTOS", "120")) * 60  # 2 h, escolha do Pedro
_GAP_RETORNO_RAPIDO_SEGUNDOS = 2 * 3600
_GAP_RETORNO_HORAS_SEGUNDOS = 24 * 3600

# Anti-repetição: só em memória, por processo (ver docstring do módulo).
# Guarda (categoria, grupo) das últimas escolhas de banco+subgrupo, e as
# últimas frases exatas — evita repetir a "vibe" antes de repetir a frase.
_HISTORICO_MAXLEN = 8
_historico_grupos: "deque[tuple[str, str]]" = deque(maxlen=_HISTORICO_MAXLEN)
_historico_frases: "deque[str]" = deque(maxlen=_HISTORICO_MAXLEN)


def _escolher_de_banco(categoria: str, banco: dict) -> str:
    """Escolhe uma frase de um banco agrupado por vibe (dict[str, list]),
    evitando repetir o GRUPO usado na chamada anterior dessa mesma
    categoria antes de evitar repetir a frase exata — é isso que impede
    "Bom dia. Sistemas online." seguido de "Bom dia. Sistemas
    operacionais." (grupos iguais, strings diferentes, mesma vibe).

    Só o ÚLTIMO grupo dessa categoria entra na exclusão (não os últimos 8
    do histórico inteiro) de propósito: bancos têm poucos grupos (3-4
    normalmente) — excluir todo o histórico esgotaria rápido demais e a
    exclusão viraria um no-op logo nas primeiras chamadas, deixando de
    proteger justamente o caso que importa (duas seguidas)."""
    ultimo_grupo = next((g for c, g in reversed(_historico_grupos) if c == categoria), None)
    candidatos_grupo = [g for g in banco if g != ultimo_grupo] or list(banco)
    grupo = random.choice(candidatos_grupo)

    frases = banco[grupo]
    candidatos_frase = [f for f in frases if f not in _historico_frases] or frases
    frase = random.choice(candidatos_frase)

    _historico_grupos.append((categoria, grupo))
    _historico_frases.append(frase)
    return frase


def _escolher_rara() -> str:
    candidatos = [f for f in dados.FRASES_RARAS if f not in _historico_frases] or dados.FRASES_RARAS
    frase = random.choice(candidatos)
    _historico_frases.append(frase)
    return frase


def _bucket_horario(horario: datetime) -> tuple[str, dict]:
    hora = horario.hour
    if 5 <= hora < 12:
        return "manha", dados.SAUDACOES_MANHA
    if 12 <= hora < 18:
        return "tarde", dados.SAUDACOES_TARDE
    if 18 <= hora < 24:
        return "noite", dados.SAUDACOES_NOITE
    return "madrugada", dados.SAUDACOES_MADRUGADA


def _bucket_retorno(gap_segundos: float) -> tuple[str, dict] | None:
    if gap_segundos < _GAP_MINIMO_SEGUNDOS:
        return None
    if gap_segundos < _GAP_RETORNO_RAPIDO_SEGUNDOS:
        return "retorno_rapido", dados.SAUDACOES_RETORNO_RAPIDO
    if gap_segundos < _GAP_RETORNO_HORAS_SEGUNDOS:
        return "retorno_horas", dados.SAUDACOES_RETORNO_HORAS
    return "retorno_longo", dados.SAUDACOES_RETORNO_LONGO


def _escolher_banco_base(horario: datetime, ultima_interacao: datetime | None) -> tuple[str, dict]:
    """Decide qual banco usar como saudação-base: se sabemos há quanto
    tempo foi a última conversa, isso manda (o "você voltou" tem
    prioridade sobre o "bom dia" genérico); senão, horário do dia — com
    uma chance pequena de usar a frase especial do dia da semana em vez
    do horário puro."""
    if ultima_interacao is not None:
        gap = (horario - ultima_interacao).total_seconds()
        bucket = _bucket_retorno(gap)
        if bucket:
            return bucket

    dia_semana = horario.weekday()  # 0 = segunda ... 6 = domingo
    if dia_semana == 0 and random.random() < _CHANCE_DIA_SEMANA_ESPECIAL:
        return "dia_semana", dados.SAUDACOES_SEGUNDA
    if dia_semana >= 4 and random.random() < _CHANCE_DIA_SEMANA_ESPECIAL:
        # Só as frases do dia de hoje — o banco inteiro dizia "Sábado" no domingo.
        dia = ("sexta", "sabado", "domingo")[dia_semana - 4]
        return "dia_semana", {dia: dados.SAUDACOES_SEXTA_FDS[dia]}

    return _bucket_horario(horario)


def _escolher_comentario() -> str:
    # Combina os dois bancos de comentário (neutro/engraçado) numa única
    # categoria de anti-repetição — são a mesma "camada" (comentário
    # extra sobre a base), só variando o tom.
    banco_combinado = {
        **{f"neutro_{grupo}": frases for grupo, frases in dados.COMENTARIOS_NEUTROS.items()},
        **{f"engracado_{grupo}": frases for grupo, frases in dados.COMENTARIOS_ENGRACADOS.items()},
    }
    return _escolher_de_banco("comentario", banco_combinado)


def _sortear_camada() -> str:
    """Sorteia se a saudação vira só a base, base + comentário,
    curiosidade, piada ou frase rara — pesos configuráveis via env (ver
    topo do arquivo). Checa a mais rara primeiro pra não deixar as
    chances "vazarem" umas nas outras."""
    r = random.random()
    if r < _CHANCE_RARA:
        return "rara"
    r -= _CHANCE_RARA
    if r < _CHANCE_PIADA:
        return "piada"
    r -= _CHANCE_PIADA
    if r < _CHANCE_CURIOSIDADE:
        return "curiosidade"
    r -= _CHANCE_CURIOSIDADE
    if r < _CHANCE_COMENTARIO:
        return "comentario"
    return "base"


def gerar_saudacao(
    *,
    horario: datetime | None = None,
    ultima_interacao: datetime | None = None,
    primeira_interacao_dia: bool = False,
) -> str:
    """Gera uma saudação/comentário — pura (sem I/O), <50ms, nunca chama
    Ollama. `primeira_interacao_dia=True` é usada pelo resumo diário
    (resumo.py): só a abertura, sem camada de humor/curiosidade por cima
    (o resumo já acrescenta clima/lembretes/agenda depois). Qualquer falha
    aqui dentro cai num "Olá." — nunca deve impedir o Sofos de falar
    alguma coisa."""
    try:
        if not _PERSONALIDADE_ATIVA:
            return "Olá."

        horario = horario or datetime.now()
        categoria, banco = _escolher_banco_base(horario, ultima_interacao)
        base = _escolher_de_banco(categoria, banco)

        if primeira_interacao_dia:
            return base

        camada = _sortear_camada()
        if camada == "rara":
            return _escolher_rara()
        if camada == "piada":
            return f"{base} {_escolher_de_banco('piada', dados.PIADAS_TECH)}"
        if camada == "curiosidade":
            return f"{base} {_escolher_de_banco('curiosidade', dados.CURIOSIDADES)}"
        if camada == "comentario":
            return f"{base} {_escolher_comentario()}"
        return base
    except Exception:
        return "Olá."


def registrar_interacao() -> None:
    """Marca 'agora' como última interação — chamado explicitamente pelo
    fluxo de boot/resumo (widget.py), que não passa por
    talvez_saudacao_de_retorno. Nunca propaga erro (banco fora do ar não
    pode travar o boot)."""
    try:
        db.marcar_interacao_agora(datetime.now().isoformat())
    except Exception:
        pass


def talvez_saudacao_de_retorno() -> str | None:
    """Única função deste módulo que toca o banco — widget.py e
    llm_client.py chamam só isso, sem calcular gap nem mexer em db.py
    diretamente. Lê a última interação registrada, decide se o intervalo
    justifica uma saudação (ver _GAP_PARA_SAUDAR_SEGUNDOS) e, se sim, já marca
    'agora' como nova última interação antes de devolver o texto. None
    quando não é a hora de saudar (conversa recente, saudação desativada,
    ou qualquer falha ao ler/gravar o banco — nunca deve travar quem
    chamou)."""
    if not _SAUDACAO_ATIVA:
        return None

    agora = datetime.now()
    try:
        anterior_iso = db.obter_ultima_interacao()
        db.marcar_interacao_agora(agora.isoformat())
    except Exception:
        return None

    if anterior_iso is None:
        # Nunca registramos uma interação antes (primeira mensagem de
        # sempre, tipicamente só acontece no lado mobile — o desktop já
        # registra isso no boot antes de qualquer mensagem chegar aqui).
        # Trata como "fazia tempo" em vez de ficar em silêncio.
        return gerar_saudacao(horario=agora, ultima_interacao=agora - timedelta(days=2))

    try:
        ultima = datetime.fromisoformat(anterior_iso)
    except ValueError:
        return gerar_saudacao(horario=agora, ultima_interacao=agora - timedelta(days=2))

    gap = (agora - ultima).total_seconds()
    if gap < max(_GAP_MINIMO_SEGUNDOS, _GAP_PARA_SAUDAR_SEGUNDOS):
        return None

    return gerar_saudacao(horario=agora, ultima_interacao=ultima)
