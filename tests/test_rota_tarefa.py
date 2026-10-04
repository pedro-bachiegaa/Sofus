import unittest

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

import rotina
from tarefas import eh_pedido_de_tarefa


class RotaTarefaTests(unittest.TestCase):
    def test_perguntas_e_pedidos_de_ajuda_vao_pro_chat(self):
        for texto in [
            # transcrições reais de 2026-10-04
            "eu preciso de um comando que funciona para eu conseguir configurar o Windows sem necessidade de "
            "internet. Eu sei que você apertando o cheat at 10, ele libera o promise de comando e eu posso "
            "colocar um comando que ele vai iniciar e vai deixar o lugar do PC sem internet",
            "eu estou baixando o windows e preciso configurar ele sem internet, sei que tem um comando que "
            "pode digitar e ele libera para não logar lá internet",
            "eu estou baixando o windows e preciso configurar ele sem internet, sei que tem um comando que "
            "pode digitar e ele libera para não logar sem internet, eu sei que tem um comando pra isso e "
            "preciso daber qual é esse comando",
            "Sofos, eu preciso de um comando pra configurar o Windows sem internet",
            "pode pesquisar na internet o preço do dólar?",
            "pesquisa pra mim como trocar a senha do wifi",
            "como faço pra acessar a BIOS?",
        ]:
            with self.subTest(texto=texto[:50]):
                self.assertFalse(eh_pedido_de_tarefa(texto))

    def test_pedidos_de_arquivo_e_site_continuam_na_rota_de_tarefa(self):
        for texto in [
            "abre a pasta downloads",
            "busca o arquivo apostila arduino",
            "abre o youtube",
            "me ajuda a achar o arquivo do trabalho",  # ajuda, mas com arquivo de verdade
            "manda o arquivo relatorio por e-mail",
        ]:
            with self.subTest(texto=texto):
                self.assertTrue(eh_pedido_de_tarefa(texto))


class HorarioDoLembreteTests(unittest.TestCase):
    def test_horario_marcado_ganha_de_outro_numero_na_frase(self):
        from datetime import datetime

        from lembretes import interpretar_pedido

        agora = datetime(2026, 10, 4, 10, 0)
        casos = {
            # transcrição real (2026-10-04) que virou 02:00
            '"Sofos, me lembra de comprar pão e..." (espera uns 2 segundos) "...leite amanhã às 8 da manhã': (8, 0),
            "me lembra de pagar 2 contas amanhã às 8": (8, 0),
            "me lembra de tomar 2 comprimidos às 21:30": (21, 30),
            "me lembra de ligar pro dentista às 15h": (15, 0),
            "me lembra 14:30 de levar as 3 caixas": (14, 30),
            "me lembra de levar as 3 caixas às 8": (8, 0),
        }
        for frase, (hora, minuto) in casos.items():
            with self.subTest(frase=frase[:40]):
                quando, _ = interpretar_pedido(frase, agora)
                self.assertEqual((quando.hour, quando.minute), (hora, minuto))


class RespostaDaRotinaTests(unittest.TestCase):
    def test_conversa_comprida_nao_responde_a_pergunta_da_rotina(self):
        conversa = (
            "Ele está executando uma tarefa aqui, aí ele está, inclusive ele está pesquisando Ele estava com "
            "outro computador Ele estava com o ovo, mas agora ele voltou para esse, uma vez ele vai mudar de "
            "novo Não sei de onde vai ficar nesse Eu acho que não É, eu coloquei só dois né?"
        )
        rotina._pendencia_aberta = rotina._PendenciaAberta(data="2026-10-02", item_ids=["sex_escola"])
        try:
            self.assertFalse(rotina.eh_resposta_a_pendencia(conversa))
            self.assertTrue(rotina.eh_resposta_a_pendencia("não, não fui hoje"))
        finally:
            rotina._pendencia_aberta = None


if __name__ == "__main__":
    unittest.main()
