import unittest
from datetime import datetime
from unittest.mock import patch

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

import db
import permissions
import rotina

# Terça 2026-09-01, quarta 2026-09-02, sexta 2026-09-04, segunda
# 2026-09-07 — semana real, batendo com os weekday() esperados
# (0=segunda ... 6=domingo).
_TERCA = "2026-09-01"
_QUARTA = "2026-09-02"
_SEXTA = "2026-09-04"
_SEGUNDA_SEGUINTE = "2026-09-07"


class RotinaTestCase(unittest.TestCase):
    """Reseta todo estado em memória (rotina.py e permissions.py são
    módulos com estado global, um pedido pendente por vez, mesmo padrão
    usado no resto do projeto) antes de cada teste, e mantém
    financas.listar_gastos_do_dia mockado durante o teste inteiro — sem
    isso, qualquer chamada a talvez_mencao_pendencia()/reconciliar_hoje()
    fora de um "with patch" explícito bateria no Firestore de verdade
    (financas_configurado() pode ser True na máquina de quem roda os
    testes).

    _LOOKBACK_DIAS fica em 0 por padrão aqui — a maioria dos testes quer
    isolar o comportamento de UM dia específico; reconciliar_hoje()
    olhando pra trás por padrão faria dias vizinhos reais da rotina (ex:
    segunda tem itens de trabalho) "vazarem" pendência pra dentro de um
    teste que não esperava por isso. LookbackTests reativa de propósito
    pra testar exatamente esse comportamento."""

    def setUp(self):
        rotina._pendencia_aberta = None
        rotina._ultima_mencao_em = None
        rotina._intervencoes_desde_nova_sessao = 0
        permissions._pendente = None
        # Estado real em SQLite (diferente do estado em memória acima) —
        # limpa entre testes pra um teste não herdar status deixado por
        # outro que usou a mesma data+item (datas fixas de propósito,
        # pra bater com o weekday certo, então se repetem entre testes).
        db.init_rotina_db()
        db.init_rotina_excecoes_db()
        db.init_rotina_periodos_db()
        conn = db.get_connection()
        conn.execute("DELETE FROM rotina_status")
        conn.execute("DELETE FROM rotina_excecoes_permanentes")
        conn.execute("DELETE FROM rotina_periodos_suspensos")
        conn.commit()
        conn.close()

        # side_effect filtrado por data, não return_value fixo — desde que
        # reconciliar_hoje() ganhou lookback (confere hoje + dias
        # anteriores numa só chamada), um mock que devolve a mesma lista
        # pra qualquer data faria um gasto "vazar" pra dias vizinhos que
        # não deveriam ter nada, igual a implementação real (que já
        # filtra por e.get("date") == data_iso) faz de verdade.
        self._gastos_por_dia: list[dict] = []
        self._gastos_patch = patch("financas.listar_gastos_do_dia", side_effect=self._listar_gastos_mock)
        self.mock_gastos = self._gastos_patch.start()
        self.addCleanup(self._gastos_patch.stop)

        self._lookback_patch = patch.object(rotina, "_LOOKBACK_DIAS", 0)
        self._lookback_patch.start()
        self.addCleanup(self._lookback_patch.stop)

    def _listar_gastos_mock(self, data_iso: str) -> list[dict]:
        return [g for g in self._gastos_por_dia if g.get("date") == data_iso]

    def _set_gastos(self, gastos: list[dict]) -> None:
        self._gastos_por_dia = gastos


class ReconciliacaoTests(RotinaTestCase):
    def test_terca_com_transacao_encontrada_nao_gera_pendencia(self):
        self._set_gastos([{"description": "transporte escola", "category": "edu", "amount": 5.80, "date": _TERCA}])
        agora = datetime(2026, 9, 1, 14, 0)
        rotina.reconciliar_hoje(agora)
        status = db.obter_status_item(_TERCA, "ter_escola")
        self.assertEqual(status["status"], "registrado")
        self.assertIsNone(rotina.talvez_mencao_pendencia(agora))

    def test_terca_sem_transacao_apos_janela_gera_pendencia(self):
        agora = datetime(2026, 9, 1, 14, 0)  # depois de 13:00+60min
        rotina.reconciliar_hoje(agora)
        status = db.obter_status_item(_TERCA, "ter_escola")
        self.assertEqual(status["status"], "pendente")
        mencao = rotina.talvez_mencao_pendencia(agora)
        self.assertIsNotNone(mencao)
        self.assertIn("escola", mencao.lower())

    def test_muito_cedo_nao_gera_pendencia(self):
        agora = datetime(2026, 9, 1, 8, 0)  # antes de 13:00+60min
        rotina.reconciliar_hoje(agora)
        self.assertIsNone(db.obter_status_item(_TERCA, "ter_escola"))

    def test_transacao_atrasada_resolve_sem_perguntar(self):
        agora = datetime(2026, 9, 7, 20, 0)  # segunda
        rotina.reconciliar_hoje(agora)
        self.assertEqual(db.obter_status_item(_SEGUNDA_SEGUINTE, "seg_onibus_volta")["status"], "pendente")

        self._set_gastos([{"description": "onibus volta trabalho", "category": "trans", "amount": 6.40, "date": _SEGUNDA_SEGUINTE}])
        rotina.reconciliar_hoje(agora)
        status = db.obter_status_item(_SEGUNDA_SEGUINTE, "seg_onibus_volta")
        self.assertEqual(status["status"], "registrado")
        self.assertEqual(status["tentativas"], 0)  # nunca chegou a perguntar

    def test_firestore_indisponivel_nao_quebra(self):
        agora = datetime(2026, 9, 1, 14, 0)
        self.mock_gastos.side_effect = Exception("Firestore fora do ar")
        rotina.reconciliar_hoje(agora)  # não deve levantar
        mencao = rotina.talvez_mencao_pendencia(agora)  # também não deve levantar
        self.assertIsNone(mencao)


class RespostaPendenciaTests(RotinaTestCase):
    def test_nao_fui_marca_nao_ocorreu_sem_reperguntar(self):
        agora = datetime(2026, 9, 1, 14, 0)
        rotina.reconciliar_hoje(agora)
        self.assertIsNotNone(rotina.talvez_mencao_pendencia(agora))

        self.assertTrue(rotina.eh_resposta_a_pendencia("não fui"))
        resultado = rotina.processar_resposta_pendencia("não fui")
        self.assertIn("não ocorrido", resultado)
        self.assertEqual(db.obter_status_item(_TERCA, "ter_escola")["status"], "nao_ocorreu")

        # não pergunta de novo no mesmo dia
        self.assertIsNone(rotina.talvez_mencao_pendencia(agora))
        self.assertFalse(rotina.eh_resposta_a_pendencia("qualquer coisa"))

    def test_fui_so_registra_apos_segunda_confirmacao(self):
        agora = datetime(2026, 9, 4, 14, 0)  # sexta
        rotina.reconciliar_hoje(agora)
        self.assertIsNotNone(rotina.talvez_mencao_pendencia(agora))

        resposta = rotina.processar_resposta_pendencia("fui")
        self.assertEqual(db.obter_status_item(_SEXTA, "sex_escola")["status"], "confirmado")
        self.assertTrue(permissions.tem_pendente())
        self.assertIn("Confirma", resposta)

        with patch("financas.registrar_gasto_estruturado", return_value="Registrado: Educação — R$ 5,80.") as mock_reg:
            resultado_final = permissions.confirmar_pendente()
        self.assertTrue(mock_reg.called)
        self.assertIn("Registrado", resultado_final)
        self.assertEqual(db.obter_status_item(_SEXTA, "sex_escola")["status"], "registrado")

    def test_quarta_pergunta_so_sobre_perna_faltante(self):
        agora = datetime(2026, 9, 2, 20, 0)
        self._set_gastos([
            {"description": "metro ida trabalho", "category": "trans", "amount": 5.92, "date": _QUARTA},
            {"description": "metro volta trabalho", "category": "trans", "amount": 5.92, "date": _QUARTA},
            {"description": "transporte escola", "category": "edu", "amount": 5.80, "date": _QUARTA},
        ])
        rotina.reconciliar_hoje(agora)

        self.assertEqual(db.obter_status_item(_QUARTA, "qua_metro_ida")["status"], "registrado")
        self.assertEqual(db.obter_status_item(_QUARTA, "qua_metro_volta")["status"], "registrado")
        self.assertEqual(db.obter_status_item(_QUARTA, "qua_escola")["status"], "registrado")
        self.assertEqual(db.obter_status_item(_QUARTA, "qua_onibus_volta")["status"], "pendente")

        mencao = rotina.talvez_mencao_pendencia(agora)
        self.assertIn("ônibus", mencao.lower())
        self.assertNotIn("metrô", mencao.lower())
        self.assertNotIn("escola", mencao.lower())

    def test_pai_me_buscou_resolve_so_onibus_volta(self):
        agora = datetime(2026, 9, 2, 20, 0)
        self._set_gastos([
            {"description": "metro ida trabalho", "category": "trans", "amount": 5.92, "date": _QUARTA},
        ])
        rotina.reconciliar_hoje(agora)
        rotina.talvez_mencao_pendencia(agora)  # abre a pendência agrupada (escola + metrô volta + ônibus volta)

        self.assertTrue(rotina.eh_resposta_a_pendencia("meu pai me buscou"))
        resultado = rotina.processar_resposta_pendencia("meu pai me buscou")

        self.assertEqual(db.obter_status_item(_QUARTA, "qua_onibus_volta")["status"], "nao_ocorreu")
        self.assertEqual(db.obter_status_item(_QUARTA, "qua_metro_volta")["status"], "pendente")
        self.assertIn("metrô", resultado.lower())  # segue perguntando sobre o que restou


class PersistenciaTests(RotinaTestCase):
    def test_nao_repergunta_apos_reiniciar_processo(self):
        agora = datetime(2026, 9, 1, 14, 0)
        rotina.reconciliar_hoje(agora)
        rotina.talvez_mencao_pendencia(agora)
        rotina.processar_resposta_pendencia("não fui")

        # simula reinício: zera todo estado em memória do processo
        rotina._pendencia_aberta = None
        rotina._ultima_mencao_em = None
        rotina._intervencoes_desde_nova_sessao = 0

        self.assertIsNone(rotina.talvez_mencao_pendencia(agora))


class LookbackTests(RotinaTestCase):
    """Achado ao vivo (Pedro, 2026-09-02): terça (01/09) ficou sem
    registrar a escola, mas o Sofos não avisou no dia seguinte — porque
    reconciliar_hoje() só olhava a data de hoje. Estes testes reativam
    _LOOKBACK_DIAS de propósito (a classe-base zera por padrão, ver
    RotinaTestCase) pra confirmar que isso agora funciona."""

    def setUp(self):
        super().setUp()
        # Patch por cima do _LOOKBACK_DIAS=0 que a classe-base já ativou —
        # addCleanup desfaz em ordem LIFO, então isso volta a 0 (não ao
        # valor original) quando o teste termina, e só then o cleanup da
        # base restaura o valor de fato original. Nunca precisa parar o
        # patch da base manualmente. 1 (não 3, o default real) de
        # propósito: só "ontem" — segunda (31/08) também tem itens de
        # rotina reais e entraria na mesma janela de 3 dias, o que
        # deixaria de isolar o cenário específico sendo testado aqui.
        lookback_patch = patch.object(rotina, "_LOOKBACK_DIAS", 1)
        lookback_patch.start()
        self.addCleanup(lookback_patch.stop)

    def test_pendencia_de_ontem_aparece_hoje(self):
        # Terça (01/09) sem transação nenhuma; "agora" é quarta de manhã,
        # bem antes da janela de qualquer item de quarta — só a pendência
        # de ontem (terça) deveria aparecer.
        agora = datetime(2026, 9, 2, 8, 0)
        rotina.reconciliar_hoje(agora)
        self.assertEqual(db.obter_status_item(_TERCA, "ter_escola")["status"], "pendente")

        mencao = rotina.talvez_mencao_pendencia(agora)
        self.assertIsNotNone(mencao)
        self.assertIn("ontem", mencao.lower())
        self.assertIn("escola", mencao.lower())

    def test_responder_sobre_pendencia_de_ontem_resolve_a_data_certa(self):
        agora = datetime(2026, 9, 2, 8, 0)
        rotina.reconciliar_hoje(agora)
        rotina.talvez_mencao_pendencia(agora)

        rotina.processar_resposta_pendencia("não fui")
        self.assertEqual(db.obter_status_item(_TERCA, "ter_escola")["status"], "nao_ocorreu")


class ExcecoesTests(RotinaTestCase):
    def test_excecao_permanente_suprime_o_item_toda_semana(self):
        db.criar_excecao_permanente(rotina.SEGUNDA, "seg_onibus_volta", datetime.now().isoformat())
        agora = datetime(2026, 9, 7, 20, 0)
        rotina.reconciliar_hoje(agora)
        self.assertIsNone(db.obter_status_item(_SEGUNDA_SEGUINTE, "seg_onibus_volta"))
        # os outros itens de segunda continuam normais
        self.assertIsNotNone(db.obter_status_item(_SEGUNDA_SEGUINTE, "seg_metro_ida"))

    def test_periodo_suspenso_suprime_o_dia_inteiro(self):
        db.criar_periodo_suspenso(_TERCA, _TERCA, "férias", datetime.now().isoformat())
        agora = datetime(2026, 9, 1, 14, 0)
        rotina.reconciliar_hoje(agora)
        self.assertIsNone(db.obter_status_item(_TERCA, "ter_escola"))


class NuncaChamaOllamaTests(RotinaTestCase):
    def test_funcoes_publicas_nunca_chamam_ollama(self):
        agora = datetime(2026, 9, 1, 14, 0)
        with patch("ollama.Client.chat", side_effect=AssertionError("rotina.py não deveria chamar o Ollama")):
            rotina.reconciliar_hoje(agora)
            rotina.talvez_mencao_pendencia(agora)
            rotina.eh_resposta_a_pendencia("não fui")
            rotina.processar_resposta_pendencia("não fui")


if __name__ == "__main__":
    unittest.main()
