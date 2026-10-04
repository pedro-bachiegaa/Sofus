"""Regra de prioridade do mascote: arrasto > estado importante > carinho."""
import random
import unittest

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

import carinho
import mascote


class _Relogio:
    def __init__(self):
        self.t = 50.0

    def __call__(self):
        return self.t


class PrioridadeCarinhoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sprites = mascote._carregar_sprites(60)
        cls.poses = mascote._carregar_carinho(60)

    def setUp(self):
        self.relogio = _Relogio()
        self.m = mascote.Mascote(lambda: None, lambda: None, lambda: None)
        self.m._sprites, self.m._poses_carinho = self.sprites, self.poses
        self.m._carinho = carinho.Carinho(rng=random.Random(3), relogio=self.relogio)

    def _esfregar(self, segundos: float):
        x, sentido = 0.0, 1
        fim = self.relogio.t + segundos
        while self.relogio.t < fim:
            for _ in range(4):
                x += sentido * 10
                self.relogio.t += 0.02
                self.m._carinho.movimento(x, 0)
                visual = self.m._estado_visual(self.relogio.t)[0]
            sentido = -sentido
        return visual

    def test_carinho_aparece_com_o_agente_parado(self):
        self.m._estado = "idle"
        self.assertTrue(self._esfregar(4).startswith("carinho_level_"))

    def test_carinho_tambem_aparece_dormindo(self):
        self.m._estado = "sleeping"
        self.assertTrue(self._esfregar(4).startswith("carinho_"))

    def test_estado_importante_ganha_e_interrompe_o_carinho(self):
        self.m._estado = "idle"
        self._esfregar(4)
        for importante in ("thinking", "working", "long", "waiting", "success", "error", "listening", "speaking"):
            with self.subTest(estado=importante):
                self.m._estado = importante
                self.assertEqual(self.m._estado_visual(self.relogio.t)[0], importante)
        # Interrompido de verdade: voltando pro idle, não retoma de onde parou.
        self.m._estado = "idle"
        self.relogio.t += 0.05
        self.assertEqual(self.m._estado_visual(self.relogio.t)[0], "idle")

    def test_arrasto_ganha_de_tudo(self):
        self.m._estado = "idle"
        self._esfregar(4)
        self.m._arrastando_desde = self.relogio.t
        self.assertEqual(self.m._estado_visual(self.relogio.t)[0], "dragging")

    def test_pose_do_mesmo_nivel_nao_repete_seguida(self):
        self.m._estado = "idle"
        self.m._reacao = "level_2"
        self.m._pose = self.poses["level_2"][0]
        self.m._pose_desde = 0.0
        for k in range(10):
            anterior = self.m._pose[0]
            self.m._escolher_pose("level_2", 100.0 + k * (mascote.TROCA_DE_POSE + 1))
            self.assertNotEqual(self.m._pose[0], anterior)


if __name__ == "__main__":
    unittest.main()
