import unittest

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos
from tests._env import FILES_ROOT

import context_manager
import db
import reference_resolver


class DetectorDeReferenciaTests(unittest.TestCase):
    def test_abrir_mais_pronome_e_contextual(self):
        self.assertTrue(reference_resolver.detectar_pedido_abrir_referencia("abra ele"))
        self.assertTrue(reference_resolver.detectar_pedido_abrir_referencia("Abre isso"))
        self.assertTrue(reference_resolver.detectar_pedido_abrir_referencia("abra o último"))
        self.assertTrue(reference_resolver.detectar_pedido_abrir_referencia("abre a anterior"))

    def test_referencia_explicita_nao_e_contextual(self):
        # Seção 17 do pedido: nome explícito usa o mecanismo normal de
        # busca, nunca deve ser tratado como referência contextual.
        self.assertFalse(reference_resolver.detectar_pedido_abrir_referencia("abra o certificado"))
        self.assertFalse(reference_resolver.detectar_pedido_abrir_referencia("abre a pasta Documentos"))

    def test_palavra_terminada_em_pronome_nao_e_falso_positivo(self):
        # "panela"/"impressa" terminam em "ela"/"essa" mas não são a
        # referência contextual — sem isso o regex casaria o rabo da
        # palavra por engano.
        self.assertFalse(reference_resolver.eh_referencia_contextual("guarda a panela"))
        self.assertFalse(reference_resolver.eh_referencia_contextual("liga a impressa"))


class ResolverReferenciaTests(unittest.TestCase):
    def setUp(self):
        self.session_id = f"test-{self._testMethodName}"
        context_manager.clear_context(session_id=self.session_id)
        self.arquivo = FILES_ROOT / f"{self._testMethodName}.txt"
        self.arquivo.write_text("conteudo de teste")

    def tearDown(self):
        context_manager.clear_context(session_id=self.session_id)
        if self.arquivo.exists():
            self.arquivo.unlink()

    def test_ele_resolve_como_file_via_ultimo_arquivo(self):
        # Teste 6: "ele" com file esperado -> last_file.
        nome = self.arquivo.name
        context_manager.update_from_result("file", "file", nome, {"path": nome}, session_id=self.session_id)
        item = reference_resolver.resolver_referencia(["file", "folder"], session_id=self.session_id)
        self.assertIsNotNone(item)
        self.assertEqual(item.resource_id, nome)

    def test_ele_resolve_como_task_via_ultima_tarefa(self):
        # Teste 7: "ele" com task esperado -> última tarefa (equivalente à
        # "last_application" do pedido — application não tem tool real no
        # projeto hoje, task é o segundo tipo real disponível para testar
        # a mesma lógica de prioridade por tipo esperado). Precisa existir
        # de verdade no Task Store, senão _validar_recurso rejeita (é
        # exatamente essa validação que os Testes 12/13 cobrem à parte).
        task_id = db.criar_task(title="Estudar Python", due_at="2026-01-01T00:00:00")
        self.addCleanup(db.cancelar_task, task_id)
        context_manager.update_from_result(
            "task", "task", str(task_id), {"title": "Estudar Python"}, session_id=self.session_id
        )
        item = reference_resolver.resolver_referencia(["task"], session_id=self.session_id)
        self.assertIsNotNone(item)
        self.assertEqual(item.resource_type, "task")
        self.assertEqual(item.resource_id, str(task_id))

    def test_o_ultimo_resolve_corretamente(self):
        # Teste 8: "o último" resolve como referência de arquivo válida.
        nome = self.arquivo.name
        context_manager.update_from_result("file", "file", nome, {"path": nome}, session_id=self.session_id)
        self.assertTrue(reference_resolver.detectar_pedido_abrir_referencia("abre o último"))
        item = reference_resolver.resolver_referencia(["file", "folder"], session_id=self.session_id)
        self.assertIsNotNone(item)
        self.assertEqual(item.resource_id, nome)

    def test_referencia_sem_contexto_devolve_none(self):
        # Teste 9: referência sem contexto nenhum -> None, nunca inventa.
        item = reference_resolver.resolver_referencia(["file", "folder"], session_id=self.session_id)
        self.assertIsNone(item)

    def test_referencia_ambigua_nao_escolhe_arbitrariamente(self):
        # Teste 14: contexto só tem "task", pedir tipo "file" não pode
        # cair pro task por engano (nunca inventa recurso de tipo errado).
        context_manager.update_from_result("task", "task", "1", {"title": "X"}, session_id=self.session_id)
        item = reference_resolver.resolver_referencia(["file", "folder"], session_id=self.session_id)
        self.assertIsNone(item)


if __name__ == "__main__":
    unittest.main()
