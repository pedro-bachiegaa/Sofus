"""Lista de tarefas sem prazo ("adiciona comprar ração na lista", "o que
falta na lista", "tira levar o carro na oficina da lista") — diferente de
lembretes.py, que exige horário marcado. Detecção 100% determinística
(regex + palavra-chave), mesma filosofia do resto do projeto.
"""

import re

import context_manager
from tarefas_store import concluir_tarefa, criar_tarefa, formatar_prazo, listar_tarefas_pendentes

# "lista"/"tarefa" é o substantivo-âncora — sem ele, nenhuma das três
# funções abaixo dispara, então frases soltas tipo "comprar ração" sozinha
# (sem menção à lista) não colidem com nada daqui.
_PALAVRA_LISTA = re.compile(r"\blista(s)?\b|\btarefas?\b", re.IGNORECASE)
_VERBO_ADICIONAR = re.compile(r"\b(adicion\w+|bot\w+|p[oõ]e|coloc\w+|inclu\w+|anot\w+)\b", re.IGNORECASE)
_VERBO_CONCLUIR = re.compile(
    r"\b(conclu[íi]\w*|termin\w+|tir\w+|remov\w+|apag\w+|risc\w+)\b",
    re.IGNORECASE,
)
# "marca X como feito/concluído/pronto" é inequívoco sozinho, sem precisar
# da palavra "lista" — diferente de "tira"/"remove" (genéricos demais sem
# esse contexto), então esse padrão dispara mesmo sem _PALAVRA_LISTA. Com
# grupo de captura pra extrair X direto, sem precisar limpar o resto.
# [\s,]+ (não só \s+) nas duas pontas do meio — transcrição de voz às
# vezes bota vírgula logo depois de "marca" ("Marca, levar o lixo, como
# feito"), e sem aceitar vírgula ali o regex simplesmente não casava nada.
_PADRAO_MARCAR_FEITO = re.compile(
    r"\bmarca\w*[\s,]+(.*?)[\s,]+como\s+(?:feit[ao]|conclu[íi]d[ao]|pront[ao])\b", re.IGNORECASE
)

_LIMPAR_REF_LISTA = re.compile(
    r"\bna\s+(minha\s+)?lista(\s+de\s+tarefas)?\b|\bda\s+(minha\s+)?lista(\s+de\s+tarefas)?\b|"
    r"\blista\s+de\s+tarefas\b|\btarefas?\b|\blista(s)?\b",
    re.IGNORECASE,
)


def eh_pedido_de_adicionar_tarefa(texto: str) -> bool:
    return bool(_PALAVRA_LISTA.search(texto)) and bool(_VERBO_ADICIONAR.search(texto))


def eh_pedido_de_concluir_tarefa(texto: str) -> bool:
    if _PADRAO_MARCAR_FEITO.search(texto):
        return True
    return bool(_PALAVRA_LISTA.search(texto)) and bool(_VERBO_CONCLUIR.search(texto))


def eh_pedido_de_listar_tarefas(texto: str) -> bool:
    """Fallback: menciona "lista"/"tarefa" mas não é nem adicionar nem
    concluir — assume que é consulta ("o que falta na lista", "minha
    lista de tarefas", "quais tarefas eu tenho")."""
    if not _PALAVRA_LISTA.search(texto):
        return False
    return not (eh_pedido_de_adicionar_tarefa(texto) or eh_pedido_de_concluir_tarefa(texto))


def _limpar_texto(texto: str, verbo_regex: re.Pattern) -> str:
    resto = verbo_regex.sub("", texto)
    resto = _LIMPAR_REF_LISTA.sub("", resto)
    resto = re.sub(r"^\s*(?:(?:o|a|os|as|de|um|uma|que)\s+)+", "", resto.strip(), flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", resto).strip(" .,")


def resolver_adicionar_tarefa(texto: str) -> str:
    conteudo = _limpar_texto(texto, _VERBO_ADICIONAR)
    if not conteudo:
        return "Entendi que é pra lista, mas não peguei o que — pode repetir?"
    tarefa_id = criar_tarefa(conteudo)
    context_manager.update_from_result("task", "tarefa", str(tarefa_id), {"id": tarefa_id, "title": conteudo})
    return f"Adicionei '{conteudo}' na lista."


def resolver_listar_tarefas() -> str:
    pendentes = listar_tarefas_pendentes()
    if not pendentes:
        return "Sua lista de tarefas está vazia."
    itens = [
        f"{t['titulo']} (até {formatar_prazo(t['prazo'])}{', atrasada' if t['atrasada'] else ''})" if t["prazo"] else t["titulo"]
        for t in pendentes
    ]
    if len(itens) == 1:
        return f"Você tem 1 tarefa na lista — {itens[0]}."
    return f"Você tem {len(itens)} tarefas na lista: " + "; ".join(itens) + "."


def _normalizar(s: str) -> str:
    s = s.lower()
    troca = str.maketrans("áàâãéêíóôõúüç", "aaaaeeiooouuc")
    s = s.translate(troca)
    # transcrição de voz (ver /api/transcrever) insere vírgula/ponto que o
    # texto digitado não tem — sem isso, "leva o lixo," (com vírgula) não
    # batia com a tarefa salva como "leva o lixo".
    s = re.sub(r"[,.;:!?]", " ", s)
    return re.sub(r"\s{2,}", " ", s).strip()


def resolver_concluir_tarefa(texto: str) -> str:
    m = _PADRAO_MARCAR_FEITO.search(texto)
    busca = _normalizar(m.group(1).strip()) if m else _normalizar(_limpar_texto(texto, _VERBO_CONCLUIR))
    if not busca:
        return "Entendi que é pra tirar da lista, mas não peguei qual — pode repetir?"

    pendentes = listar_tarefas_pendentes()
    candidatos = [t for t in pendentes if busca in _normalizar(t["titulo"])]
    if not candidatos:
        palavras = busca.split()
        candidatos = [t for t in pendentes if all(p in _normalizar(t["titulo"]) for p in palavras)]
    if not candidatos:
        # "marca ligar pra clínica como feito" sem dizer "subtarefa": se não
        # é tarefa, pode ser um passo de uma (só se for um, sem ambiguidade).
        import tarefas_chat

        sub, _, _ = tarefas_chat.achar_subtarefa(busca)
        if sub is not None:
            return tarefas_chat.concluir_subtarefa(sub["texto"], f"#{sub['tarefa_id']}")
        return f"Não achei nada na lista parecido com '{busca}'."

    tarefa = min(candidatos, key=lambda t: len(t["titulo"]))
    concluir_tarefa(tarefa["id"])
    return f"Tirei '{tarefa['titulo']}' da lista."
