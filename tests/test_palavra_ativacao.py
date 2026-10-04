import unittest

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

import palavra_ativacao


class PalavraAtivacaoTests(unittest.TestCase):
    def test_grafias_que_o_whisper_usa_pro_nome(self):
        for texto in [
            "Sofos, que horas são?", "Sofus que horas são", "Sophos, toca uma música",
            "Sophus abre o Spotify", "Sófos", "Sôfus", "Zofos liga a luz", "Sofoz",
            "Soffos", "Sofoss", "Sofhos", "Sofros, que dia é hoje", "ok sofo",
            "Só fos, me lembra de beber água", "so-fos", "Soufos", "sofres que os são",
            "Só faz preciso informar o PC e estou baixando o Windows 11", "só faz, que horas são?",
            "Sofas.", "Solfus.", "Sofas, que horas são?",
        ]:
            with self.subTest(texto=texto):
                self.assertIsNotNone(palavra_ativacao.achar(texto))

    def test_palavras_de_verdade_parecidas_nao_ativam(self):
        for texto in [
            "deita no sofá", "comprei dois sofás", "eu sofro com isso", "ele sofre",
            "que gatinhos fofos", "a sopa tá quente", "sopas de letrinha",
            "os sócios chegaram", "solos do Brasil", "sofisticado", "filosofia",
            "só falta isso", "só foi ontem",
            "ele só faz isso", "você só faz besteira", "comprei uns sofás", "os sofas da sala",
            "Selfies",
        ]:
            with self.subTest(texto=texto):
                self.assertIsNone(palavra_ativacao.achar(texto))

    def test_devolve_o_trecho_pra_tirar_do_pedido(self):
        texto = "Sophos, toca uma música"
        inicio, fim = palavra_ativacao.achar(texto)
        self.assertEqual(texto[inicio:fim], "Sophos")
        texto = "Só fos me lembra de beber água"
        inicio, fim = palavra_ativacao.achar(texto)
        self.assertEqual(texto[inicio:fim], "Só fos")


if __name__ == "__main__":
    unittest.main()
