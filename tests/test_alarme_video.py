"""Tela do vídeo do alarme no celular: push leva ao evento, situação do clipe."""
import threading
import time
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import numpy as np

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

import alarme
import db
import webcam


class SituacaoEventoTests(unittest.TestCase):
    def test_com_video_esta_pronto(self):
        evento = {"detectado_em": "2026-10-04T20:41:23", "video_path": "Sofos-Alarme/movimento_20261004_204123.mp4"}
        self.assertEqual(alarme.situacao_evento(evento), "pronto")

    def test_sem_video_logo_depois_ainda_esta_gravando(self):
        agora = datetime(2026, 10, 4, 20, 41, 40)
        evento = {"detectado_em": (agora - timedelta(seconds=10)).isoformat(), "video_path": None}
        self.assertEqual(alarme.situacao_evento(evento, agora), "gravando")

    def test_sem_video_depois_da_janela_fica_indisponivel(self):
        agora = datetime(2026, 10, 4, 21, 0, 0)
        evento = {"detectado_em": (agora - timedelta(minutes=5)).isoformat(), "video_path": None}
        self.assertEqual(alarme.situacao_evento(evento, agora), "indisponivel")


class ClipeLocalTests(unittest.TestCase):
    def test_so_entrega_arquivo_com_nome_de_clipe_que_existe(self):
        nome = "movimento_20261004_204123.mp4"
        with patch.object(alarme, "SOFOS_GRAVACOES_ROOT", _env.FILES_ROOT):
            self.assertIsNone(alarme.caminho_clipe_local(nome))
            (_env.FILES_ROOT / nome).write_bytes(b"x")
            self.assertEqual(alarme.caminho_clipe_local(nome), _env.FILES_ROOT / nome)
            for ruim in ["../sofus_test.db", "..\\sofus_test.db", "movimento_x.mp4"]:
                with self.subTest(nome=ruim):
                    self.assertIsNone(alarme.caminho_clipe_local(ruim))


class PushDoAlarmeTests(unittest.TestCase):
    def test_push_abre_o_video_do_evento(self):
        alarme._ultimo_alerta = None
        alarme.armar()
        try:
            with patch.object(alarme, "enviar_push") as push, \
                 patch.object(alarme.threading, "Thread"):
                alarme._ao_detectar_movimento()
        finally:
            alarme.desarmar()
        evento_id = db.get_eventos_alarme_recentes()[0]["id"]
        self.assertEqual(push.call_args.kwargs["url"], f"/mobile?alarme={evento_id}")
        self.assertEqual(db.get_evento_alarme(evento_id)["id"], evento_id)
        self.assertIsNone(db.get_evento_alarme(evento_id + 1000))


class ClipeRemotoInsisteTests(unittest.TestCase):
    def test_pc_fora_do_ar_por_um_instante_ainda_grava(self):
        respostas = [None, None, "Sofos-Alarme/movimento_20261004_224456.mp4"]
        pedidos = []
        evento_id = db.registrar_evento_alarme("2026-10-04T22:44:56")
        with patch.object(alarme.webcam, "SOFOS_WEBCAM_REMOTO_URL", "https://pc:8000"), \
             patch.object(alarme.webcam, "pedir_clipe_remoto", lambda nome, dur: pedidos.append(nome) or respostas.pop(0)), \
             patch.object(alarme.time, "sleep") as dormir:
            alarme._gravar_apos_deteccao(evento_id, datetime(2026, 10, 4, 22, 44, 56))
        self.assertEqual(len(pedidos), 3)
        self.assertEqual(dormir.call_count, 2)
        self.assertEqual(db.get_evento_alarme(evento_id)["video_path"], "Sofos-Alarme/movimento_20261004_224456.mp4")

    def test_desiste_depois_das_tentativas(self):
        evento_id = db.registrar_evento_alarme("2026-10-04T22:44:56")
        with patch.object(alarme.webcam, "SOFOS_WEBCAM_REMOTO_URL", "https://pc:8000"), \
             patch.object(alarme.webcam, "pedir_clipe_remoto", return_value=None) as pedir, \
             patch.object(alarme.time, "sleep"):
            alarme._gravar_apos_deteccao(evento_id, datetime(2026, 10, 4, 22, 44, 56))
        self.assertEqual(pedir.call_count, alarme._TENTATIVAS_CLIPE_REMOTO)
        self.assertIsNone(db.get_evento_alarme(evento_id)["video_path"])


class _CapturaFalsa:
    abertas = 0
    ao_mesmo_tempo = 0
    max_ao_mesmo_tempo = 0

    def __init__(self, aquecer=True):
        cls = type(self)
        cls.abertas += 1
        cls.ao_mesmo_tempo += 1
        cls.max_ao_mesmo_tempo = max(cls.max_ao_mesmo_tempo, cls.ao_mesmo_tempo)

    def read(self):
        time.sleep(0.01)
        return True, np.zeros((48, 64, 3), np.uint8)

    def release(self):
        type(self).ao_mesmo_tempo -= 1


class CameraCompartilhadaTests(unittest.TestCase):
    def setUp(self):
        _CapturaFalsa.abertas = _CapturaFalsa.ao_mesmo_tempo = _CapturaFalsa.max_ao_mesmo_tempo = 0
        self.camera = webcam._CameraCompartilhada()
        self.patches = [
            patch.object(webcam, "_camera", self.camera),
            patch.object(webcam, "SOFOS_WEBCAM_REMOTO_URL", ""),
            patch.object(webcam, "abrir_webcam", _CapturaFalsa),
            patch.object(webcam, "_CAMERA_OCIOSA_SEGUNDOS", 0.3),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        time.sleep(0.5)  # deixa a thread fechar a câmera falsa
        for p in self.patches:
            p.stop()

    def test_clipe_e_celular_juntos_abrem_a_camera_uma_vez_so(self):
        fotos = []
        t = threading.Thread(target=lambda: [fotos.append(webcam.capturar_foto()) for _ in range(20)])
        t.start()
        # Codificador falso: abrir o libx264 de verdade às vezes passa da
        # ociosidade de 0,3 s do teste e a câmera fecha/reabre no meio.
        gravador = type("G", (), {"__init__": lambda s, *a: None, "write": lambda s, f: None, "release": lambda s: None})
        with patch.object(webcam, "_GravadorClipe", gravador):
            self.assertTrue(webcam.gravar_clipe(1, _env.FILES_ROOT / "clipe_teste.mp4"))
        t.join()
        self.assertEqual(_CapturaFalsa.abertas, 1)
        self.assertEqual(_CapturaFalsa.max_ao_mesmo_tempo, 1)
        self.assertTrue(all(f is not None for f in fotos))

    def test_camera_fecha_sozinha_e_reabre_no_proximo_pedido(self):
        self.assertIsNotNone(webcam.capturar_foto())
        time.sleep(0.6)
        self.assertEqual(_CapturaFalsa.ao_mesmo_tempo, 0)
        self.assertIsNotNone(webcam.capturar_foto())
        self.assertEqual(_CapturaFalsa.abertas, 2)
        self.assertEqual(_CapturaFalsa.max_ao_mesmo_tempo, 1)

    def test_ao_vivo_manda_tamanho_mais_jpeg_em_sequencia(self):
        gerador = webcam.gerar_ao_vivo()
        for _ in range(3):
            pedaco = next(gerador)
            tamanho = int.from_bytes(pedaco[:4], "big")
            self.assertEqual(len(pedaco), 4 + tamanho)
            self.assertEqual(pedaco[4:6], b"\xff\xd8")  # começo de JPEG
        gerador.close()
        self.assertEqual(_CapturaFalsa.abertas, 1)

    def test_camera_que_nao_abre_devolve_nada(self):
        with patch.object(webcam, "abrir_webcam", side_effect=webcam.WebcamIndisponivelError("x")):
            self.assertIsNone(webcam.capturar_foto())
            self.assertFalse(webcam.gravar_clipe(1, _env.FILES_ROOT / "x.mp4"))
        self.assertFalse((_env.FILES_ROOT / "x.mp4").exists())


if __name__ == "__main__":
    unittest.main()
