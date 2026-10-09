import unittest
from unittest.mock import patch
from datetime import datetime, timedelta

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

import db
import lembretes


def _limpar():
    db.init_lembretes_db()
    conn = db.get_connection()
    conn.execute("DELETE FROM lembretes")
    conn.commit()
    conn.close()


class FerramentasDeLembreteTests(unittest.TestCase):
    def setUp(self):
        _limpar()

    def test_criar_com_14_horas_nao_deixa_horas_no_titulo(self):
        resposta = lembretes.criar_lembrete_por_pedido("amanhã às 14 horas de pegar a roupa na tia Lúcia")
        (l,) = db.listar_lembretes_pendentes()
        self.assertEqual(l["texto"], "pegar a roupa na tia Lúcia")
        self.assertEqual(datetime.fromisoformat(l["quando"]).hour, 14)
        self.assertIn("pegar a roupa na tia Lúcia", resposta)

    def test_criar_sem_horario_pergunta_quando(self):
        self.assertIn("preciso saber quando", lembretes.criar_lembrete_por_pedido("pegar a roupa"))
        self.assertEqual(db.listar_lembretes_pendentes(), [])

    def test_mudar_so_a_hora_mantem_o_dia(self):
        agora = datetime(2026, 10, 4, 10, 0)
        atual = datetime(2026, 10, 5, 9, 0)
        self.assertEqual(lembretes._novo_horario("às 16h", atual, agora), datetime(2026, 10, 5, 16, 0))

    def test_mudar_so_o_dia_mantem_a_hora(self):
        agora = datetime(2026, 10, 4, 10, 0)  # domingo
        atual = datetime(2026, 10, 5, 9, 30)
        novo = lembretes._novo_horario("sexta", atual, agora)
        self.assertEqual((novo.weekday(), novo.hour, novo.minute), (4, 9, 30))

    def test_mudar_dia_e_hora(self):
        agora = datetime(2026, 10, 4, 10, 0)
        novo = lembretes._novo_horario("amanhã às 10h", datetime(2026, 10, 8, 9, 0), agora)
        self.assertEqual(novo, datetime(2026, 10, 5, 10, 0))

    def test_daqui_a_conta_de_agora(self):
        agora = datetime(2026, 10, 4, 10, 0)
        novo = lembretes._novo_horario("daqui a 1 hora", datetime(2026, 10, 9, 9, 0), agora)
        self.assertEqual(novo, agora + timedelta(hours=1))

    def test_alterar_horario_de_verdade_e_zerar_avisos(self):
        lembretes.criar_lembrete_por_pedido("amanhã às 9h comprar a ração no Federico")
        (l,) = db.listar_lembretes_pendentes()
        db.marcar_push_notificado(l["id"])
        resposta = lembretes.alterar_lembrete_por_pedido("ração", novo_quando="às 16h")
        (l,) = db.listar_lembretes_pendentes()
        self.assertEqual(datetime.fromisoformat(l["quando"]).hour, 16)
        self.assertIn("ração", resposta)
        self.assertIn(l["id"], [x["id"] for x in db.listar_lembretes_pendentes_push()])  # vai avisar de novo

    def test_mais_de_um_lembrete_parecido_pergunta_qual(self):
        lembretes.criar_lembrete_por_pedido("amanhã às 9h pegar a roupa na tia Lúcia")
        lembretes.criar_lembrete_por_pedido("amanhã às 15h pegar a roupa na lavanderia")
        resposta = lembretes.alterar_lembrete_por_pedido("roupa", novo_quando="às 16h")
        self.assertIn("mais de um", resposta)
        horas = sorted(datetime.fromisoformat(l["quando"]).hour for l in db.listar_lembretes_pendentes())
        self.assertEqual(horas, [9, 15])  # nada mudou

    def test_apagar(self):
        lembretes.criar_lembrete_por_pedido("amanhã às 9h comprar a ração")
        self.assertIn("Apaguei", lembretes.apagar_lembrete_por_pedido("ração"))
        self.assertEqual(db.listar_lembretes_pendentes(), [])

    def test_nao_achou(self):
        lembretes.criar_lembrete_por_pedido("amanhã às 9h comprar a ração")
        self.assertIn("Não achei", lembretes.apagar_lembrete_por_pedido("dentista"))
        self.assertEqual(len(db.listar_lembretes_pendentes()), 1)


class PushNaHoraTests(unittest.TestCase):
    """05/10: o push saía 1h antes (antecedência padrão de 60 min) — o das
    6:30 chegou às 5:30 e o das 9h às 8h. Agora sai na hora."""

    def setUp(self):
        _limpar()

    def test_push_so_sai_quando_chega_a_hora(self):
        quando = datetime.now().replace(second=0, microsecond=0) + timedelta(minutes=30)
        db.criar_lembrete("comprar a ração no Federico", quando.isoformat())
        with patch.object(lembretes, "enviar_push") as push:
            lembretes.lembretes_checar_push()
            push.assert_not_called()  # meia hora antes: ainda não
        conn = db.get_connection()
        conn.execute("UPDATE lembretes SET quando = ?", ((datetime.now() - timedelta(seconds=5)).isoformat(),))
        conn.commit()
        conn.close()
        with patch.object(lembretes, "enviar_push") as push:
            lembretes.lembretes_checar_push()
            lembretes.lembretes_checar_push()  # não repete
        push.assert_called_once_with("Lembrete", "comprar a ração no Federico")


if __name__ == "__main__":
    unittest.main()
