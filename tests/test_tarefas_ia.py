"""Fase 4: 'Próxima ação' sugerida pela IA (tarefas_ia.py). A IA é
simulada — o que se testa é o que acontece em volta dela: não inventar,
guardar até a tarefa mudar, aceitar/ignorar."""

import unittest
from unittest.mock import patch

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

from fastapi import FastAPI
from fastapi.testclient import TestClient

import auth
import db
import tarefas_ia
import tarefas_store
from rotas_tarefas import router


def _limpar():
    tarefas_store.init_tarefas_db()
    tarefas_ia.init_db()
    conn = db.get_connection()
    for tabela in ("tarefas_pessoais", "tarefa_subtarefas", "tarefa_atualizacoes", "tasks", "tarefa_sugestoes"):
        conn.execute(f"DELETE FROM {tabela}")
    conn.commit()
    conn.close()


class IaFalsa:
    """Responde em sequência e conta quantas vezes foi chamada."""

    def __init__(self, *respostas):
        self.respostas = list(respostas)
        self.contextos = []

    def __call__(self, contexto):
        self.contextos.append(contexto)
        return self.respostas.pop(0) if self.respostas else {"sugestao": None, "motivo": None}


class ValidacaoTests(unittest.TestCase):
    CONTEXTO = {"titulo": "Otorrino", "prazo": "20/10 14:30", "subtarefas": [{"texto": "Pedir encaminhamento", "feita": False}]}

    def test_aceita_sugestao_baseada_na_tarefa(self):
        self.assertEqual(
            tarefas_ia.validar({"sugestao": "  Ligar pra clínica antes das 14:30. ", "motivo": "prazo"}, self.CONTEXTO),
            ("Ligar pra clínica antes das 14:30", "prazo"),
        )
        self.assertEqual(tarefas_ia.validar({"sugestao": "ligar pra clínica", "motivo": None}, self.CONTEXTO)[0], "Ligar pra clínica")
        guarda_chuva = {"titulo": "Quero que a de comprar um guarda chuva", "subtarefas": []}
        self.assertEqual(tarefas_ia.validar({"sugestao": "Comprar guarda-chuva", "motivo": None}, guarda_chuva), (None, None))

    def test_descarta_o_que_nao_presta(self):
        casos = [
            None,
            {"sugestao": None, "motivo": None},
            {"sugestao": "", "motivo": "x"},
            {"sugestao": "Ligar no (11) 4002-8922", "motivo": "x"},  # número inventado
            {"sugestao": "Marcar pro dia 25", "motivo": "x"},  # data inventada
            {"sugestao": "pedir encaminhamento", "motivo": "x"},  # já é subtarefa
            {"sugestao": "x" * 200, "motivo": "x"},
            {"sugestao": 42, "motivo": "x"},
            {"sugestao": "Otorrino", "motivo": "x"},  # só repete o título
        ]
        for resposta in casos:
            with self.subTest(resposta=resposta):
                self.assertEqual(tarefas_ia.validar(resposta, self.CONTEXTO), (None, None))


class ProximaAcaoTests(unittest.TestCase):
    def setUp(self):
        _limpar()

    def test_guarda_ate_a_tarefa_mudar(self):
        tid = tarefas_store.criar_tarefa("Limpeza dentista", descricao="Clínica do Dr. Paulo")
        ia = IaFalsa(
            {"sugestao": "Ligar pra clínica do Dr. Paulo", "motivo": "descrição"},
            {"sugestao": "Confirmar o horário com a clínica", "motivo": "comentário"},
        )
        with patch.object(tarefas_ia, "_perguntar", ia):
            self.assertEqual(tarefas_ia.proxima_acao(tid)["sugestao"], "Ligar pra clínica do Dr. Paulo")
            self.assertEqual(tarefas_ia.proxima_acao(tid)["sugestao"], "Ligar pra clínica do Dr. Paulo")
            self.assertEqual(len(ia.contextos), 1)  # sem mudança, sem nova chamada

            tarefas_store.adicionar_comentario(tid, "Liguei, pediram pra retornar amanhã")
            self.assertEqual(tarefas_ia.proxima_acao(tid)["sugestao"], "Confirmar o horário com a clínica")
            self.assertEqual(len(ia.contextos), 2)
            self.assertEqual(ia.contextos[1]["atualizacoes"], ["Liguei, pediram pra retornar amanhã"])

    def test_ignorar_esconde_ate_surgir_informacao_nova(self):
        tid = tarefas_store.criar_tarefa("Comprar guarda-chuva")
        ia = IaFalsa({"sugestao": "Ver preços online", "motivo": "x"}, {"sugestao": "Ir na loja", "motivo": "x"})
        with patch.object(tarefas_ia, "_perguntar", ia):
            self.assertIsNotNone(tarefas_ia.proxima_acao(tid))
            tarefas_ia.ignorar(tid)
            self.assertIsNone(tarefas_ia.proxima_acao(tid))
            self.assertEqual(len(ia.contextos), 1)
            tarefas_store.atualizar_tarefa(tid, prioridade="alta")
            self.assertEqual(tarefas_ia.proxima_acao(tid)["sugestao"], "Ir na loja")

    def test_aceitar_vira_subtarefa_com_texto_editado(self):
        tid = tarefas_store.criar_tarefa("Otorrino")
        with patch.object(tarefas_ia, "_perguntar", IaFalsa({"sugestao": "Pedir encaminhamento", "motivo": "x"})):
            tarefas_ia.proxima_acao(tid)
            tarefas_ia.aceitar(tid, "Pedir encaminhamento pro clínico")
            subs = tarefas_store.listar_subtarefas(tid)
            self.assertEqual([s["texto"] for s in subs], ["Pedir encaminhamento pro clínico"])
        # Com subtarefa pendente, ela já é a próxima ação: nem pergunta pra IA.
        ia = IaFalsa({"sugestao": "Marcar consulta com o clínico", "motivo": "x"})
        with patch.object(tarefas_ia, "_perguntar", ia):
            self.assertIsNone(tarefas_ia.proxima_acao(tid))
            self.assertEqual(ia.contextos, [])
            tarefas_store.atualizar_subtarefa(subs[0]["id"], concluida=True)
            self.assertEqual(tarefas_ia.proxima_acao(tid)["sugestao"], "Marcar consulta com o clínico")
            self.assertEqual(ia.contextos[0]["subtarefas"], [{"texto": "Pedir encaminhamento pro clínico", "feita": True}])

    def test_sem_sugestao_concluida_e_ia_fora(self):
        tid = tarefas_store.criar_tarefa("Algo vago")
        with patch.object(tarefas_ia, "_perguntar", IaFalsa({"sugestao": None, "motivo": None})):
            self.assertIsNone(tarefas_ia.proxima_acao(tid))

        outra = tarefas_store.criar_tarefa("Outra")
        with patch.object(tarefas_ia, "_perguntar", lambda contexto: None):
            self.assertIsNone(tarefas_ia.proxima_acao(outra))
        self.assertIsNone(tarefas_ia._guardada(outra))  # IA fora não fica guardado: tenta de novo depois

        ia = IaFalsa({"sugestao": "Nada", "motivo": "x"})
        tarefas_store.concluir_tarefa(tid)
        with patch.object(tarefas_ia, "_perguntar", ia):
            self.assertIsNone(tarefas_ia.proxima_acao(tid))
        self.assertEqual(ia.contextos, [])

        with self.assertRaises(LookupError):
            tarefas_ia.proxima_acao(999)

    def test_groq_fora_cai_pro_ollama_e_depois_desiste(self):
        contexto = {"titulo": "x"}
        with patch.object(tarefas_ia, "_perguntar_groq", side_effect=RuntimeError("429")), patch.object(
            tarefas_ia, "_perguntar_ollama", return_value={"sugestao": "a", "motivo": None}
        ):
            self.assertEqual(tarefas_ia._perguntar(contexto), {"sugestao": "a", "motivo": None})
        with patch.object(tarefas_ia, "_perguntar_groq", side_effect=RuntimeError("429")), patch.object(
            tarefas_ia, "_perguntar_ollama", side_effect=ConnectionError("sem ollama")
        ):
            self.assertIsNone(tarefas_ia._perguntar(contexto))


class RotasTests(unittest.TestCase):
    def setUp(self):
        _limpar()
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[auth.require_auth] = lambda: None
        self.client = TestClient(app)

    def test_fluxo(self):
        tid = self.client.post("/api/tarefas", json={"titulo": "Otorrino"}).json()["id"]
        with patch.object(tarefas_ia, "_perguntar", IaFalsa({"sugestao": "Pedir encaminhamento", "motivo": "título"})):
            r = self.client.get(f"/api/tarefas/{tid}/proxima-acao").json()
            self.assertEqual(r["proxima_acao"], {"sugestao": "Pedir encaminhamento", "motivo": "título"})
            r = self.client.post(f"/api/tarefas/{tid}/proxima-acao/aceitar", json={})
            self.assertEqual(r.json()["subtarefas"][0]["texto"], "Pedir encaminhamento")
            self.assertIsNone(self.client.get(f"/api/tarefas/{tid}/proxima-acao").json()["proxima_acao"])
        self.assertEqual(self.client.get("/api/tarefas/999/proxima-acao").status_code, 404)
        outra = self.client.post("/api/tarefas", json={"titulo": "Outra"}).json()["id"]
        self.assertEqual(self.client.post(f"/api/tarefas/{outra}/proxima-acao/ignorar").status_code, 404)


if __name__ == "__main__":
    unittest.main()
