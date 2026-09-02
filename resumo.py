"""Resumo do dia, falado uma vez por dia quando o widget abre (ver
widget.py's pronto()) — junta lembretes de hoje, contas fixas vencendo
hoje (financas.py), saldo do VR e o próximo item da maratona MCU
(vingadores.py) numa fala só, em vez do Pedro ter que perguntar cada
coisa separada toda manhã.

"Uma vez por dia" é rastreado em db.py (tabela resumo_diario) — reiniciar
o widget várias vezes no mesmo dia (comum durante desenvolvimento) não
repete o resumo, só a PRIMEIRA vez que abre depois da virada do dia.
Cada pedaço é isolado em try/except: Firestore fora do ar não pode
derrubar o resumo inteiro, só aquele pedaço específico some.
"""

from datetime import datetime

from agenda import agenda_configurada, eventos_de_hoje_texto
from clima import previsao_tempo_frase
from db import marcar_resumo_dado, resumo_ja_dado_hoje
from financas import contas_fixas_vencendo_hoje, financas_configurado
from lembretes import listar_lembretes_de_hoje
from personality import gerar_saudacao
from vingadores import proximo_a_assistir, vingadores_configurado


def _hoje_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def deve_dar_resumo_hoje() -> bool:
    return not resumo_ja_dado_hoje(_hoje_iso())


def marcar_resumo_dado_hoje() -> None:
    marcar_resumo_dado(_hoje_iso())


def montar_resumo_do_dia() -> str:
    partes = [gerar_saudacao(primeira_interacao_dia=True)]

    try:
        frase_clima = previsao_tempo_frase()
    except Exception:
        frase_clima = None
    if frase_clima:
        partes.append(frase_clima)

    try:
        lembretes_hoje = listar_lembretes_de_hoje()
    except Exception:
        lembretes_hoje = []
    if lembretes_hoje:
        if len(lembretes_hoje) == 1:
            partes.append(f"Você tem 1 lembrete hoje — {lembretes_hoje[0]}.")
        else:
            partes.append(f"Você tem {len(lembretes_hoje)} lembretes hoje: " + "; ".join(lembretes_hoje) + ".")

    if agenda_configurada():
        try:
            eventos_hoje = eventos_de_hoje_texto()
        except Exception:
            eventos_hoje = []
        if eventos_hoje:
            if len(eventos_hoje) == 1:
                partes.append(f"Você tem 1 compromisso hoje — {eventos_hoje[0]}.")
            else:
                partes.append(f"Você tem {len(eventos_hoje)} compromissos hoje: " + "; ".join(eventos_hoje) + ".")

    if financas_configurado():
        try:
            contas_hoje = contas_fixas_vencendo_hoje()
        except Exception:
            contas_hoje = []
        if contas_hoje:
            itens = [f"{c.get('name', '?')} (R$ {c.get('amount', 0):.2f})".replace(".", ",") for c in contas_hoje]
            partes.append("Vence hoje: " + ", ".join(itens) + ".")

    if vingadores_configurado():
        try:
            partes.append(proximo_a_assistir())
        except Exception:
            pass

    return " ".join(partes)
