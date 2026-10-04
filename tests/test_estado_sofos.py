import threading
import time
import unittest

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

from estado_sofos import Estado, GerenciadorEstado, estado_do_status


class EstadoDoStatusTests(unittest.TestCase):
    def test_textos_de_status_do_widget(self):
        casos = {
            "Pensando...": Estado.THINKING,
            "Executando tarefa...": Estado.WORKING,
            "Falando com o Spotify...": Estado.WORKING,
            "Aguardando confirmação...": Estado.WAITING,
            "Erro ao consultar a agenda.": Estado.ERROR,
            "🎤 Ouvindo...": Estado.LISTENING,
        }
        for texto, esperado in casos.items():
            with self.subTest(texto=texto):
                self.assertIs(estado_do_status(texto, Estado.IDLE), esperado)

    def test_pronto_depois_de_trabalhar_e_sucesso(self):
        self.assertIs(estado_do_status("Pronto.", Estado.WORKING), Estado.SUCCESS)
        self.assertIs(estado_do_status("Pronto.", Estado.LONG), Estado.SUCCESS)

    def test_pronto_sem_trabalho_antes_e_idle(self):
        self.assertIs(estado_do_status("Pronto.", Estado.LISTENING), Estado.IDLE)

    def test_pronto_nao_apaga_erro(self):
        self.assertIs(estado_do_status("Pronto.", Estado.ERROR), Estado.ERROR)


class GerenciadorEstadoTests(unittest.TestCase):
    def _gerenciador(self, **kw):
        g = GerenciadorEstado(**kw)
        vistos = []
        g.observar(lambda e, d: vistos.append(e))
        return g, vistos

    def _esperar(self, g, estado, timeout=3.0):
        fim = time.monotonic() + timeout
        while time.monotonic() < fim:
            if g.atual is estado:
                return True
            time.sleep(0.05)
        return False

    def test_observador_recebe_estado_atual_e_mudancas(self):
        g, vistos = self._gerenciador()
        g.definir(Estado.THINKING)
        g.definir(Estado.THINKING)  # repetido não avisa de novo
        self.assertEqual(vistos, [Estado.IDLE, Estado.THINKING])

    def test_sucesso_volta_pra_idle_sozinho(self):
        g, _ = self._gerenciador(sucesso_segundos=0.3)
        g.definir(Estado.SUCCESS)
        self.assertTrue(self._esperar(g, Estado.IDLE))

    def test_erro_volta_pra_idle_sozinho(self):
        g, _ = self._gerenciador(erro_segundos=0.3)
        g.definir(Estado.ERROR)
        self.assertTrue(self._esperar(g, Estado.IDLE))

    def test_trabalho_demorado_vira_longo_e_mantem_detalhe(self):
        g, _ = self._gerenciador(longo_apos_segundos=0.3)
        detalhes = []
        g.observar(lambda e, d: detalhes.append((e, d)))
        g.definir(Estado.WORKING, "Falando com o Spotify...")
        self.assertTrue(self._esperar(g, Estado.LONG))
        self.assertIn((Estado.LONG, "Falando com o Spotify..."), detalhes)

    def test_longo_continua_longo_com_novo_passo(self):
        g, _ = self._gerenciador(longo_apos_segundos=0.3)
        g.definir(Estado.WORKING)
        self.assertTrue(self._esperar(g, Estado.LONG))
        g.definir(Estado.WORKING, "Executando...")
        self.assertIs(g.atual, Estado.LONG)

    def test_idle_parado_dorme_e_acordar_volta(self):
        g, _ = self._gerenciador(dormir_apos_segundos=0.3)
        self.assertTrue(self._esperar(g, Estado.SLEEPING))
        g.acordar()
        self.assertIs(g.atual, Estado.IDLE)

    def test_definir_de_varias_threads(self):
        g, _ = self._gerenciador()
        estados = [Estado.THINKING, Estado.WORKING, Estado.SPEAKING, Estado.IDLE]
        threads = [
            threading.Thread(target=lambda e=e: [g.definir(e) for _ in range(200)])
            for e in estados
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertIn(g.atual, estados)


class MomentosDoMascoteTests(unittest.TestCase):
    """Livro, celular, alerta, não entendi, brava, animada."""

    def test_pronto_nao_apaga_reacao_momentanea(self):
        for reacao in (Estado.ALERT, Estado.MOBILE, Estado.CONFUSED, Estado.BLOCKED, Estado.EXCITED):
            with self.subTest(reacao=reacao):
                self.assertIs(estado_do_status("Pronto.", reacao), reacao)

    def test_estudo_termina_em_sucesso(self):
        self.assertIs(estado_do_status("Pronto.", Estado.STUDYING), Estado.SUCCESS)

    def test_reacao_momentanea_volta_sozinha_pro_normal(self):
        g = GerenciadorEstado()
        g._duracoes[Estado.EXCITED] = (0.3, Estado.IDLE)
        g.definir(Estado.EXCITED)
        fim = time.monotonic() + 3
        while time.monotonic() < fim and g.atual is not Estado.IDLE:
            time.sleep(0.05)
        self.assertIs(g.atual, Estado.IDLE)

    def test_reacao_de_fora_nao_atropela_o_sofos_ocupado(self):
        g = GerenciadorEstado()
        for ocupado in (Estado.THINKING, Estado.WORKING, Estado.LISTENING, Estado.SPEAKING, Estado.WAITING):
            with self.subTest(ocupado=ocupado):
                g.definir(ocupado)
                g.definir_se_livre(Estado.ALERT)
                self.assertIs(g.atual, ocupado)
        g.definir(Estado.IDLE)
        g.definir_se_livre(Estado.MOBILE)
        self.assertIs(g.atual, Estado.MOBILE)


if __name__ == "__main__":
    unittest.main()
