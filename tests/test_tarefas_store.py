import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

from fastapi import FastAPI
from fastapi.testclient import TestClient

import auth
import db
import tarefas_pessoais
import tarefas_store
import tasks
from rotas_tarefas import router


def _limpar():
    tarefas_store.init_tarefas_db()
    conn = db.get_connection()
    for tabela in ("tarefas_pessoais", "tarefa_subtarefas", "tarefa_atualizacoes", "tasks"):
        conn.execute(f"DELETE FROM {tabela}")
    conn.commit()
    conn.close()


def _tipos_timeline(tarefa_id):
    return [(i["tipo"], (i["dados"] or {}).get("tipo")) for i in tarefas_store.timeline(tarefa_id)]


class MigracaoTests(unittest.TestCase):
    """Banco no formato de antes (lista só com texto/concluida + agendadas
    soltas em `tasks`) — nada pode sumir e nada pode duplicar."""

    def test_banco_antigo_vira_lista_unica_sem_perder_nada(self):
        caminho = Path(tempfile.mkdtemp()) / "antigo.db"
        with patch.object(db, "DB_PATH", str(caminho)), patch.object(tarefas_store, "_schema_pronto", False):
            conn = db.get_connection()
            conn.execute(
                "CREATE TABLE tarefas_pessoais (id INTEGER PRIMARY KEY AUTOINCREMENT, texto TEXT NOT NULL, "
                "criado_em TEXT NOT NULL, concluida INTEGER NOT NULL DEFAULT 0)"
            )
            conn.execute("INSERT INTO tarefas_pessoais (texto, criado_em) VALUES ('comprar ração', '2026-10-01T10:00:00+00:00')")
            conn.execute(
                "INSERT INTO tarefas_pessoais (texto, criado_em, concluida) VALUES ('levar o lixo', '2026-10-02T10:00:00+00:00', 1)"
            )
            conn.commit()
            conn.close()
            unica = db.criar_task(title="levar o carro", due_at="2026-10-20T19:00:00", priority="high")
            recorrente = db.criar_task(title="tomar remédio", due_at="2026-10-12T08:00:00", recurrence='{"tipo": "diaria"}')
            concluida = db.criar_task(title="já foi", due_at="2026-10-01T08:00:00")
            db.marcar_task_concluida(concluida, "2026-10-01T08:00:00")

            self.assertEqual(tarefas_store.vincular_agendadas_soltas(), 2)
            self.assertEqual(tarefas_store.vincular_agendadas_soltas(), 0)  # idempotente

            todas = {t["titulo"]: t for t in tarefas_store.listar_tarefas(incluir_concluidas=True)}
            self.assertEqual(set(todas), {"comprar ração", "levar o lixo", "levar o carro", "tomar remédio"})
            self.assertEqual(todas["comprar ração"]["status"], "a_fazer")
            self.assertEqual(todas["levar o lixo"]["status"], "concluida")
            self.assertEqual(todas["levar o carro"]["prioridade"], "alta")
            self.assertEqual(todas["levar o carro"]["prazo"], "2026-10-20T19:00")
            self.assertEqual(todas["levar o carro"]["lembrete"]["id"], unica)
            self.assertIsNone(todas["tomar remédio"]["prazo"])
            self.assertEqual(todas["tomar remédio"]["lembrete"]["id"], recorrente)
            # texto antigo continua intacto na coluna original
            self.assertEqual(todas["comprar ração"]["criado_em"], "2026-10-01T10:00:00+00:00")
            for t in todas.values():
                self.assertEqual(_tipos_timeline(t["id"])[0], ("evento", "criada"))


class TarefaTests(unittest.TestCase):
    def setUp(self):
        _limpar()

    def test_cada_mudanca_vira_evento_e_concluir_cancela_lembretes(self):
        tid = tarefas_store.criar_tarefa("Marcar otorrino")
        task_id = db.criar_task(title="Marcar otorrino", due_at="2099-01-01T09:00:00", tarefa_id=tid)
        tarefas_store.atualizar_tarefa(tid, prioridade="alta", status="em_andamento", prazo="2099-01-02")
        tarefas_store.atualizar_tarefa(tid, prioridade="alta")  # sem mudança: sem evento
        tarefas_store.concluir_tarefa(tid)

        tipos = [d for _, d in _tipos_timeline(tid)]
        self.assertEqual(tipos.count("prioridade"), 1)
        self.assertIn("prazo", tipos)
        self.assertIn("lembrete_cancelado", tipos)
        self.assertEqual(db.obter_task(task_id)["status"], "cancelled")
        tarefa = tarefas_store.obter_tarefa(tid)
        self.assertIsNotNone(tarefa["concluida_em"])
        self.assertEqual(tarefas_store.listar_tarefas(), [])

        tarefas_store.atualizar_tarefa(tid, status="a_fazer")
        self.assertIsNone(tarefas_store.obter_tarefa(tid)["concluida_em"])
        self.assertIn("Tarefa reaberta", tarefas_store.timeline(tid)[-1]["texto"])

    def test_edicoes_seguidas_do_mesmo_campo_viram_um_evento(self):
        tid = tarefas_store.criar_tarefa("Otorrino")
        tarefas_store.atualizar_tarefa(tid, prazo="2026-10-20")
        tarefas_store.atualizar_tarefa(tid, prazo="2026-10-20T14:30")
        prazos = [i for i in tarefas_store.timeline(tid) if (i["dados"] or {}).get("tipo") == "prazo"]
        self.assertEqual([i["texto"] for i in prazos], ["Prazo definido: 20/10 14:30"])
        tarefas_store.atualizar_tarefa(tid, prazo=None)  # voltou ao que era: some
        self.assertEqual(_tipos_timeline(tid), [("evento", "criada")])

    def test_validacao(self):
        with self.assertRaises(ValueError):
            tarefas_store.criar_tarefa("  ")
        tid = tarefas_store.criar_tarefa("x")
        with self.assertRaises(ValueError):
            tarefas_store.atualizar_tarefa(tid, status="feito")
        with self.assertRaises(ValueError):
            tarefas_store.atualizar_tarefa(tid, prazo="amanhã")
        with self.assertRaises(LookupError):
            tarefas_store.atualizar_tarefa(9999, status="concluida")

    def test_atrasada_com_prazo_so_de_data_vence_no_fim_do_dia(self):
        hoje = datetime(2026, 10, 11, 15, 0)
        self.assertFalse(tarefas_store.esta_atrasada({"status": "a_fazer", "prazo": "2026-10-11"}, hoje))
        self.assertTrue(tarefas_store.esta_atrasada({"status": "a_fazer", "prazo": "2026-10-10"}, hoje))
        self.assertTrue(tarefas_store.esta_atrasada({"status": "a_fazer", "prazo": "2026-10-11T14:00"}, hoje))
        self.assertFalse(tarefas_store.esta_atrasada({"status": "concluida", "prazo": "2026-10-10"}, hoje))

    def test_subtarefas_e_progresso(self):
        tid = tarefas_store.criar_tarefa("Formatura")
        a = tarefas_store.adicionar_subtarefa(tid, "alugar beca")
        tarefas_store.adicionar_subtarefa(tid, "convites")
        tarefas_store.atualizar_subtarefa(a, concluida=True)
        (resumo,) = tarefas_store.listar_tarefas()
        self.assertEqual((resumo["subtarefas_feitas"], resumo["subtarefas_total"]), (1, 2))
        self.assertIn("Subtarefa concluída: alugar beca", [i["texto"] for i in tarefas_store.timeline(tid)])

    def test_comentarios_editaveis_mas_eventos_nao(self):
        tid = tarefas_store.criar_tarefa("Marcar otorrino")
        cid = tarefas_store.adicionar_comentario(tid, "Entrei em contato com a clínica.")
        tarefas_store.editar_comentario(cid, "Liguei pra clínica.")
        comentario = [i for i in tarefas_store.timeline(tid) if i["tipo"] == "comentario"][0]
        self.assertEqual(comentario["texto"], "Liguei pra clínica.")
        self.assertIsNotNone(comentario["editado_em"])

        evento = tarefas_store.timeline(tid)[0]
        with self.assertRaises(LookupError):
            tarefas_store.editar_comentario(evento["id"], "hack")
        tarefas_store.apagar_comentario(cid)
        self.assertEqual([i["tipo"] for i in tarefas_store.timeline(tid)], ["evento"])

    def test_excluir_e_logico(self):
        tid = tarefas_store.criar_tarefa("x")
        tarefas_store.excluir_tarefa(tid)
        self.assertIsNone(tarefas_store.obter_tarefa(tid))
        conn = db.get_connection()
        self.assertIsNotNone(conn.execute("SELECT excluida_em FROM tarefas_pessoais WHERE id = ?", (tid,)).fetchone()[0])
        conn.close()


class ChatTests(unittest.TestCase):
    def setUp(self):
        _limpar()

    def test_tarefa_com_prazo_pelo_chat_entra_na_lista_com_lembrete(self):
        resposta = tasks.resolver_criar_task("cria uma tarefa de levar o carro na oficina amanhã às 19h")
        (tarefa,) = tarefas_store.listar_tarefas()
        self.assertIn(f"#{tarefa['id']}", resposta)
        self.assertTrue(tarefa["prazo"].endswith("T19:00"))
        self.assertEqual(tarefa["lembrete"]["tarefa_id"], tarefa["id"])

    def test_lembrete_disparado_aparece_na_timeline(self):
        tid = tarefas_store.criar_tarefa("tomar remédio")
        db.criar_task(title="tomar remédio", due_at="2000-01-01T08:00:00", tarefa_id=tid)
        tasks.checar_tasks_e_executar()
        self.assertEqual(_tipos_timeline(tid)[-1], ("evento", "lembrete_disparado"))

    def test_cancelar_pelo_numero_da_tarefa(self):
        tasks.resolver_criar_task("cria uma tarefa de pagar o boleto amanhã às 10h")
        (tarefa,) = tarefas_store.listar_tarefas()
        resposta = tasks.resolver_cancelar_task(f"cancela a tarefa {tarefa['id']}")
        self.assertIn("cancelada", resposta)
        self.assertEqual(tarefas_store.listar_tarefas(), [])
        self.assertEqual(tasks.listar_tasks_ativas(), [])

    def test_lista_sem_prazo_pelo_chat(self):
        tarefas_pessoais.resolver_adicionar_tarefa("adiciona comprar ração na lista")
        self.assertIn("comprar ração", tarefas_pessoais.resolver_listar_tarefas())
        self.assertIn("Tirei", tarefas_pessoais.resolver_concluir_tarefa("marca comprar ração como feito"))
        (tarefa,) = tarefas_store.listar_tarefas(incluir_concluidas=True)
        self.assertEqual(tarefa["status"], "concluida")


class RotasTests(unittest.TestCase):
    def setUp(self):
        _limpar()
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[auth.require_auth] = lambda: None
        self.client = TestClient(app)

    def test_fluxo_completo(self):
        r = self.client.post("/api/tarefas", json={"titulo": "Marcar otorrino", "categoria": "Saúde"})
        self.assertEqual(r.status_code, 200)
        tid = r.json()["id"]

        r = self.client.patch(f"/api/tarefas/{tid}", json={"prazo": "2026-10-20T14:30", "status": "bloqueada"})
        self.assertEqual(r.json()["status"], "bloqueada")
        r = self.client.patch(f"/api/tarefas/{tid}", json={"prazo": None})
        self.assertIsNone(r.json()["prazo"])

        r = self.client.post(f"/api/tarefas/{tid}/subtarefas", json={"texto": "pedir encaminhamento"})
        sub = r.json()["subtarefas"][0]
        r = self.client.patch(f"/api/subtarefas/{sub['id']}", json={"concluida": True})
        self.assertEqual(r.json()["subtarefas"][0]["concluida"], 1)

        r = self.client.post(f"/api/tarefas/{tid}/comentarios", json={"texto": "Clínica pediu encaminhamento."})
        self.assertEqual(r.json()["timeline"][-1]["tipo"], "comentario")

        self.assertIn("Saúde", self.client.get("/api/tarefas/categorias").json())
        self.assertEqual(len(self.client.get("/api/tarefas").json()), 1)

    def test_erros_viram_status_http(self):
        self.assertEqual(self.client.post("/api/tarefas", json={"titulo": ""}).status_code, 400)
        self.assertEqual(self.client.get("/api/tarefas/999").status_code, 404)
        self.assertEqual(self.client.patch("/api/tarefas/999", json={"status": "concluida"}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
