from tests import _env  # noqa: F401 — precisa vir antes de qualquer import do Sofos

import unittest
from unittest import mock

import presenca


class PresencaTest(unittest.TestCase):
    def test_sem_cadastro_sai_na_hora(self):
        aviso = mock.Mock()
        with mock.patch.object(presenca, "ativo", return_value=False):
            presenca.entregar("a", aviso)
        aviso.assert_called_once()

    def test_segura_ate_ver_e_nao_duplica(self):
        aviso = mock.Mock()
        with mock.patch.object(presenca, "ativo", return_value=True), \
                mock.patch.object(presenca.threading, "Thread"):
            presenca.entregar("a", aviso)
            presenca.entregar("a", aviso)
        aviso.assert_not_called()

        def olhar():
            aviso.assert_not_called()
            return next(respostas)

        respostas = iter([False, True])
        with mock.patch.object(presenca, "estou_vendo", side_effect=olhar), \
                mock.patch.object(presenca.time, "sleep"):
            presenca._vigiar()
        aviso.assert_called_once()

    def test_o_que_e_aviso(self):
        self.assertTrue(presenca.eh_aviso("💬 WhatsApp\n\nAna mandou mensagem.", "user"))
        self.assertTrue(presenca.eh_aviso("Tarefa concluída", "assistant"))
        self.assertFalse(presenca.eh_aviso("São 10 horas.", "user"))


if __name__ == "__main__":
    unittest.main()
