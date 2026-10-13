# ============================================================
#  PERMISSIONS.PY — Permission Manager do Sofos
#
#  Camada determinística entre uma ferramenta PEDIR pra fazer algo
#  (mandar e-mail, abrir programa, mexer em arquivo...) e essa coisa
#  realmente acontecer. O LLM nunca decide sozinho se uma ação pode
#  rodar — ele só formula o pedido (ex: "quero mandar X por e-mail").
#  Quem decide é este módulo, usando uma taxonomia de risco fixa por
#  tipo de ação, mais qualquer override manual que o Pedro tenha feito.
#
#  Quatro níveis (mesma ideia de "modo de execução" do roadmap):
#    OBSERVACAO — só leitura, sempre permitido
#    SEGURO     — ação local reversível, permitido sem perguntar
#    CONFIRMAR  — precisa de "sim"/"não" do usuário antes de rodar
#    BLOQUEADO  — negado por padrão, só roda se liberado manualmente
#
#  Uso típico dentro de uma ferramenta/dispatcher:
#
#      decisao_ou_resultado = executar(
#          "external.email",
#          f"Mandar {nome_arquivo} por e-mail?",
#          lambda: enviar_arquivo_email(caminho),
#      )
#
#  Se a ação for CONFIRMAR, o callback não roda ainda — fica pendente
#  (em memória, um pedido por vez) até confirmar_pendente() ser chamado
#  na próxima mensagem do usuário. Mesmo padrão que agente.py já usava
#  com self._codigo_pendente antes deste módulo existir, generalizado
#  aqui pra qualquer ferramenta em vez de cada uma reinventar sua
#  própria confirmação.
# ============================================================

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Callable

import db


class Nivel(str, Enum):
    OBSERVACAO = "observacao"
    SEGURO = "seguro"
    CONFIRMAR = "confirmar"
    BLOQUEADO = "bloqueado"


class Decisao(str, Enum):
    PERMITIDO = "permitido"
    PRECISA_CONFIRMACAO = "precisa_confirmacao"
    NEGADO = "negado"


_NIVEL_PARA_DECISAO = {
    Nivel.OBSERVACAO: Decisao.PERMITIDO,
    Nivel.SEGURO: Decisao.PERMITIDO,
    Nivel.CONFIRMAR: Decisao.PRECISA_CONFIRMACAO,
    Nivel.BLOQUEADO: Decisao.NEGADO,
}


@dataclass(frozen=True)
class Permissao:
    acao: str
    nivel: Nivel
    descricao: str


# Toda ação que passa por aqui precisa estar registrada — chamar verificar()
# ou executar() com uma ação desconhecida é erro de programação (falta
# registrar a ferramenta nova), não uma decisão de permissão.
REGISTRO: dict[str, Permissao] = {}


def registrar(acao: str, nivel: Nivel, descricao: str) -> None:
    REGISTRO[acao] = Permissao(acao, nivel, descricao)


# ── Taxonomia inicial (item 11 do roadmap) ─────────────────────────────────
registrar("filesystem.read", Nivel.OBSERVACAO, "Ler o conteúdo de um arquivo")
registrar("filesystem.create", Nivel.SEGURO, "Criar um arquivo novo")
registrar("filesystem.modify", Nivel.CONFIRMAR, "Modificar um arquivo existente")
registrar("filesystem.delete", Nivel.BLOQUEADO, "Apagar um arquivo")

registrar("system.open_app", Nivel.SEGURO, "Abrir um programa")
registrar("system.close_app", Nivel.CONFIRMAR, "Fechar um programa")
registrar("system.shell", Nivel.BLOQUEADO, "Executar um comando de shell arbitrário")
registrar("system.shutdown", Nivel.BLOQUEADO, "Desligar ou reiniciar a máquina")

registrar("computer.mouse", Nivel.CONFIRMAR, "Controlar o mouse")
registrar("computer.keyboard", Nivel.CONFIRMAR, "Controlar o teclado")
registrar("computer.window_control", Nivel.CONFIRMAR, "Minimizar, maximizar ou mover janelas")

registrar("network.search", Nivel.SEGURO, "Pesquisar na internet")
registrar("network.download", Nivel.CONFIRMAR, "Baixar um arquivo da internet")
registrar("network.upload", Nivel.BLOQUEADO, "Mandar algum dado pra fora")

registrar("external.email", Nivel.CONFIRMAR, "Mandar e-mail")
registrar("external.messages", Nivel.CONFIRMAR, "Mandar mensagem (chat, SMS...)")
registrar("external.purchases", Nivel.BLOQUEADO, "Fazer uma compra")

# Armar/desarmar só muda um booleano em memória (alarme.py) — sem efeito
# nenhum até um movimento real acontecer, e reversível na hora dizendo a
# frase oposta. SEGURO, mesmo nível de abrir um programa.
registrar("security.alarm", Nivel.SEGURO, "Armar ou desarmar o alarme de movimento")

# Adicionar/remover música de playlist ou mandar tocar em um dispositivo é
# reversível na hora (mesma música de volta, pausa de novo) e não sai do
# escopo da própria conta Spotify do Pedro — mesmo raciocínio de
# security.alarm acima. SEGURO, não precisa confirmar a cada pedido.
registrar("media.spotify", Nivel.SEGURO, "Controlar playback ou playlists do Spotify")

# Excluir é lógico (tarefas_store.excluir_tarefa só marca excluida_em), mas
# some da lista e cancela os lembretes — e o pedido vem de texto livre
# interpretado pela IA, então confirma antes.
registrar("tarefas.excluir", Nivel.CONFIRMAR, "Excluir uma tarefa da lista")

registrar("financas.registrar_gasto_rotina", Nivel.CONFIRMAR,
          "Registrar um gasto de rotina detectado como ausente")
registrar("rotina.alterar_excecao_permanente", Nivel.CONFIRMAR,
          "Atualizar a rotina permanente de um dia da semana")


def nivel_efetivo(acao: str) -> Nivel:
    """Nível padrão da taxonomia, a não ser que o Pedro tenha sobrescrito
    manualmente essa ação específica (liberar_acao/bloquear_acao)."""
    permissao = REGISTRO.get(acao)
    if permissao is None:
        raise ValueError(f"'{acao}' não está registrada no Permission Manager — chame registrar() antes de usar.")
    override = db.obter_override_permissao(acao)
    return Nivel(override) if override else permissao.nivel


def verificar(acao: str, detalhe: str = "") -> Decisao:
    decisao = _NIVEL_PARA_DECISAO[nivel_efetivo(acao)]
    db.registrar_log_permissao(acao, decisao.value, detalhe)
    return decisao


def liberar_acao(acao: str, nivel: Nivel = Nivel.SEGURO) -> None:
    """Override manual e permanente (ex: Pedro decide que quer
    network.download sempre permitido sem perguntar) — fica salvo até
    resetar_acao() remover."""
    if acao not in REGISTRO:
        raise ValueError(f"'{acao}' não está registrada no Permission Manager.")
    db.definir_override_permissao(acao, nivel.value)


def bloquear_acao(acao: str) -> None:
    liberar_acao(acao, Nivel.BLOQUEADO)


def resetar_acao(acao: str) -> None:
    """Volta a ação pro nível padrão da taxonomia, removendo o override."""
    db.remover_override_permissao(acao)


# ── Confirmação pendente ────────────────────────────────────────────────
# Um pedido por vez, em memória, por processo (widget.py e o servidor
# mobile rodam em processos separados — cada um tem sua própria fila,
# assim como já acontecia com self._codigo_pendente em widget.py).

@dataclass
class _Pendente:
    acao: str
    detalhe: str
    callback: Callable[[], str]


_pendente: _Pendente | None = None


class PrecisaConfirmacao(Exception):
    """Levantada por executar() quando a ação cai no nível CONFIRMAR — o
    chamador (dispatcher de tool-calling em widget.py/llm_client.py) deve
    propagar isso pra fora do loop e devolver `mensagem` direto pro
    usuário, sem deixar o modelo narrar/reformular em cima. Confirmation
    UX determinístico: o texto que o usuário vê tem que ser exatamente o
    que está pendente, nunca uma paráfrase do modelo — já visto ao vivo o
    modelo ignorar a pergunta de confirmação real e inventar outra."""

    def __init__(self, mensagem: str):
        super().__init__(mensagem)
        self.mensagem = mensagem


def pedir_confirmacao(acao: str, detalhe: str, callback: Callable[[], str]) -> str:
    global _pendente
    _pendente = _Pendente(acao, detalhe, callback)
    return f"⚠️ O Sofos quer {detalhe}. Confirma? (sim/não)"


def tem_pendente() -> bool:
    return _pendente is not None


def confirmar_pendente() -> str:
    global _pendente
    if _pendente is None:
        return "Não tinha nada esperando confirmação."
    pendente = _pendente
    _pendente = None
    resultado = pendente.callback()
    db.registrar_log_permissao(pendente.acao, "confirmado_pelo_usuario", pendente.detalhe)
    return resultado


def cancelar_pendente() -> str:
    global _pendente
    if _pendente is None:
        return "Não tinha nada esperando confirmação."
    pendente = _pendente
    _pendente = None
    db.registrar_log_permissao(pendente.acao, "cancelado_pelo_usuario", pendente.detalhe)
    return "Beleza, cancelado."


def executar(acao: str, detalhe: str, callback: Callable[[], str]) -> str:
    """Ponto único de decisão pras ferramentas: PERMITIDO roda na hora e
    devolve o resultado normal. PRECISA_CONFIRMACAO fica pendente e
    LEVANTA PrecisaConfirmacao (não retorna string) — de propósito, pra
    forçar o chamador a parar o loop de tool-calling ali e devolver a
    mensagem sem passar pelo modelo de novo (ver PrecisaConfirmacao).
    NEGADO nunca chega a chamar o callback."""
    decisao = verificar(acao, detalhe)
    if decisao == Decisao.PERMITIDO:
        return callback()
    if decisao == Decisao.PRECISA_CONFIRMACAO:
        raise PrecisaConfirmacao(pedir_confirmacao(acao, detalhe, callback))
    for observador in _observadores_bloqueio:
        try:
            observador(acao)
        except Exception as exc:
            print(f"[permissions] observador falhou: {exc}")
    descricao = REGISTRO[acao].descricao
    return f"Essa ação está bloqueada ({descricao.lower()}). Peça pra eu liberar antes, se quiser tentar de novo."


_observadores_bloqueio = []


def ao_bloquear(callback) -> None:
    """callback(acao) quando uma ação é negada — o widget usa pra mostrar
    no mascote. Só observa: a decisão continua sendo só daqui."""
    _observadores_bloqueio.append(callback)
