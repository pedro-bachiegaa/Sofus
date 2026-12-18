from tests import _env  # noqa: F401 — precisa vir antes de qualquer import do Sofos

import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import historico


def _download(minutos_atras: int):
    quando = datetime.now(timezone.utc) - timedelta(minutes=minutos_atras)
    return [{"tipo": "vídeo", "site": "Instagram", "pasta": "Videos/Instagram",
             "arquivos": "a.mp4", "created_at": quando.isoformat()}]


class OndeEstaTest(unittest.TestCase):
    def test_logo_depois_de_baixar(self):
        with mock.patch.object(historico, "get_downloads_recentes", return_value=_download(2)):
            for frase in ("onde está", "onde tá?", "cadê o vídeo?", "onde você salvou?"):
                self.assertTrue(historico.eh_pergunta_sobre_downloads(frase), frase)
            for frase in ("onde está meu pai?", "onde eu estou?", "cadê o ônibus?"):
                self.assertFalse(historico.eh_pergunta_sobre_downloads(frase), frase)

    def test_bem_depois_so_se_disser_o_que(self):
        with mock.patch.object(historico, "get_downloads_recentes", return_value=_download(120)):
            self.assertFalse(historico.eh_pergunta_sobre_downloads("onde está?"))
            self.assertTrue(historico.eh_pergunta_sobre_downloads("cadê o vídeo"))

    def test_responde_o_caminho_do_arquivo(self):
        raiz = _env.FILES_ROOT / "videos"
        (raiz / "Instagram").mkdir(parents=True, exist_ok=True)
        (raiz / "Instagram" / "a.mp4").write_bytes(b"x")
        with mock.patch.object(historico, "get_downloads_recentes", return_value=_download(1)), \
                mock.patch.object(historico, "SOFOS_VIDEOS_ROOT", raiz), \
                mock.patch.object(historico.subprocess, "Popen") as abrir:
            self.assertIn("a.mp4", historico.resolver_pergunta_downloads("onde está?"))
            abrir.assert_not_called()
            historico.resolver_pergunta_downloads("onde está?", abrir=True)
            abrir.assert_called_once()


if __name__ == "__main__":
    unittest.main()
