import unittest
from unittest.mock import patch

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos
from tests._env import FILES_ROOT

import context_manager
import reference_resolver
import tools_registry


class BuscarEAbrirEleTests(unittest.TestCase):
    """Fluxo completo real: "procure meu certificado" -> contexto
    atualizado -> "abra ele" -> referência resolvida -> arquivo correto
    (seção 37/39 do pedido). Nenhuma ação perigosa é disparada de verdade
    — os.startfile é mockado, então nenhuma janela/programa abre de fato
    durante o teste (seção 40)."""

    def setUp(self):
        self.session_id = context_manager.DEFAULT_SESSION_ID
        context_manager.clear_context(session_id=self.session_id)
        self.arquivo = FILES_ROOT / "Certificado Alura Teste.pdf"
        self.arquivo.write_text("certificado")

    def tearDown(self):
        context_manager.clear_context(session_id=self.session_id)
        if self.arquivo.exists():
            self.arquivo.unlink()

    def test_fluxo_completo_buscar_depois_abrir_ele(self):
        # Teste 15: buscar arquivo -> contexto atualizado -> "abra ele" ->
        # resolver referência -> arquivo correto.
        resultado_busca = tools_registry.executar_ferramenta(
            "buscar_arquivo", {"nome": "Certificado Alura Teste"}
        )
        self.assertIn("Encontrei", resultado_busca)

        primary = context_manager.get_primary(session_id=self.session_id)
        self.assertIsNotNone(primary)
        self.assertEqual(primary.resource_type, "file")
        self.assertIn("Certificado Alura Teste.pdf", primary.resource_id)

        self.assertTrue(reference_resolver.detectar_pedido_abrir_referencia("abra ele"))
        item = reference_resolver.resolver_referencia(["file", "folder"], session_id=self.session_id)
        self.assertIsNotNone(item)

        with patch("files.os.startfile") as mock_startfile:
            resultado_abrir = tools_registry.executar_ferramenta("open_path", {"path": item.resource_id})
        mock_startfile.assert_called_once()
        self.assertIn(self.arquivo.name, resultado_abrir)

    def test_busca_sem_resultado_nao_apaga_contexto_anterior(self):
        # Teste 12: falha (nenhum resultado) não destrói contexto válido.
        tools_registry.executar_ferramenta("buscar_arquivo", {"nome": "Certificado Alura Teste"})
        primary_antes = context_manager.get_primary(session_id=self.session_id)
        self.assertIsNotNone(primary_antes)

        resultado_vazio = tools_registry.executar_ferramenta(
            "buscar_arquivo", {"nome": "NaoExisteDeVerdade123"}
        )
        self.assertIn("Não encontrei", resultado_vazio)

        primary_depois = context_manager.get_primary(session_id=self.session_id)
        self.assertIsNotNone(primary_depois)
        self.assertEqual(primary_antes.resource_id, primary_depois.resource_id)

    def test_arquivo_apagado_nao_e_aberto_por_referencia(self):
        # Teste 13: recurso antigo (arquivo apagado/movido) não é
        # executado — validação barra ANTES de chegar no Tool Registry.
        tools_registry.executar_ferramenta("buscar_arquivo", {"nome": "Certificado Alura Teste"})
        self.arquivo.unlink()  # simula arquivo movido/apagado depois de indexado no contexto

        item = reference_resolver.resolver_referencia(["file", "folder"], session_id=self.session_id)
        self.assertIsNone(item)


if __name__ == "__main__":
    unittest.main()
