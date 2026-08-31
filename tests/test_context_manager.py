import unittest

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

import context_manager


class ContextManagerTests(unittest.TestCase):
    def setUp(self):
        self.session_id = f"test-{self._testMethodName}"
        context_manager.clear_context(session_id=self.session_id)

    def tearDown(self):
        context_manager.clear_context(session_id=self.session_id)

    def test_set_e_get_context_de_arquivo(self):
        # Teste 1: definir contexto de arquivo -> get devolve o mesmo item.
        context_manager.set_context(
            "file",
            "file",
            "C:/Documentos/Certificado Alura.pdf",
            {"path": "C:/Documentos/Certificado Alura.pdf", "name": "Certificado Alura.pdf"},
            session_id=self.session_id,
        )
        item = context_manager.get_context("file", session_id=self.session_id)
        self.assertIsNotNone(item)
        self.assertEqual(item.resource_type, "file")
        self.assertEqual(item.resource_id, "C:/Documentos/Certificado Alura.pdf")
        self.assertEqual(item.data["name"], "Certificado Alura.pdf")

    def test_update_from_result_atualiza_primary(self):
        # Teste 2: update_from_result também grava o slot primary.
        context_manager.update_from_result(
            "file", "file", "arquivo.pdf", {"path": "arquivo.pdf"}, session_id=self.session_id
        )
        primary = context_manager.get_primary(session_id=self.session_id)
        self.assertIsNotNone(primary)
        self.assertEqual(primary.resource_type, "file")
        self.assertEqual(primary.resource_id, "arquivo.pdf")

    def test_atualizar_um_slot_nao_destroi_outros(self):
        # Teste 3: setar file não apaga folder (e vice-versa).
        context_manager.set_context("file", "file", "a.pdf", {}, session_id=self.session_id)
        context_manager.set_context("folder", "folder", "Documentos", {}, session_id=self.session_id)
        self.assertIsNotNone(context_manager.get_context("file", session_id=self.session_id))
        self.assertIsNotNone(context_manager.get_context("folder", session_id=self.session_id))

    def test_clear_type_limpa_so_um_slot(self):
        # Teste 4: limpar um tipo específico.
        context_manager.set_context("file", "file", "a.pdf", {}, session_id=self.session_id)
        context_manager.set_context("folder", "folder", "Documentos", {}, session_id=self.session_id)
        context_manager.clear_type("file", session_id=self.session_id)
        self.assertIsNone(context_manager.get_context("file", session_id=self.session_id))
        self.assertIsNotNone(context_manager.get_context("folder", session_id=self.session_id))

    def test_clear_context_limpa_tudo(self):
        # Teste 5: limpar contexto inteiro.
        context_manager.set_context("file", "file", "a.pdf", {}, session_id=self.session_id)
        context_manager.set_context("folder", "folder", "Documentos", {}, session_id=self.session_id)
        context_manager.clear_context(session_id=self.session_id)
        self.assertIsNone(context_manager.get_context("file", session_id=self.session_id))
        self.assertIsNone(context_manager.get_context("folder", session_id=self.session_id))


if __name__ == "__main__":
    unittest.main()
