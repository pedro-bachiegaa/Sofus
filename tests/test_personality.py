import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

import db
import personality
import personality_data as dados

# Quarta-feira (weekday()==2) — fora do alcance de segunda (0) e
# sexta/sábado/domingo (>=4), então os testes de horário não competem
# com o sorteio de frase especial de dia da semana (personality.
# _CHANCE_DIA_SEMANA_ESPECIAL).
_QUARTA = datetime(2024, 1, 3)


def _flatten(banco: dict) -> set:
    return {frase for frases in banco.values() for frase in frases}


class SaudacaoPorHorarioTests(unittest.TestCase):
    def setUp(self):
        personality._historico_grupos.clear()
        personality._historico_frases.clear()
        # Zera as camadas extras (comentário/piada/curiosidade/rara) pra
        # isolar a escolha do banco base nesses testes.
        self._patches = [
            patch.object(personality, "_CHANCE_COMENTARIO", 0.0),
            patch.object(personality, "_CHANCE_PIADA", 0.0),
            patch.object(personality, "_CHANCE_CURIOSIDADE", 0.0),
            patch.object(personality, "_CHANCE_RARA", 0.0),
        ]
        for p in self._patches:
            p.start()
            self.addCleanup(p.stop)

    def test_manha_escolhe_banco_de_manha(self):
        resultado = personality.gerar_saudacao(horario=_QUARTA.replace(hour=8))
        self.assertIn(resultado, _flatten(dados.SAUDACOES_MANHA))

    def test_tarde_escolhe_banco_de_tarde(self):
        resultado = personality.gerar_saudacao(horario=_QUARTA.replace(hour=14))
        self.assertIn(resultado, _flatten(dados.SAUDACOES_TARDE))

    def test_noite_escolhe_banco_de_noite(self):
        resultado = personality.gerar_saudacao(horario=_QUARTA.replace(hour=20))
        self.assertIn(resultado, _flatten(dados.SAUDACOES_NOITE))

    def test_madrugada_escolhe_banco_de_madrugada(self):
        resultado = personality.gerar_saudacao(horario=_QUARTA.replace(hour=2))
        self.assertIn(resultado, _flatten(dados.SAUDACOES_MADRUGADA))

    def test_primeira_interacao_dia_usa_abertura_completa(self):
        resultado = personality.gerar_saudacao(horario=_QUARTA.replace(hour=8), primeira_interacao_dia=True)
        self.assertIn(resultado, _flatten(dados.SAUDACOES_MANHA))


class RetornoTests(unittest.TestCase):
    def setUp(self):
        personality._historico_grupos.clear()
        personality._historico_frases.clear()
        self._patches = [
            patch.object(personality, "_CHANCE_COMENTARIO", 0.0),
            patch.object(personality, "_CHANCE_PIADA", 0.0),
            patch.object(personality, "_CHANCE_CURIOSIDADE", 0.0),
            patch.object(personality, "_CHANCE_RARA", 0.0),
        ]
        for p in self._patches:
            p.start()
            self.addCleanup(p.stop)

    def test_retorno_rapido_poucos_minutos(self):
        agora = _QUARTA.replace(hour=15)
        resultado = personality.gerar_saudacao(horario=agora, ultima_interacao=agora - timedelta(minutes=5))
        self.assertIn(resultado, _flatten(dados.SAUDACOES_RETORNO_RAPIDO))

    def test_bem_vindo_de_volta_apos_horas(self):
        agora = _QUARTA.replace(hour=15)
        resultado = personality.gerar_saudacao(horario=agora, ultima_interacao=agora - timedelta(hours=3))
        self.assertIn(resultado, _flatten(dados.SAUDACOES_RETORNO_HORAS))

    def test_fazia_algum_tempo_apos_um_dia(self):
        agora = _QUARTA.replace(hour=15)
        resultado = personality.gerar_saudacao(horario=agora, ultima_interacao=agora - timedelta(hours=30))
        self.assertIn(resultado, _flatten(dados.SAUDACOES_RETORNO_LONGO))

    def test_gap_minimo_nao_gera_saudacao(self):
        db.marcar_interacao_agora(datetime.now().isoformat())
        resultado = personality.talvez_saudacao_de_retorno()
        self.assertIsNone(resultado)

    def test_pausa_de_minutos_entre_perguntas_nao_gera_saudacao(self):
        # 13/10/2026: perguntas de ônibus com 3-20 min de intervalo
        # ganhavam "De volta tão cedo?" na frente de cada resposta.
        for minutos in (3, 10, 25, 90):
            with self.subTest(minutos=minutos):
                db.marcar_interacao_agora((datetime.now() - timedelta(minutes=minutos)).isoformat())
                self.assertIsNone(personality.talvez_saudacao_de_retorno())

    def test_duas_horas_sem_conversa_gera_saudacao(self):
        db.marcar_interacao_agora((datetime.now() - timedelta(hours=3)).isoformat())
        self.assertIsNotNone(personality.talvez_saudacao_de_retorno())


class AntiRepeticaoTests(unittest.TestCase):
    def setUp(self):
        personality._historico_grupos.clear()
        personality._historico_frases.clear()
        self._patches = [
            patch.object(personality, "_CHANCE_COMENTARIO", 0.0),
            patch.object(personality, "_CHANCE_PIADA", 0.0),
            patch.object(personality, "_CHANCE_CURIOSIDADE", 0.0),
            patch.object(personality, "_CHANCE_RARA", 0.0),
        ]
        for p in self._patches:
            p.start()
            self.addCleanup(p.stop)

    def test_nao_repete_frase_nem_grupo_em_sequencia(self):
        horario = _QUARTA.replace(hour=8)
        for _ in range(20):
            personality.gerar_saudacao(horario=horario)

        frases = list(personality._historico_frases)
        grupos = list(personality._historico_grupos)
        for anterior, atual in zip(frases, frases[1:]):
            self.assertNotEqual(anterior, atual)
        for anterior, atual in zip(grupos, grupos[1:]):
            self.assertNotEqual(anterior, atual)


class ProbabilidadeTests(unittest.TestCase):
    def test_piada_respeita_probabilidade_configurada(self):
        with patch.object(personality, "_CHANCE_RARA", 0.0), \
             patch.object(personality, "_CHANCE_PIADA", 0.5), \
             patch.object(personality, "_CHANCE_CURIOSIDADE", 0.0), \
             patch.object(personality, "_CHANCE_COMENTARIO", 0.0):
            amostras = [personality._sortear_camada() for _ in range(2000)]
        proporcao = amostras.count("piada") / len(amostras)
        self.assertAlmostEqual(proporcao, 0.5, delta=0.07)

    def test_curiosidade_respeita_probabilidade_configurada(self):
        with patch.object(personality, "_CHANCE_RARA", 0.0), \
             patch.object(personality, "_CHANCE_PIADA", 0.0), \
             patch.object(personality, "_CHANCE_CURIOSIDADE", 0.3), \
             patch.object(personality, "_CHANCE_COMENTARIO", 0.0):
            amostras = [personality._sortear_camada() for _ in range(2000)]
        proporcao = amostras.count("curiosidade") / len(amostras)
        self.assertAlmostEqual(proporcao, 0.3, delta=0.07)


class FallbackTests(unittest.TestCase):
    def test_falha_em_sub_calculo_nao_quebra_saudacao(self):
        with patch.object(personality, "_escolher_banco_base", side_effect=RuntimeError("boom")):
            resultado = personality.gerar_saudacao()
        self.assertEqual(resultado, "Olá.")

    def test_saudacao_desativada_devolve_ola(self):
        with patch.object(personality, "_PERSONALIDADE_ATIVA", False):
            resultado = personality.gerar_saudacao()
        self.assertEqual(resultado, "Olá.")


class NuncaChamaOllamaTests(unittest.TestCase):
    def test_gerar_saudacao_nunca_chama_ollama(self):
        with patch("ollama.Client.chat", side_effect=AssertionError("personality.py não deveria chamar o Ollama")):
            for _ in range(30):
                personality.gerar_saudacao()

    def test_talvez_saudacao_de_retorno_nunca_chama_ollama(self):
        with patch("ollama.Client.chat", side_effect=AssertionError("personality.py não deveria chamar o Ollama")):
            db.marcar_interacao_agora((datetime.now() - timedelta(hours=5)).isoformat())
            personality.talvez_saudacao_de_retorno()


if __name__ == "__main__":
    unittest.main()
