"""Arduino ligado numa máquina (notebook), sensor e alarme vistos de todas."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

import alarme
import arduino
import db


def _zerar():
    db.init_sensor_alarme_db()
    db.init_eventos_alarme_db()
    conn = db.get_connection()
    conn.execute("DELETE FROM sensor_estado")
    conn.execute("DELETE FROM alarme_estado")
    conn.execute("DELETE FROM eventos_alarme")
    conn.commit()
    conn.close()
    arduino._estado.update(conectado=False, sistema_ativo=None, movimento=None, ultima_deteccao_movimento=None)
    arduino._ultimo_salvo = None
    alarme._ultimo_alerta = None


class SensorCompartilhadoTests(unittest.TestCase):
    def setUp(self):
        _zerar()

    def test_sem_arduino_em_lugar_nenhum_e_nao_configurado(self):
        with patch.object(arduino, "SOFOS_SERIAL_PORT", ""):
            self.assertIsNone(arduino.estado_atual())
            self.assertIn("não está configurado", arduino.consultar_sensor_movimento())

    def test_quem_le_a_porta_grava_e_a_outra_maquina_enxerga(self):
        with patch.object(arduino, "SOFOS_SERIAL_PORT", "COM5"):  # o notebook
            arduino._atualizar(conectado=True)
            arduino._processar_linha("Sistema ATIVADO")
            arduino._processar_linha("Movimento detectado")
        with patch.object(arduino, "SOFOS_SERIAL_PORT", ""):  # o PC
            estado = arduino.estado_atual()
            self.assertTrue(estado["conectado"])
            self.assertTrue(estado["movimento"])
            self.assertIsNotNone(estado["ultima_deteccao_movimento"])
            self.assertEqual(arduino.consultar_sensor_movimento(), "Sim, tem movimento detectado agora.")

    def test_sinal_de_vida_velho_conta_como_desconectado(self):
        with patch.object(arduino, "SOFOS_SERIAL_PORT", "COM5"):
            arduino._atualizar(conectado=True, sistema_ativo=True, movimento=False)
        velho = (datetime.now(timezone.utc) - timedelta(seconds=arduino.SINAL_DE_VIDA_VENCIDO + 30)).isoformat()
        conn = db.get_connection()
        conn.execute("UPDATE sensor_estado SET atualizado_em = ?", (velho,))
        conn.commit()
        conn.close()
        with patch.object(arduino, "SOFOS_SERIAL_PORT", ""):
            self.assertFalse(arduino.estado_atual()["conectado"])
            self.assertIn("não está conectado", arduino.consultar_sensor_movimento())


class PortaSemResetTests(unittest.TestCase):
    def test_abre_a_serial_sem_ligar_o_dtr(self):
        """Ligar o DTR reinicia o Arduino Uno, e o sketch volta desligado."""
        ordem = []

        class _Serial:
            def __setattr__(self, nome, valor):
                ordem.append((nome, valor))
                object.__setattr__(self, nome, valor)

            def open(self):
                ordem.append(("open", None))

        with patch.object(arduino, "SOFOS_SERIAL_PORT", "COM3"):
            arduino._abrir_porta(type("serial", (), {"Serial": _Serial}))
        self.assertIn(("dtr", False), ordem)
        self.assertLess(ordem.index(("dtr", False)), ordem.index(("open", None)))


class LigarComAlarmeArmadoTests(unittest.TestCase):
    def setUp(self):
        _zerar()

    class _Porta:
        def __init__(self):
            self.escrito = []

        def write(self, dados):
            self.escrito.append(dados)

    def test_alarme_armado_e_sensor_desligado_manda_liga(self):
        alarme.armar()
        arduino._estado["sistema_ativo"] = False
        porta = self._Porta()
        arduino._ligar_se_alarme_armado(porta)
        self.assertEqual(porta.escrito, [b"LIGA\n"])

    def test_nao_mexe_sem_alarme_ou_com_sensor_ligado(self):
        porta = self._Porta()
        arduino._estado["sistema_ativo"] = False
        arduino._ligar_se_alarme_armado(porta)  # desarmado
        alarme.armar()
        arduino._estado["sistema_ativo"] = True
        arduino._ligar_se_alarme_armado(porta)  # já ligado
        arduino._estado["sistema_ativo"] = None
        arduino._ligar_se_alarme_armado(porta)  # ainda não leu nada do Arduino
        self.assertEqual(porta.escrito, [])


class AlarmeCompartilhadoTests(unittest.TestCase):
    def setUp(self):
        _zerar()

    def test_armar_numa_maquina_vale_pra_outra(self):
        alarme.armar()  # pelo widget no PC
        self.assertTrue(db.alarme_esta_armado())  # o que o notebook lê
        alarme.desarmar()
        self.assertFalse(alarme.armado())

    def test_servidor_com_arduino_comeca_desarmado(self):
        alarme.armar()
        with patch.object(alarme, "SOFOS_SERIAL_PORT", ""):  # máquina sem Arduino não mexe
            alarme.desarmar_ao_iniciar()
        self.assertTrue(alarme.armado())
        with patch.object(alarme, "SOFOS_SERIAL_PORT", "COM5"):
            alarme.desarmar_ao_iniciar()
        self.assertFalse(alarme.armado())

    def test_movimento_com_alarme_armado_avisa_e_pede_clipe_ao_pc(self):
        alarme.armar()
        pedidos = []
        with patch.object(alarme.webcam, "SOFOS_WEBCAM_REMOTO_URL", "https://pc:8000"), \
             patch.object(alarme.webcam, "pedir_clipe_remoto", lambda nome, dur: pedidos.append(nome) or f"Sofos-Alarme/{nome}"), \
             patch.object(alarme, "enviar_push") as push, \
             patch.object(alarme.threading, "Thread", lambda target, args, daemon: type("T", (), {"start": lambda s: target(*args)})()):
            alarme._ao_detectar_movimento()
        push.assert_called_once()
        self.assertEqual(len(pedidos), 1)
        (evento,) = db.get_eventos_alarme_recentes()
        self.assertEqual(evento["video_path"], f"Sofos-Alarme/{pedidos[0]}")

    def test_movimento_com_alarme_desarmado_nao_faz_nada(self):
        with patch.object(alarme, "enviar_push") as push:
            alarme._ao_detectar_movimento()
        push.assert_not_called()
        self.assertEqual(db.get_eventos_alarme_recentes(), [])

    def test_armar_no_pc_olha_o_sensor_do_notebook(self):
        with patch.object(arduino, "SOFOS_SERIAL_PORT", "COM3"):  # o notebook publica
            arduino._atualizar(conectado=True, sistema_ativo=False, movimento=False)
        with patch.object(arduino, "SOFOS_SERIAL_PORT", ""), patch.object(alarme, "SOFOS_SERIAL_PORT", ""):  # o PC arma
            self.assertIn("desligado no botão", alarme.armar_alarme_saida())
            with patch.object(arduino, "SOFOS_SERIAL_PORT", "COM3"):
                arduino._atualizar(sistema_ativo=True)
            self.assertIn("alarme armado", alarme.armar_alarme_saida())
            self.assertNotIn("não está configurado", alarme.armar_alarme_saida())

    def test_clipe_so_aceita_o_nome_que_o_alarme_gera(self):
        for nome in ["../../Windows/x.mp4", "C:\\x.mp4", "movimento_x.mp4", "movimento_20261004_120000.exe"]:
            with self.subTest(nome=nome):
                self.assertIsNone(alarme.gravar_clipe_local(nome))


if __name__ == "__main__":
    unittest.main()
