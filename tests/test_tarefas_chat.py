"""Fase 5: gerenciar tarefas pelo chat (tarefas_chat.py). O Groq é
simulado — o que se testa é o roteamento, achar a tarefa certa (ou
perguntar), o que cada ferramenta faz e a confirmação de excluir."""

import unittest
from datetime import datetime
from unittest.mock import patch

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

import context_manager
import db
import permissions
import tarefas_chat
import tarefas_pessoais
import tarefas_store
import tools_registry

AGORA = datetime(2026, 10, 12, 11, 0)  # segunda-feira


def _limpar():
    db.init_db()
    tarefas_store.init_tarefas_db()
    conn = db.get_connection()
    for tabela in ("tarefas_pessoais", "tarefa_subtarefas", "tarefa_atualizacoes", "tasks", "tarefa_dependencias"):
        conn.execute(f"DELETE FROM {tabela}")
    conn.commit()
    conn.close()
    context_manager.clear_context()
    permissions._pendente = None


class RoteamentoTests(unittest.TestCase):
    def test_pedidos_de_gerenciar_vao_pro_tarefas_chat(self):
        for frase in (
            "cria uma tarefa para marcar consulta no otorrino",
            "coloca essa tarefa como prioridade alta",
            "adiciona uma atualização na tarefa do otorrino dizendo que a clínica pediu encaminhamento",
            "o que falta na tarefa do otorrino?",
            "quais tarefas estão atrasadas?",
            "marca a subtarefa ligar para a clínica como concluída",
            "resume o andamento da tarefa da formatura",
            "me lembra dessa tarefa amanhã às 9h",
            "exclui a tarefa do cabo do HD",
            "muda o prazo da tarefa do dentista pra sexta",
            "quais tarefas eu tenho pra hoje?",
        ):
            with self.subTest(frase=frase):
                self.assertTrue(tarefas_chat.eh_pedido_de_gerenciar_tarefa(frase))

    def test_o_que_ja_funcionava_continua_onde_estava(self):
        for frase in (
            "cria uma tarefa de levar o carro amanhã às 19h",  # tasks.py (tem data)
            "cancela a tarefa 5",  # tasks.py
            "quais tarefas agendadas eu tenho",  # tasks.py
            "adiciona comprar ração na lista",  # lista
            "o que falta na lista?",
            "quais tarefas eu tenho?",
            "marca levar o lixo como feito",
            "me lembra amanhã às 9h de ligar pro dentista",  # lembrete comum
            "bom dia",
        ):
            with self.subTest(frase=frase):
                self.assertFalse(tarefas_chat.eh_pedido_de_gerenciar_tarefa(frase))

    def test_lista_antiga_nao_engole_mais_pedido_de_gerenciar(self):
        # Antes da fase 5 isto virava uma tarefa nova "essa como prioridade alta".
        frase = "coloca essa tarefa como prioridade alta"
        self.assertTrue(tarefas_pessoais.eh_pedido_de_adicionar_tarefa(frase))  # a regex antiga ainda casaria...
        self.assertTrue(tarefas_chat.eh_pedido_de_gerenciar_tarefa(frase))  # ...mas esta vem antes


class AcharTarefaTests(unittest.TestCase):
    def setUp(self):
        _limpar()
        self.otorrino = tarefas_store.criar_tarefa("Otorrino")
        self.consulta = tarefas_store.criar_tarefa("Marcar consulta no otorrinolaringologista")
        self.dentista = tarefas_store.criar_tarefa("Limpeza dentista")
        self.dentista2 = tarefas_store.criar_tarefa("Pagar dentista")

    def test_numero_nome_e_contexto(self):
        self.assertEqual(tarefas_chat.achar_tarefa("7")[0], None)
        self.assertEqual(tarefas_chat.achar_tarefa(f"#{self.dentista}")[0]["id"], self.dentista)
        self.assertEqual(tarefas_chat.achar_tarefa("limpeza")[0]["id"], self.dentista)
        self.assertEqual(tarefas_chat.achar_tarefa("da limpeza do dentista")[0]["id"], self.dentista)
        # nome exato ganha de quem só contém a palavra
        self.assertEqual(tarefas_chat.achar_tarefa("otorrino")[0]["id"], self.otorrino)

        tarefa, erro = tarefas_chat.achar_tarefa("essa")
        self.assertIsNone(tarefa)
        self.assertIn("qual tarefa", erro)
        tarefas_chat.consultar_tarefa("limpeza")  # vira "essa tarefa"
        self.assertEqual(tarefas_chat.achar_tarefa("essa")[0]["id"], self.dentista)
        self.assertEqual(tarefas_chat.achar_tarefa("")[0]["id"], self.dentista)

    def test_ambiguo_pergunta_e_inexistente_avisa(self):
        tarefa, erro = tarefas_chat.achar_tarefa("dentista")
        self.assertIsNone(tarefa)
        self.assertIn("qual delas", erro)
        self.assertIn(f"#{self.dentista}", erro)
        self.assertIn(f"#{self.dentista2}", erro)
        self.assertIn("Não achei", tarefas_chat.achar_tarefa("passaporte")[1])

    def test_acha_concluida_se_nao_houver_pendente(self):
        feita = tarefas_store.criar_tarefa("Renovar passaporte")
        tarefas_store.concluir_tarefa(feita)
        self.assertEqual(tarefas_chat.achar_tarefa("passaporte")[0]["id"], feita)


class PrazoTests(unittest.TestCase):
    def test_formatos(self):
        casos = {
            "sexta": "2026-10-16",
            "amanhã 14h": "2026-10-13T14:00",
            "20/10": "2026-10-20",
            "20/10 9h": "2026-10-20T09:00",
            "ontem": "2026-10-11",  # prazo pode ficar no passado
            "10/10": "2026-10-10",
            "hoje às 18h": "2026-10-12T18:00",
            "daqui a 3 dias": "2026-10-15",
            "sem prazo": None,
        }
        for texto, esperado in casos.items():
            with self.subTest(texto=texto):
                self.assertEqual(tarefas_chat.prazo_do_texto(texto, AGORA), esperado)
        for ruim in ("toda segunda", "qualquer coisa", "31/02"):
            with self.subTest(texto=ruim), self.assertRaises(ValueError):
                tarefas_chat.prazo_do_texto(ruim, AGORA)


class FerramentasTests(unittest.TestCase):
    def setUp(self):
        _limpar()

    def test_criar_editar_comentar_consultar(self):
        r = tarefas_chat.criar_tarefa("marcar otorrino", prioridade="alta", categoria="Saúde", prazo="20/10")
        tid = tarefas_store.listar_tarefas()[0]["id"]
        self.assertEqual(r, f"Tarefa #{tid} criada: Marcar otorrino (prazo 20/10, prioridade alta, Saúde).")

        r = tarefas_chat.editar_tarefa("essa", prioridade="baixa", status="em andamento")
        self.assertEqual(r, f"Tarefa #{tid} (Marcar otorrino): status em andamento, prioridade baixa.")
        self.assertEqual(tarefas_chat.editar_tarefa("essa", prazo="sem prazo"), f"Tarefa #{tid} (Marcar otorrino): prazo sem prazo.")
        self.assertIn("Não entendi o prazo", tarefas_chat.editar_tarefa("essa", prazo="algum dia"))

        tarefas_chat.comentar_tarefa("otorrino", "Clínica pediu encaminhamento")
        tarefas_chat.adicionar_subtarefa("otorrino", "Pedir encaminhamento ao clínico")
        r = tarefas_chat.consultar_tarefa("otorrino")
        self.assertIn("em andamento", r)
        self.assertIn("Falta: Pedir encaminhamento ao clínico", r)
        self.assertIn("Última atualização: ", r)
        self.assertIn("Clínica pediu encaminhamento", r)

        r = tarefas_chat.editar_tarefa("otorrino", status="concluida")
        self.assertEqual(r, f"Tarefa #{tid} (Marcar otorrino): concluída.")

    def test_listar_com_filtros(self):
        atrasada = tarefas_store.criar_tarefa("Ligar dentista", prazo="2020-01-01")
        tarefas_store.criar_tarefa("Renovar CNH", prioridade="alta")
        self.assertEqual(tarefas_chat.listar_tarefas("atrasadas"), f"1 tarefa atrasada: #{atrasada} Ligar dentista (atrasada desde 01/01).")
        self.assertTrue(tarefas_chat.listar_tarefas().startswith("2 tarefas pendentes: "))
        self.assertTrue(tarefas_chat.listar_tarefas("alta").startswith("1 tarefa de prioridade alta"))
        self.assertEqual(tarefas_chat.listar_tarefas("bloqueadas"), "Nenhuma tarefa bloqueada.")
        tarefas_store.concluir_tarefa(atrasada)
        self.assertEqual(tarefas_chat.listar_tarefas("atrasadas"), "Nenhuma tarefa atrasada.")
        self.assertIn("Ligar dentista", tarefas_chat.listar_tarefas("concluidas"))

    def test_concluir_subtarefa_procura_em_todas_as_tarefas(self):
        a = tarefas_store.criar_tarefa("Otorrino")
        b = tarefas_store.criar_tarefa("Dentista")
        tarefas_store.adicionar_subtarefa(a, "Ligar para a clínica")
        tarefas_store.adicionar_subtarefa(b, "Ligar para o consultório")
        self.assertIn("qual?", tarefas_chat.concluir_subtarefa("ligar"))
        r = tarefas_chat.concluir_subtarefa("ligar pra clínica")
        self.assertEqual(r, f"Subtarefa \"Ligar para a clínica\" concluída na tarefa #{a} (Otorrino). Era a última subtarefa dela.")
        # Já feita: "ligar" ainda bate com a do dentista, mas só vira sugestão.
        r = tarefas_chat.concluir_subtarefa("ligar pra clínica")
        self.assertIn("Você quis dizer: \"Ligar para o consultório\"", r)
        self.assertEqual(tarefas_store.listar_subtarefas(b)[0]["concluida"], 0)
        self.assertIn("reaberta", tarefas_chat.concluir_subtarefa("ligar pra clínica", concluida=False))

    def test_lista_antiga_marca_subtarefa_quando_nao_acha_tarefa(self):
        a = tarefas_store.criar_tarefa("Otorrino")
        tarefas_store.adicionar_subtarefa(a, "Pedir encaminhamento")
        r = tarefas_pessoais.resolver_concluir_tarefa("marca pedir encaminhamento como feito")
        self.assertIn("Subtarefa \"Pedir encaminhamento\" concluída", r)
        self.assertEqual(tarefas_store.listar_subtarefas(a)[0]["concluida"], 1)

    def test_lembrar_tarefa(self):
        tarefas_store.criar_tarefa("Otorrino")
        r = tarefas_chat.lembrar_tarefa("otorrino", "20/10 14h")
        self.assertTrue(r.endswith("20/10 14:00."), r)
        self.assertIn("Não entendi quando", tarefas_chat.lembrar_tarefa("otorrino", "um dia"))


class ResolverPedidoTests(unittest.TestCase):
    """O caminho inteiro, com o modelo simulado escolhendo a ferramenta."""

    def setUp(self):
        _limpar()
        self.tid = tarefas_store.criar_tarefa("Guarda-chuva")

    def test_executa_o_que_o_modelo_escolheu(self):
        with patch("groq_client.escolher_ferramenta", return_value=("editar_tarefa", {"tarefa": "guarda-chuva", "prioridade": "alta", "titulo": ""})):
            r = tarefas_chat.resolver_pedido("coloca a tarefa do guarda-chuva como prioridade alta")
        self.assertEqual(r, f"Tarefa #{self.tid} (Guarda-chuva): prioridade alta.")  # titulo "" ignorado

    def test_excluir_pede_confirmacao_e_fixa_a_tarefa(self):
        outra = tarefas_store.criar_tarefa("Outra coisa")
        tarefas_chat.consultar_tarefa("guarda-chuva")  # "essa" = guarda-chuva
        with patch("groq_client.escolher_ferramenta", return_value=("excluir_tarefa", {"tarefa": "essa"})):
            with self.assertRaises(permissions.PrecisaConfirmacao) as pedido:
                tarefas_chat.resolver_pedido("exclui essa tarefa")
        self.assertIn(f"excluir a tarefa #{self.tid} (Guarda-chuva)", pedido.exception.mensagem)
        self.assertIsNotNone(tarefas_store.obter_tarefa(self.tid))  # ainda não excluiu

        tarefas_chat.consultar_tarefa("outra")  # contexto muda antes do "sim"
        self.assertEqual(permissions.confirmar_pendente(), f"Tarefa #{self.tid} (Guarda-chuva) excluída.")
        self.assertIsNone(tarefas_store.obter_tarefa(self.tid))
        self.assertIsNotNone(tarefas_store.obter_tarefa(outra))

    def test_excluir_ambiguo_nem_pede_confirmacao(self):
        tarefas_store.criar_tarefa("Guarda-chuva novo")
        tarefas_store.criar_tarefa("Guarda-chuva da escola")
        with patch("groq_client.escolher_ferramenta", return_value=("excluir_tarefa", {"tarefa": "chuva"})):
            r = tarefas_chat.resolver_pedido("exclui a tarefa da chuva")
        self.assertIn("qual delas", r)
        self.assertFalse(permissions.tem_pendente())
        with patch("groq_client.escolher_ferramenta", return_value=("excluir_tarefa", {"tarefa": "guarda chuva roxo"})):
            r = tarefas_chat.resolver_pedido("exclui a tarefa do guarda chuva roxo")
        self.assertIn("Você quis dizer", r)  # parcial nunca vira exclusão
        self.assertFalse(permissions.tem_pendente())

    def test_groq_fora_resposta_honesta_e_tenta_o_outro_modelo(self):
        modelos = []

        def falha(mensagens, schemas, modelo):
            modelos.append(modelo)
            raise RuntimeError("429")

        with patch("groq_client.escolher_ferramenta", falha):
            r = tarefas_chat.resolver_pedido("o que falta na tarefa do guarda-chuva?")
        self.assertIn("Não consegui falar com a IA", r)
        self.assertEqual(modelos, list(tarefas_chat.MODELOS))

    def test_ferramentas_de_tarefa_fora_do_chat_livre(self):
        nomes = {s["function"]["name"] for s in tools_registry.SCHEMAS}
        self.assertFalse(nomes & set(tarefas_chat.FERRAMENTAS))
        self.assertTrue(set(tarefas_chat.FERRAMENTAS) <= set(tools_registry.REGISTRO))


if __name__ == "__main__":
    unittest.main()
