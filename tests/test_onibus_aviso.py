import threading
import unittest
from unittest import mock

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

import onibus
import onibus_aviso
from onibus_aviso import Aviso

AGORA = 1_000_000.0


def _opcao(minutos_a_pe=6, alcancavel_viagem=2):
    return {
        "linha": {"nome": "C4", "sentido": "Jardim Saint Moritz (via Jd. Pazzini/BR-116)"},
        "id_linha": 1517582, "id_ponto": 37327107, "ponto": "Estrada X",
        "minutos_a_pe": minutos_a_pe,
        "alcancavel": [{"minutos": 15, "tempo_real": False, "viagem": alcancavel_viagem}],
    }


def _chegada(viagem, minutos, gps=False):
    return {"quando": AGORA + minutos * 60, "tempo_real": gps, "viagem": viagem}


class PedidoTests(unittest.TestCase):
    def test_reconhece_pedidos(self):
        casos = {
            "me avisa quando o circular 4 estiver a 5 minutos": ("circular 4", 5, None),
            "me avisa quando o ônibus estiver chegando": (onibus.LINHA_PADRAO, None, None),
            "Sofos, me avisa quando for hora de sair pro ônibus": (onibus.LINHA_PADRAO, None, None),
            "avisa quando o c4 sentido largo do taboão tiver a 10 min": ("c4", 10, "largo do taboão"),
        }
        for texto, (linha, minutos, sentido) in casos.items():
            with self.subTest(texto=texto):
                self.assertEqual(onibus_aviso.pedido_de_aviso(texto),
                                 {"linha": linha, "minutos": minutos, "sentido": sentido})

    def test_nao_e_pedido(self):
        for texto in ["me avisa da reunião às 5", "quanto tempo pro circular 4?", "cancela o aviso do ônibus"]:
            with self.subTest(texto=texto):
                self.assertIsNone(onibus_aviso.pedido_de_aviso(texto))

    def test_continuacao_logo_depois_de_perguntar(self):
        # Pedido real do Pedro (13/10): perguntou "quanto tempo pro circular
        # sentido Taboão" e depois "me avisa quando ele estiver a 4 minutos".
        with mock.patch.object(onibus, "_ultima_consulta", {"em": 0.0, "linha": None, "sentido": None}):
            self.assertIsNone(onibus_aviso.pedido_de_aviso("Me avisa quando ele estiver a 4 minutos"))
            onibus.lembrar_consulta("Circular 4", "Taboão")
            self.assertEqual(onibus_aviso.pedido_de_aviso("Me avisa quando ele estiver a 4 minutos"),
                             {"linha": "Circular 4", "minutos": 4, "sentido": "Taboão"})
            self.assertEqual(onibus_aviso.pedido_de_aviso("me avisa na hora de sair")["minutos"], None)
            # Lembrete comum continua sendo lembrete.
            self.assertIsNone(onibus_aviso.pedido_de_aviso("me avisa em 5 minutos de tomar remédio"))

    def test_continuacao_expira(self):
        with mock.patch.object(onibus, "_ultima_consulta",
                               {"em": 0.0, "linha": "Circular 4", "sentido": None}):  # em = 1970
            self.assertIsNone(onibus_aviso.pedido_de_aviso("me avisa quando ele estiver a 4 minutos"))

    def test_cancelamento(self):
        self.assertTrue(onibus_aviso.eh_cancelamento("cancela o aviso do ônibus"))
        self.assertTrue(onibus_aviso.eh_cancelamento("para de me avisar do circular"))
        self.assertFalse(onibus_aviso.eh_cancelamento("cancela o lembrete da reunião"))


class AvisoTests(unittest.TestCase):
    def test_espera_ate_o_limite(self):
        a = Aviso(_opcao(), minutos=5)
        self.assertIsNone(a.checar([_chegada(2, 9)], AGORA))
        texto = a.checar([_chegada(2, 5)], AGORA)
        self.assertEqual(texto, "O C4 sentido Jardim Saint Moritz está a 5 minutos do ponto Estrada X. (pela tabela)")
        self.assertTrue(a.terminado)

    def test_hora_de_sair_e_caminhada_mais_folga(self):
        a = Aviso(_opcao(minutos_a_pe=6), minutos=None)
        self.assertEqual(a.limite, 8)
        self.assertIsNone(a.checar([_chegada(2, 9, gps=True)], AGORA))
        texto = a.checar([_chegada(2, 8, gps=True)], AGORA)
        self.assertEqual(texto, "O C4 sentido Jardim Saint Moritz está a 8 minutos do ponto Estrada X. "
                                "Hora de sair: são 6 minutos a pé.")

    def test_acompanha_a_viagem_certa_nao_a_primeira_da_lista(self):
        # O ônibus 1 está a 3 min mas não dá tempo (6 min a pé) — o
        # acompanhado é o 2; o 1 estar perto não pode disparar o aviso.
        a = Aviso(_opcao(minutos_a_pe=6), minutos=5)
        self.assertIsNone(a.checar([_chegada(1, 3), _chegada(2, 12)], AGORA))

    def test_viagem_sumiu_passa_pra_proxima_alcancavel(self):
        a = Aviso(_opcao(minutos_a_pe=6), minutos=5)
        self.assertIsNone(a.checar([_chegada(7, 2), _chegada(8, 20)], AGORA))
        self.assertEqual(a.viagem, 8)  # a 7 (2 min) não dá tempo de pegar

    def test_chegando(self):
        a = Aviso(_opcao(), minutos=5)
        self.assertIn("está chegando do ponto", a.checar([_chegada(2, 1, gps=True)], AGORA))


class AcompanharTests(unittest.TestCase):
    def test_avisa_uma_vez_e_para(self):
        a = Aviso(_opcao(), minutos=5)
        respostas = iter([[_chegada(2, 9)], [_chegada(2, 7)], [_chegada(2, 5)]])
        avisos = []
        parar = threading.Event()
        with mock.patch.object(onibus, "_chegadas", side_effect=lambda _p: {1517582: next(respostas)}), \
                mock.patch.object(onibus_aviso.time, "time", return_value=AGORA), \
                mock.patch.object(onibus_aviso, "INTERVALO", 0):
            onibus_aviso._acompanhar([a], lambda t, x: avisos.append(x), parar)
        self.assertEqual(len(avisos), 1)
        self.assertIn("a 5 minutos", avisos[0])

    def test_moovit_fora_do_ar_desiste_e_avisa(self):
        avisos = []
        with mock.patch.object(onibus, "_chegadas", side_effect=onibus.MoovitIndisponivel("x")), \
                mock.patch.object(onibus_aviso, "INTERVALO", 0):
            onibus_aviso._acompanhar([Aviso(_opcao(), 5)], lambda t, x: avisos.append(x), threading.Event())
        self.assertEqual(avisos, ["Parei o aviso do ônibus: o Moovit não está respondendo."])


class CriarTests(unittest.TestCase):
    def setUp(self):
        onibus_aviso._avisos.clear()
        self.addCleanup(onibus_aviso.cancelar, "cancela o aviso do ônibus")

    def _criar(self, texto, chegadas):
        with mock.patch.object(onibus, "consultar", return_value={"opcoes": [_opcao()], "linhas": ["C4"]}), \
                mock.patch.object(onibus, "_chegadas", return_value={1517582: chegadas}), \
                mock.patch.object(onibus_aviso.time, "time", return_value=AGORA), \
                mock.patch.object(onibus_aviso.threading, "Thread") as thread:
            return onibus_aviso.criar(texto, -23.6, -46.7, notificar=lambda t, x: None), thread

    def test_combina_e_comeca_a_acompanhar(self):
        resposta, thread = self._criar("me avisa quando o c4 estiver a 5 min", [_chegada(2, 15)])
        self.assertEqual(resposta, "Combinado: te aviso quando o C4 sentido Jardim Saint Moritz estiver a 5 minutos "
                                   "do ponto Estrada X.")
        thread.return_value.start.assert_called_once()
        self.assertEqual(len(onibus_aviso._avisos), 1)

    def test_ja_esta_perto_avisa_na_hora_sem_thread(self):
        resposta, thread = self._criar("me avisa quando o c4 estiver a 5 min", [_chegada(2, 4)])
        self.assertIn("está a 4 minutos", resposta)
        thread.assert_not_called()

    def test_cancelar(self):
        self._criar("me avisa quando o c4 estiver a 5 min", [_chegada(2, 15)])
        parar = onibus_aviso._avisos[0]["parar"]
        self.assertEqual(onibus_aviso.cancelar("cancela o aviso do ônibus"), "Cancelei o aviso do ônibus.")
        self.assertTrue(parar.is_set())
        self.assertEqual(onibus_aviso.cancelar("cancela o aviso do ônibus"), "Não tinha nenhum aviso de ônibus ligado.")

    def test_nao_e_aviso(self):
        self.assertIsNone(onibus_aviso.criar("bom dia", None, None, notificar=print))


if __name__ == "__main__":
    unittest.main()
