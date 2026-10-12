"""Fase 3 do gerenciador de tarefas: lembretes pela tela da tarefa,
anexos, dependências e o resumo das urgentes ao longo do dia."""

import json
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

from fastapi import FastAPI
from fastapi.testclient import TestClient

import auth
import db
import tarefas_avisos
import tarefas_store
import tasks
from rotas_tarefas import router

AGORA = datetime(2026, 10, 12, 11, 0)  # segunda-feira


def _limpar():
    db.init_db()  # tabela messages (o resumo vai pro chat)
    tarefas_store.init_tarefas_db()
    tarefas_avisos._init()
    conn = db.get_connection()
    for tabela in (
        "tarefas_pessoais", "tarefa_subtarefas", "tarefa_atualizacoes", "tasks",
        "tarefa_anexos", "tarefa_dependencias", "tarefa_avisos_enviados",
    ):
        conn.execute(f"DELETE FROM {tabela}")
    conn.commit()
    conn.close()


def _textos_timeline(tarefa_id):
    return [i["texto"] for i in tarefas_store.timeline(tarefa_id)]


class InterpretarQuandoTests(unittest.TestCase):
    def test_formatos_aceitos(self):
        casos = {
            "amanhã 14h": (datetime(2026, 10, 13, 14, 0), None, "time"),
            "amanhã às 14h": (datetime(2026, 10, 13, 14, 0), None, "time"),
            "20/10 9h": (datetime(2026, 10, 20, 9, 0), None, "time"),
            "20/10": (datetime(2026, 10, 20, 9, 0), None, "time"),
            "05/01 10h": (datetime(2027, 1, 5, 10, 0), None, "time"),  # já passou este ano
            "2026-10-15T08:30": (datetime(2026, 10, 15, 8, 30), None, "time"),
            "sexta 10h": (datetime(2026, 10, 16, 10, 0), None, "time"),
            "daqui a 2 horas": (datetime(2026, 10, 12, 13, 0), None, "time"),
        }
        for texto, (quando, recorrencia, gatilho) in casos.items():
            with self.subTest(texto=texto):
                campos = tasks.interpretar_quando(texto, AGORA)
                self.assertEqual(datetime.fromisoformat(campos["due_at"]), quando)
                self.assertEqual(campos["recurrence"], recorrencia)
                self.assertEqual(campos["trigger_type"], gatilho)

    def test_recorrente_e_evento(self):
        campos = tasks.interpretar_quando("toda segunda 8h", AGORA)
        self.assertEqual(json.loads(campos["recurrence"]), {"tipo": "semanal", "dias_semana": [0]})
        self.assertEqual(datetime.fromisoformat(campos["due_at"]), datetime(2026, 10, 19, 8, 0))

        campos = tasks.interpretar_quando("todo dia", AGORA)
        self.assertEqual(json.loads(campos["recurrence"]), {"tipo": "diaria"})
        self.assertEqual(datetime.fromisoformat(campos["due_at"]), datetime(2026, 10, 13, 9, 0))

        campos = tasks.interpretar_quando("quando eu chegar em casa", AGORA)
        self.assertEqual(campos["trigger_type"], "event")
        self.assertEqual(json.loads(campos["trigger_data"]), {"evento": "chegada", "local": "casa", "recorrente": False})

    def test_erros(self):
        for texto in ("", "qualquer coisa", "2026-10-01T10:00", "31/02 10h"):
            with self.subTest(texto=texto), self.assertRaises(ValueError):
                tasks.interpretar_quando(texto, AGORA)


class LembretesDaTarefaTests(unittest.TestCase):
    def setUp(self):
        _limpar()

    def test_criar_reagendar_cancelar_aparecem_na_timeline(self):
        tid = tarefas_store.criar_tarefa("Ligar pro dentista", prioridade="alta")
        task_id = tasks.criar_lembrete_da_tarefa(tid, "20/10 14h")
        task = db.obter_task(task_id)
        self.assertEqual(task["tarefa_id"], tid)
        self.assertEqual(task["priority"], "high")
        self.assertEqual(task["title"], "Ligar pro dentista")

        tasks.reagendar_lembrete(task_id, "21/10 9h")
        self.assertEqual(db.obter_task(task_id)["due_at"][:16], "2026-10-21T09:00")

        tasks.cancelar_lembrete_da_tarefa(task_id)
        self.assertEqual(db.obter_task(task_id)["status"], "cancelled")
        self.assertEqual(tarefas_store.detalhe_tarefa(tid)["lembretes"], [])

        textos = _textos_timeline(tid)
        self.assertIn("Lembrete criado: 20/10 14:00", textos)
        self.assertIn("Lembrete reagendado: 20/10 14:00 → 21/10 09:00", textos)
        self.assertIn("Lembrete cancelado: 21/10 09:00", textos)

        with self.assertRaises(LookupError):
            tasks.reagendar_lembrete(task_id, "22/10 9h")  # já cancelado

    def test_renomear_tarefa_renomeia_o_aviso(self):
        tid = tarefas_store.criar_tarefa("Ligar dentista")
        task_id = tasks.criar_lembrete_da_tarefa(tid, "20/10 14h")
        tarefas_store.atualizar_tarefa(tid, titulo="Ligar pro dentista Dr. Paulo")
        self.assertEqual(db.obter_task(task_id)["title"], "Ligar pro dentista Dr. Paulo")

    def test_tarefa_concluida_nao_ganha_lembrete(self):
        tid = tarefas_store.criar_tarefa("Feita")
        tarefas_store.concluir_tarefa(tid)
        with self.assertRaises(ValueError):
            tasks.criar_lembrete_da_tarefa(tid, "20/10 14h")

    def test_tarefa_criada_pelo_chat_registra_o_lembrete(self):
        tasks.resolver_criar_task("cria uma tarefa de levar o carro amanhã às 19h")
        tid = tarefas_store.listar_tarefas()[0]["id"]
        self.assertTrue(any(t.startswith("Lembrete criado:") for t in _textos_timeline(tid)))


class AnexosTests(unittest.TestCase):
    def setUp(self):
        _limpar()

    def test_arquivo_e_link_na_tarefa(self):
        tid = tarefas_store.criar_tarefa("Exame")
        aid = tarefas_store.adicionar_anexo_arquivo(tid, "../pedido médico?.pdf", b"%PDF-1", "application/pdf")
        anexo = tarefas_store.obter_anexo(aid)
        self.assertEqual(anexo["nome"], "../pedido médico?.pdf")  # nome original pra mostrar
        self.assertTrue(anexo["arquivo"].is_file())
        self.assertEqual(anexo["arquivo"].read_bytes(), b"%PDF-1")
        self.assertEqual(anexo["arquivo"].parent.parent, tarefas_store.pasta_anexos())  # não escapa da pasta
        tarefas_store.adicionar_anexo_link(tid, "https://clinica.example/agenda", "Agenda da clínica")

        detalhe = tarefas_store.detalhe_tarefa(tid)
        self.assertEqual([a["tipo"] for a in detalhe["anexos"]], ["arquivo", "link"])
        self.assertNotIn("caminho", detalhe["anexos"][0])

        tarefas_store.remover_anexo(aid)
        self.assertEqual(len(tarefas_store.detalhe_tarefa(tid)["anexos"]), 1)
        self.assertTrue(anexo["arquivo"].is_file())  # remover não apaga do disco
        textos = _textos_timeline(tid)
        self.assertIn("Anexo adicionado: ../pedido médico?.pdf", textos)
        self.assertIn("Link adicionado: Agenda da clínica", textos)
        self.assertIn("Anexo removido: ../pedido médico?.pdf", textos)

    def test_anexo_de_comentario(self):
        tid = tarefas_store.criar_tarefa("Exame")
        cid = tarefas_store.adicionar_comentario(tid, "Resultado chegou")
        tarefas_store.adicionar_anexo_arquivo(tid, "resultado.png", b"png", "image/png", atualizacao_id=cid)
        detalhe = tarefas_store.detalhe_tarefa(tid)
        self.assertEqual(detalhe["anexos"], [])
        comentario = next(i for i in detalhe["timeline"] if i["tipo"] == "comentario")
        self.assertEqual(comentario["anexos"][0]["nome"], "resultado.png")
        self.assertNotIn("Anexo adicionado: resultado.png", _textos_timeline(tid))

        tarefas_store.apagar_comentario(cid)
        conn = db.get_connection()
        self.assertIsNotNone(conn.execute("SELECT removido_em FROM tarefa_anexos").fetchone()["removido_em"])
        conn.close()

        outra = tarefas_store.criar_tarefa("Outra")
        cid2 = tarefas_store.adicionar_comentario(outra, "x")
        with self.assertRaises(ValueError):
            tarefas_store.adicionar_anexo_link(tid, "https://a.example", atualizacao_id=cid2)

    def test_validacao(self):
        tid = tarefas_store.criar_tarefa("Exame")
        with self.assertRaises(ValueError):
            tarefas_store.adicionar_anexo_link(tid, "javascript:alert(1)")
        with self.assertRaises(ValueError):
            tarefas_store.adicionar_anexo_arquivo(tid, "vazio.txt", b"")
        with patch.object(tarefas_store, "TAMANHO_MAXIMO_ANEXO", 3):
            with self.assertRaises(ValueError):
                tarefas_store.adicionar_anexo_arquivo(tid, "grande.txt", b"1234")
        with self.assertRaises(LookupError):
            tarefas_store.adicionar_anexo_link(999, "https://a.example")


class DependenciasTests(unittest.TestCase):
    def setUp(self):
        _limpar()

    def test_dependencia_aguardando_e_conclusao(self):
        encaminhamento = tarefas_store.criar_tarefa("Pedir encaminhamento")
        consulta = tarefas_store.criar_tarefa("Marcar otorrino")
        tarefas_store.adicionar_dependencia(consulta, encaminhamento)
        tarefas_store.adicionar_dependencia(consulta, encaminhamento)  # repetida: ignora

        lista = {t["id"]: t for t in tarefas_store.listar_tarefas()}
        self.assertEqual(lista[consulta]["aguardando"], [encaminhamento])
        detalhe = tarefas_store.detalhe_tarefa(encaminhamento)
        self.assertEqual([b["id"] for b in detalhe["bloqueia"]], [consulta])

        tarefas_store.concluir_tarefa(encaminhamento)
        lista = {t["id"]: t for t in tarefas_store.listar_tarefas()}
        self.assertEqual(lista[consulta]["aguardando"], [])
        self.assertEqual(lista[consulta]["status"], "a_fazer")  # status não muda sozinho
        self.assertIn(f"Dependência concluída: #{encaminhamento} Pedir encaminhamento", _textos_timeline(consulta))

        tarefas_store.remover_dependencia(consulta, encaminhamento)
        self.assertEqual(tarefas_store.detalhe_tarefa(consulta)["dependencias"], [])
        with self.assertRaises(LookupError):
            tarefas_store.remover_dependencia(consulta, encaminhamento)

    def test_ciclo_e_ela_mesma(self):
        a = tarefas_store.criar_tarefa("A")
        b = tarefas_store.criar_tarefa("B")
        c = tarefas_store.criar_tarefa("C")
        tarefas_store.adicionar_dependencia(b, a)
        tarefas_store.adicionar_dependencia(c, b)
        with self.assertRaises(ValueError):
            tarefas_store.adicionar_dependencia(a, c)
        with self.assertRaises(ValueError):
            tarefas_store.adicionar_dependencia(a, a)

    def test_dependencia_excluida_some(self):
        a = tarefas_store.criar_tarefa("A")
        b = tarefas_store.criar_tarefa("B")
        tarefas_store.adicionar_dependencia(b, a)
        tarefas_store.excluir_tarefa(a)
        self.assertEqual(tarefas_store.detalhe_tarefa(b)["dependencias"], [])
        self.assertEqual({t["id"]: t for t in tarefas_store.listar_tarefas()}[b]["aguardando"], [])


class AvisosTests(unittest.TestCase):
    def setUp(self):
        _limpar()

    def _criar_cenario(self):
        tarefas_store.criar_tarefa("Sem pressa")
        alta = tarefas_store.criar_tarefa("Renovar CNH", prioridade="alta")
        hoje = tarefas_store.criar_tarefa("Pagar boleto", prazo="2026-10-12T18:00")
        atrasada = tarefas_store.criar_tarefa("Ligar dentista", prazo="2026-10-10")
        return atrasada, hoje, alta

    def test_ordem_de_urgencia(self):
        atrasada, hoje, alta = self._criar_cenario()
        with patch.object(tarefas_store, "_agora_local", return_value=AGORA):
            urgentes = tarefas_avisos.tarefas_urgentes(AGORA)
        self.assertEqual([t["id"] for t, _ in urgentes], [atrasada, hoje, alta])
        self.assertEqual([m for _, m in urgentes], ["atrasada desde 10/10", "vence hoje às 18:00", "prioridade alta"])

        titulo, texto = tarefas_avisos.montar_aviso(urgentes, AGORA)
        self.assertEqual(titulo, "Bom dia! Tarefas pra hoje")
        self.assertEqual(texto.split("\n")[0], f"• #{atrasada} Ligar dentista — atrasada desde 10/10")

    def test_horarios_sorteados_dentro_da_janela_do_dia(self):
        segunda = date(2026, 10, 12)
        for delta in range(60):  # dois meses, todos os dias
            dia = segunda + timedelta(days=delta)
            with self.subTest(dia=dia):
                horarios = tarefas_avisos.horarios_do_dia(dia)
                self.assertEqual(len(horarios), 3)
                self.assertEqual(horarios, sorted(horarios))
                inicio = 7 if dia.weekday() in (0, 2) else 9
                self.assertGreaterEqual(horarios[0], datetime.combine(dia, datetime.min.time()).replace(hour=inicio))
                self.assertLess(horarios[-1], datetime.combine(dia, datetime.min.time()).replace(hour=20))
                self.assertEqual(horarios, tarefas_avisos.horarios_do_dia(dia))  # reiniciar não sorteia de novo
                for antes, depois in zip(horarios, horarios[1:]):
                    self.assertGreaterEqual(depois - antes, timedelta(minutes=90))
        # dias diferentes, horários diferentes
        self.assertNotEqual(
            [h.time() for h in tarefas_avisos.horarios_do_dia(date(2026, 10, 13))],
            [h.time() for h in tarefas_avisos.horarios_do_dia(date(2026, 10, 15))],
        )
        with patch.object(tarefas_avisos, "TAREFAS_AVISOS_POR_DIA", 0):
            self.assertEqual(tarefas_avisos.horarios_do_dia(segunda), [])

    def test_cada_horario_sai_uma_vez_so(self):
        self._criar_cenario()
        enviados = []
        fixos = lambda dia: [datetime.combine(dia, datetime.min.time()).replace(hour=h) for h in (9, 13)]  # noqa: E731
        with patch.object(tarefas_avisos, "horarios_do_dia", fixos), patch.object(
            tarefas_store, "_agora_local", return_value=AGORA
        ), patch("push.enviar_push", lambda titulo, corpo, url="/mobile": enviados.append((titulo, corpo, url))):
            self.assertFalse(tarefas_avisos.checar_e_avisar(datetime(2026, 10, 12, 8, 59)))
            self.assertTrue(tarefas_avisos.checar_e_avisar(datetime(2026, 10, 12, 9, 0)))
            self.assertFalse(tarefas_avisos.checar_e_avisar(datetime(2026, 10, 12, 9, 1)))
            # servidor fora às 13:00: até 45 min depois ainda sai, depois não
            self.assertFalse(tarefas_avisos.checar_e_avisar(datetime(2026, 10, 12, 12, 0)))
            self.assertTrue(tarefas_avisos.checar_e_avisar(datetime(2026, 10, 12, 13, 40)))
            self.assertFalse(tarefas_avisos.checar_e_avisar(datetime(2026, 10, 13, 9, 50)))
        self.assertEqual(len(enviados), 2)
        self.assertEqual(enviados[0][2], "/mobile?aba=tarefas")
        self.assertTrue(enviados[0][1].endswith("(+2)"))
        conn = db.get_connection()
        ultima = conn.execute("SELECT content FROM messages ORDER BY id DESC LIMIT 1").fetchone()["content"]
        conn.close()
        self.assertTrue(ultima.startswith("Tarefas que pedem atenção"))

    def test_sem_urgente_nao_manda_nada(self):
        tarefas_store.criar_tarefa("Sem pressa")
        enviados = []
        primeiro = tarefas_avisos.horarios_do_dia(date(2026, 10, 12))[0]
        with patch("push.enviar_push", lambda *a, **k: enviados.append(a)):
            self.assertFalse(tarefas_avisos.checar_e_avisar(primeiro))
        self.assertEqual(enviados, [])

    def test_desligado(self):
        with patch.object(tarefas_avisos, "TAREFAS_AVISOS_POR_DIA", 0):
            self.assertFalse(tarefas_avisos.checar_e_avisar(datetime(2026, 10, 12, 9, 0)))


class RotasFase3Tests(unittest.TestCase):
    def setUp(self):
        _limpar()
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[auth.require_auth] = lambda: None
        self.client = TestClient(app)

    def test_fluxo(self):
        tid = self.client.post("/api/tarefas", json={"titulo": "Otorrino"}).json()["id"]
        outra = self.client.post("/api/tarefas", json={"titulo": "Encaminhamento"}).json()["id"]

        quando = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M")
        r = self.client.post(f"/api/tarefas/{tid}/lembretes", json={"quando": quando})
        self.assertEqual(r.status_code, 200)
        lembrete = r.json()["lembretes"][0]
        r = self.client.patch(f"/api/tarefa-lembretes/{lembrete['id']}", json={"quando": "toda segunda 8h"})
        self.assertIsNotNone(r.json()["lembretes"][0]["recurrence"])
        r = self.client.delete(f"/api/tarefa-lembretes/{lembrete['id']}")
        self.assertEqual(r.json()["lembretes"], [])
        self.assertEqual(self.client.post(f"/api/tarefas/{tid}/lembretes", json={"quando": "sei lá"}).status_code, 400)

        r = self.client.post(f"/api/tarefas/{tid}/anexos", files={"arquivo": ("foto.jpg", b"\xff\xd8jpeg", "image/jpeg")})
        self.assertEqual(r.status_code, 200)
        anexo = r.json()["anexos"][0]
        r = self.client.get(f"/api/anexos/{anexo['id']}/arquivo")
        self.assertEqual(r.content, b"\xff\xd8jpeg")
        self.assertEqual(r.headers["content-type"], "image/jpeg")

        com = self.client.post(f"/api/tarefas/{tid}/comentarios", json={"texto": "📎 laudo.pdf"}).json()
        r = self.client.post(
            f"/api/tarefas/{tid}/anexos",
            files={"arquivo": ("laudo.pdf", b"%PDF", "application/pdf")},
            data={"comentario_id": str(com["comentario_id"])},
        )
        comentario = next(i for i in r.json()["timeline"] if i["tipo"] == "comentario")
        self.assertEqual(comentario["anexos"][0]["nome"], "laudo.pdf")

        r = self.client.post(f"/api/tarefas/{tid}/links", json={"url": "https://a.example"})
        self.assertEqual(len(r.json()["anexos"]), 2)
        self.assertEqual(self.client.post(f"/api/tarefas/{tid}/links", json={"url": "ftp://x"}).status_code, 400)
        r = self.client.delete(f"/api/anexos/{anexo['id']}")
        self.assertEqual(len(r.json()["anexos"]), 1)
        self.assertEqual(self.client.get(f"/api/anexos/{anexo['id']}/arquivo").status_code, 404)

        r = self.client.post(f"/api/tarefas/{tid}/dependencias", json={"depende_de": outra})
        self.assertEqual(r.json()["dependencias"][0]["id"], outra)
        self.assertEqual(self.client.post(f"/api/tarefas/{outra}/dependencias", json={"depende_de": tid}).status_code, 400)
        r = self.client.delete(f"/api/tarefas/{tid}/dependencias/{outra}")
        self.assertEqual(r.json()["dependencias"], [])


if __name__ == "__main__":
    unittest.main()
