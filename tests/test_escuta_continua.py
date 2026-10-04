import contextlib
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

import escuta_continua
import voz

TAXA = voz.TAXA_AMOSTRAGEM
BLOCO = int(TAXA * escuta_continua.DURACAO_BLOCO)


def _bloco(alto: bool) -> np.ndarray:
    nivel = voz.LIMIAR_SILENCIO * 4 if alto else 0
    return np.full((BLOCO, 1), nivel, dtype=np.int16)


class _MicFalso:
    """Microfone de mentira: devolve os blocos do roteiro, um por read(),
    e depois avisa o captador pra parar."""

    def __init__(self, roteiro, parar: threading.Event):
        self._roteiro = list(roteiro)
        self._parar = parar
        self.lidos = 0

    def read(self, n):
        assert n == BLOCO
        if self.lidos >= len(self._roteiro):
            self._parar.set()
            return _bloco(False), False
        self.lidos += 1
        return self._roteiro[self.lidos - 1], False


def _rodar(roteiro, pausado=lambda: False):
    parar = threading.Event()
    mic = _MicFalso(roteiro, parar)

    @contextlib.contextmanager
    def stream_falso():
        yield mic

    with patch.object(voz, "stream_continuo", stream_falso):
        c = escuta_continua.Captador(pausado=pausado, parar=parar, ao_erro=lambda m: None)
        c.iniciar()
        c.esperar_fim(5)
    trechos = []
    while not c.fila.empty():
        trechos.append(c.fila.get_nowait())
    return trechos


def _blocos(segundos: float, alto: bool):
    return [_bloco(alto)] * round(segundos / escuta_continua.DURACAO_BLOCO)


class CaptadorTests(unittest.TestCase):
    def test_corta_um_trecho_com_o_pedaco_de_antes_da_fala(self):
        trechos = _rodar(_blocos(2, False) + _blocos(2, True) + _blocos(voz.DURACAO_SILENCIO + 0.5, False))
        self.assertEqual(len(trechos), 1)
        # 0,5 s de antes da fala + 2 s de fala + o silêncio que fechou o trecho
        esperado = escuta_continua.PRE_FALA + 2 + voz.DURACAO_SILENCIO
        self.assertAlmostEqual(trechos[0].duracao, esperado, delta=escuta_continua.DURACAO_BLOCO)

    def test_silencio_puro_nao_gera_trecho(self):
        self.assertEqual(_rodar(_blocos(5, False)), [])

    def test_duas_falas_separadas_viram_dois_trechos(self):
        pausa = _blocos(voz.DURACAO_SILENCIO + 0.5, False)
        trechos = _rodar(_blocos(1, True) + pausa + _blocos(1, True) + pausa)
        self.assertEqual(len(trechos), 2)

    def test_fala_continua_longa_e_dividida_sem_perder_nada(self):
        trechos = _rodar(_blocos(voz.DURACAO_MAXIMA + 5, True) + _blocos(voz.DURACAO_SILENCIO + 0.5, False))
        self.assertEqual(len(trechos), 2)
        self.assertAlmostEqual(trechos[0].duracao, voz.DURACAO_MAXIMA, delta=escuta_continua.DURACAO_BLOCO)

    def test_enquanto_pausado_o_audio_e_descartado(self):
        roteiro = _blocos(2, True) + _blocos(voz.DURACAO_SILENCIO + 0.5, False)
        self.assertEqual(_rodar(roteiro, pausado=lambda: True), [])


class PareceIncompletaTests(unittest.TestCase):
    def test_parou_no_meio(self):
        for texto in [
            "bom dia. Então, estou com um problema no meu Windows 11. Estou querendo formatar...",
            "me lembra de comprar pão e",
            "toca aquela música do",
            "preciso de ajuda com uma coisa,",
            "o comando é…",
        ]:
            with self.subTest(texto=texto):
                self.assertTrue(escuta_continua.parece_incompleta(texto))

    def test_pedido_completo(self):
        for texto in [
            "que horas são?",
            "toca a playlist de treino",
            "me lembra de beber água às 15h.",
            "pode pesquisar pra mim?",
            "",
        ]:
            with self.subTest(texto=texto):
                self.assertFalse(escuta_continua.parece_incompleta(texto))


if __name__ == "__main__":
    unittest.main()
