"""Capivara ouvindo (microfone apontado) e falando (podcast): sprites,
deformações leves e prioridade sobre carinho."""
import random
import unittest

import numpy as np

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

import carinho
import mascote


class SpritesOuvirFalarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ouvindo = mascote._Camadas(mascote.PASTA_SPRITES / "listening", 80)
        cls.falando = mascote._Camadas(mascote.PASTA_SPRITES / "speaking", 80)

    def test_falando_nao_solta_mais_coracao(self):
        animacoes = {e[2] for e in self.falando._enfeites}
        self.assertEqual(animacoes, {"nivel"})

    def test_tracinhos_acendem_com_o_volume(self):
        def alpha_tracinhos(camadas, nivel):
            # t fixo e sem piscar/deformar diferente: só o nível muda
            return np.asarray(camadas.compor(0.0, 5.0, nivel))[..., 3].sum()

        for camadas in (self.ouvindo, self.falando):
            self.assertGreater(alpha_tracinhos(camadas, 1.0), alpha_tracinhos(camadas, 0.0))

    def test_microfone_mexe_com_a_voz_e_cena_fica_parada(self):
        parado = np.asarray(self.ouvindo.compor(0.0, 5.0, 0.0)).astype(int)
        com_voz = np.asarray(self.ouvindo.compor(0.0, 5.0, 1.0)).astype(int)
        diff = np.abs(com_voz - parado).sum(axis=2) > 30
        h, w = diff.shape
        self.assertTrue(diff[:, : w // 2].any())              # microfone (à esquerda) mexeu
        self.assertFalse(diff[int(h * 0.75):, int(w * 0.7):].any())  # notebook (embaixo à direita) não

    def test_voz_sintetica_tem_pausas(self):
        valores = [mascote._voz_sintetica(k / 50) for k in range(50 * 9)]
        self.assertTrue(all(0.0 <= v <= 1.0 for v in valores))
        self.assertGreater(max(valores), 0.6)
        self.assertGreater(valores.count(0.0), 50)  # pausas entre frases


class PrioridadeOuvirFalarTests(unittest.TestCase):
    def test_ouvir_e_falar_interrompem_o_carinho(self):
        m = mascote.Mascote(lambda: None, lambda: None, lambda: None)
        m._sprites = mascote._carregar_sprites(60)
        m._poses_carinho = mascote._carregar_carinho(60)
        t = [50.0]
        m._carinho = carinho.Carinho(rng=random.Random(3), relogio=lambda: t[0])
        x = 0.0
        for k in range(200):  # esfrega até a capivara reagir
            x += 10 if (k // 4) % 2 == 0 else -10
            t[0] += 0.02
            m._carinho.movimento(x, 0)
        self.assertTrue(m._estado_visual(t[0])[0].startswith("carinho_"))
        for estado in ("listening", "speaking"):
            m.definir_estado(estado)
            self.assertEqual(m._estado_visual(t[0])[0], estado)

    def test_nivel_do_quadro(self):
        m = mascote.Mascote(lambda: None, lambda: None, lambda: None)
        m.definir_nivel_microfone(1.0)
        primeiro = m._nivel_do_quadro("listening", 0.0)
        self.assertTrue(0 < primeiro < 1)  # suavizado, não pula direto
        for _ in range(30):
            ultimo = m._nivel_do_quadro("listening", 0.0)
        self.assertGreater(ultimo, 0.95)
        self.assertEqual(m._nivel_do_quadro("idle", 0.0), 0.0)


if __name__ == "__main__":
    unittest.main()
