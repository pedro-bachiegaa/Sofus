"""Carinho no mascote: esfregar o cursor em cima da capivara.

Só a lógica — sem tela nem Windows, pra dar pra testar. Quem alimenta é o
mascote.py (WM_MOUSEMOVE sem botão apertado e fora de arrasto, que o
Windows só manda quando o cursor está em cima de um pixel da capivara), e
quem decide se a reação aparece é ele também: estado importante do
agente sempre ganha (ver mascote.Mascote._desenhar).

Carinho é ESFREGAR, não pairar: cada ida-e-volta do cursor (inversão de
direção depois de um percurso mínimo) vale um ponto. Cursor parado em
cima não gera movimento; passar uma vez por cima não tem volta — nenhum
dos dois conta.

Níveis: 1 = percebeu, 2 = contente, 3 = adorando. Parou de esfregar por
PAUSA_PRA_VOLTAR, volta DIRETO ao normal (pedido do Pedro: nada de ir
descendo nível por nível). Depois de um tempo no nível 3 ainda recebendo
carinho, há uma chance por segundo de uma reação especial — que vai até
o fim mesmo se o carinho parar (cortar no meio de um rolamento fica
estranho), não se repete antes de um cooldown e exige um novo período de
carinho no nível 3 antes da próxima.
"""

import math
import random
import time

CURSO_MINIMO = 10.0           # px andados numa direção antes de uma volta contar
PAUSA_MAXIMA_MOVIMENTO = 0.5  # s sem mexer = o próximo movimento começa um gesto novo
PONTOS_MAXIMOS = 20.0

PAUSA_PRA_VOLTAR = 1.5        # s sem nenhum afago = volta direto ao normal
RECEBENDO_ATE = 0.8           # s depois do último afago ainda contando como "recebendo"

# pontos pra chegar em cada nível
NIVEIS = {1: 2, 2: 7, 3: 14}

TEMPO_NO_3_PRO_ESPECIAL = 5.0
CHANCE_ESPECIAL_POR_SEGUNDO = 0.35
DURACAO_ESPECIAL = 4.0
COOLDOWN_ESPECIAL = 40.0


class Carinho:
    def __init__(self, rng: random.Random | None = None, relogio=time.monotonic):
        self._rng = rng or random.Random()
        self._relogio = relogio
        self.zerar()

    def zerar(self) -> None:
        """Interrompe a reação (ex: o Sofos começou uma tarefa)."""
        self.pontos = 0.0
        self.nivel = 0
        self._ultimo_ponto = None    # posição do último movimento
        self._ultimo_movimento = -math.inf
        self._direcao = None
        self._curso = 0.0
        self._ultimo_afago = -math.inf
        self._ultima_atualizacao = None
        self._no_3_desde = None
        self._especial_ate = None
        self._especial_acabou = getattr(self, "_especial_acabou", -math.inf)

    def movimento(self, x: float, y: float, agora: float | None = None) -> bool:
        """Cursor se mexeu em cima da capivara. True se fechou um afago."""
        agora = self._relogio() if agora is None else agora
        anterior, self._ultimo_ponto = self._ultimo_ponto, (x, y)
        parado_antes = agora - self._ultimo_movimento > PAUSA_MAXIMA_MOVIMENTO
        self._ultimo_movimento = agora
        if anterior is None or parado_antes:
            self._direcao, self._curso = None, 0.0
            return False

        dx, dy = x - anterior[0], y - anterior[1]
        passo = math.hypot(dx, dy)
        if passo == 0:
            return False
        if self._direcao is None:
            self._direcao, self._curso = (dx, dy), passo
            return False

        volta = self._direcao[0] * dx + self._direcao[1] * dy < 0
        if not volta:
            # Suaviza a direção (o traço de um afago não é uma reta).
            self._direcao = (0.7 * self._direcao[0] + 0.3 * dx, 0.7 * self._direcao[1] + 0.3 * dy)
            self._curso += passo
            return False

        afagou = self._curso >= CURSO_MINIMO  # tremidinha da mão não conta
        self._direcao, self._curso = (dx, dy), passo
        if afagou:
            self.pontos = min(PONTOS_MAXIMOS, self.pontos + 1)
            self._ultimo_afago = agora
        return afagou

    def atualizar(self, agora: float | None = None) -> str | None:
        """Reação de agora: "level_1".."level_3", "special" ou None."""
        agora = self._relogio() if agora is None else agora
        dt = 0.0 if self._ultima_atualizacao is None else agora - self._ultima_atualizacao
        self._ultima_atualizacao = agora

        recebendo = agora - self._ultimo_afago <= RECEBENDO_ATE
        especial_rodando = self._especial_ate is not None and agora < self._especial_ate
        if agora - self._ultimo_afago > PAUSA_PRA_VOLTAR and not especial_rodando:
            # Parou: volta direto ao normal, sem descer nível por nível.
            self.pontos = 0.0
            self.nivel = 0

        for n in (3, 2, 1):
            if self.pontos >= NIVEIS[n] and n > self.nivel:
                self.nivel = n
                break

        if self._especial_ate is not None:
            if agora < self._especial_ate:
                return "special"
            # Acabou: cooldown, e um período NOVO no nível 3 pro próximo.
            self._especial_ate = None
            self._especial_acabou = agora
            self._no_3_desde = agora

        if self.nivel == 3:
            if self._no_3_desde is None:
                self._no_3_desde = agora
            elif (
                recebendo
                and agora - self._no_3_desde >= TEMPO_NO_3_PRO_ESPECIAL
                and agora - self._especial_acabou >= COOLDOWN_ESPECIAL
                and self._rng.random() < CHANCE_ESPECIAL_POR_SEGUNDO * dt
            ):
                self._especial_ate = agora + DURACAO_ESPECIAL
                return "special"
        else:
            self._no_3_desde = None

        return f"level_{self.nivel}" if self.nivel else None
