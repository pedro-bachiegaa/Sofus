from tests import _env  # noqa: F401 — precisa vir antes de qualquer import do Sofos

import time
import unittest
from unittest import mock

import localizacao
import lugares
from db import init_db


class PedidoTest(unittest.TestCase):
    def test_gatilho_antes_e_depois(self):
        self.assertEqual(
            lugares.pedido("quando eu estiver perto do mercado, me lembre de comprar leite"),
            ("mercado", "comprar leite"),
        )
        self.assertEqual(
            lugares.pedido("me lembra de comprar pão quando eu passar na padaria"),
            ("padaria", "comprar pão"),
        )
        self.assertEqual(
            lugares.pedido("quando tiver perto de uma farmácia me lembra de pegar remédio"),
            ("farmácia", "pegar remédio"),
        )

    def test_nao_rouba_outros_pedidos(self):
        for frase in (
            "quando eu chegar em casa me lembre de tirar o lixo",
            "me lembre de estudar amanhã",
            "me avisa quando o ônibus estiver a 5 minutos",
            "me avisa quando ele estiver perto",
            "cancela o lembrete do dentista",
        ):
            self.assertFalse(lugares.eh_assunto(frase), frase)


class LembreteTest(unittest.TestCase):
    def setUp(self):
        init_db()
        conn = lugares._conn()
        conn.execute("DELETE FROM lembretes_lugar")
        conn.execute("DELETE FROM lugares")
        conn.commit()
        conn.close()

    def test_dispara_uma_vez_so_perto_do_lugar_salvo(self):
        lugares.responder("salva esse lugar como mercado", -23.6000, -46.7800)
        resposta = lugares.responder("quando eu estiver perto do mercado, me lembre de comprar leite")
        self.assertIn("comprar leite", resposta)

        with mock.patch.object(lugares, "_notificar") as notificar, \
                mock.patch.object(localizacao, "atualizar_pelo_icloud", return_value=False):
            with mock.patch.object(localizacao, "ultima", return_value=(-23.6100, -46.7800)):
                lugares.checar()
            notificar.assert_not_called()
            with mock.patch.object(localizacao, "ultima", return_value=(-23.6005, -46.7800)):
                lugares.checar()
                lugares.checar()
            notificar.assert_called_once()

    def test_agendado_e_raio_proprio(self):
        conn = lugares._conn()
        conn.execute("INSERT INTO lembretes_lugar (lugar, coisa, pontos, criado_em) VALUES "
                     "('papelaria', 'comprar papel', '[[-23.6, -46.78, 100]]', ?)", (time.time() + 3600,))
        conn.commit()
        conn.close()
        with mock.patch.object(lugares, "_notificar") as notificar, \
                mock.patch.object(localizacao, "atualizar_pelo_icloud", return_value=False), \
                mock.patch.object(localizacao, "ultima", return_value=(-23.6, -46.78)) as ultima:
            lugares.checar()
            notificar.assert_not_called()
            with mock.patch.object(lugares.time, "time", return_value=time.time() + 7200):
                ultima.return_value = (-23.6018, -46.78)  # ~200 m: fora do raio de 100
                lugares.checar()
                notificar.assert_not_called()
                ultima.return_value = (-23.6, -46.78)
                lugares.checar()
            notificar.assert_called_once()

    def test_listar_e_cancelar(self):
        lugares.responder("salva esse lugar como mercado", -23.6, -46.78)
        lugares.responder("me lembra de comprar ovo quando eu passar no mercado")
        self.assertIn("comprar ovo", lugares.responder("quais são meus lembretes de lugar?"))
        self.assertIn("Cancelei 1", lugares.responder("cancela o lembrete de lugar do mercado"))
        self.assertIn("nenhum", lugares.responder("quais lembretes de lugar eu tenho?"))


if __name__ == "__main__":
    unittest.main()
