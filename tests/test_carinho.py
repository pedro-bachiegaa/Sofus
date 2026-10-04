import random
import unittest

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

import carinho
from carinho import Carinho


class _Relogio:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class CarinhoTests(unittest.TestCase):
    def setUp(self):
        self.relogio = _Relogio()
        self.c = Carinho(rng=random.Random(1), relogio=self.relogio)

    def _esfregar(self, segundos: float, amplitude: float = 40, passos_por_ida: int = 4, dt: float = 0.02):
        """Cursor indo e voltando na horizontal, atualizando como o timer
        do mascote faria."""
        x, sentido = 0.0, 1
        fim = self.relogio.t + segundos
        reacoes = []
        while self.relogio.t < fim:
            for _ in range(passos_por_ida):
                x += sentido * amplitude / passos_por_ida
                self.relogio.t += dt
                self.c.movimento(x, 50)
                reacoes.append(self.c.atualizar())
            sentido = -sentido
        return reacoes

    def _esperar(self, segundos: float, dt: float = 0.04):
        reacoes = []
        fim = self.relogio.t + segundos
        while self.relogio.t < fim:
            self.relogio.t += dt
            reacoes.append(self.c.atualizar())
        return reacoes

    def test_cursor_parado_em_cima_nao_e_carinho(self):
        for _ in range(200):
            self.relogio.t += 0.05
            self.c.movimento(30, 30)  # mesmo ponto sempre
            self.assertIsNone(self.c.atualizar())

    def test_passar_uma_vez_por_cima_nao_e_carinho(self):
        for x in range(0, 300, 5):
            self.relogio.t += 0.01
            self.c.movimento(x, 40)
        self.assertIsNone(self.c.atualizar())
        self.assertEqual(self.c.pontos, 0)

    def test_tremidinha_da_mao_nao_e_carinho(self):
        reacoes = self._esfregar(3, amplitude=4)
        self.assertEqual(set(reacoes), {None})

    def test_esfregando_os_niveis_sobem_em_ordem(self):
        reacoes = [r for r in self._esfregar(4) if r]
        vistos = list(dict.fromkeys(r for r in reacoes if r != "special"))
        self.assertEqual(vistos, ["level_1", "level_2", "level_3"])

    def test_parou_de_esfregar_volta_direto_ao_normal(self):
        self._esfregar(4)
        self.assertEqual(self.c.nivel, 3)
        depois = list(dict.fromkeys(r for r in self._esperar(3) if r != "special"))
        self.assertEqual(depois, ["level_3", None], "sem passar pelo 2 e pelo 1")
        # e volta logo — não fica muito tempo "adorando" depois de parar
        self._esfregar(4)
        reacoes = self._esperar(carinho.PAUSA_PRA_VOLTAR + 0.2)
        self.assertIsNone(reacoes[-1])

    def test_especial_vai_ate_o_fim_mesmo_se_parar(self):
        self.c._especial_ate = self.relogio.t + carinho.DURACAO_ESPECIAL
        self.c.nivel, self.c.pontos = 3, 14
        reacoes = self._esperar(carinho.DURACAO_ESPECIAL - 0.3)
        self.assertEqual(set(reacoes), {"special"})
        self.assertIsNone(self._esperar(0.6)[-1])

    def test_especial_aparece_com_carinho_longo_e_respeita_cooldown(self):
        reacoes = self._esfregar(carinho.COOLDOWN_ESPECIAL - 1)
        inicios = [i for i, r in enumerate(reacoes) if r == "special" and (i == 0 or reacoes[i - 1] != "special")]
        self.assertEqual(len(inicios), 1, "um especial, e nenhum outro dentro do cooldown")

    def test_especial_nao_vem_sem_tempo_no_nivel_3(self):
        reacoes = self._esfregar(carinho.TEMPO_NO_3_PRO_ESPECIAL - 1.5)
        self.assertNotIn("special", reacoes)

    def test_zerar_interrompe_a_reacao(self):
        self._esfregar(4)
        self.c.zerar()
        self.assertIsNone(self.c.atualizar())


if __name__ == "__main__":
    unittest.main()
