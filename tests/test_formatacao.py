import unittest

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

from formatacao import sem_markdown


class SemMarkdownTests(unittest.TestCase):
    def test_resposta_real_do_groq(self):
        # Trecho da resposta de verdade (2026-10-04) que veio cheia de markdown.
        entrada = (
            "1. **Faça backup** de tudo que você não quer perder.\n\n"
            "2. **Crie um pendrive de instalação** do Windows 11:\n"
            "   - Baixe a ferramenta “Media Creation Tool”.\n"
            "   - Selecione o pendrive (pelo menos 8 GB).\n\n"
            "**Dicas extras**\n\n"
            "- Anote a chave de produto."
        )
        saida = sem_markdown(entrada)
        self.assertNotIn("**", saida)
        self.assertNotIn("- ", saida)
        self.assertIn("1. Faça backup de tudo", saida)
        self.assertIn("Baixe a ferramenta “Media Creation Tool”.", saida)

    def test_resposta_da_pesquisa(self):
        entrada = "O comando antigo é **oobe\\bypassnro** (Shift + F10). O atual é **ms-cxh:localonly**."
        self.assertEqual(
            sem_markdown(entrada),
            "O comando antigo é oobe\\bypassnro (Shift + F10). O atual é ms-cxh:localonly.",
        )

    def test_titulos_codigo_e_tabela(self):
        entrada = "## Passos\n```\nshutdown /r /t 0\n```\nUse `reg add`.\n\n| Plano | Preço |\n|---|---|\n| Básico | R$ 10 |"
        saida = sem_markdown(entrada)
        self.assertEqual(saida, "Passos\n\nshutdown /r /t 0\n\nUse reg add.\n\nPlano, Preço\nBásico, R$ 10")

    def test_nao_estraga_texto_normal(self):
        for texto in ["2 * 3 = 6", "Hoje às 15h — tudo certo.", "C:\\Users\\Pedro\\arquivo_novo.txt", "nota 9-10"]:
            with self.subTest(texto=texto):
                self.assertEqual(sem_markdown(texto), texto)


if __name__ == "__main__":
    unittest.main()
