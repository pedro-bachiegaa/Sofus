import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

from tests import _env  # noqa: F401  — precisa rodar antes de qualquer import do Sofos

from backup_banco import fazer_backup


class BackupBancoTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="sofos_backup_test_"))
        self.banco = self.dir / "sofos.db"
        with sqlite3.connect(self.banco) as c:
            c.execute("CREATE TABLE lembretes (id INTEGER PRIMARY KEY, texto TEXT)")
            c.executemany("INSERT INTO lembretes (texto) VALUES (?)", [("tomar água",), ("ler spy family",)])
        self.destino = self.dir / "backups"

    def test_copia_tem_os_dados(self):
        feito = fazer_backup(self.destino, origem=self.banco)
        self.assertEqual(feito.name, f"sofos-{date.today().isoformat()}.db")
        with sqlite3.connect(feito) as c:
            textos = [r[0] for r in c.execute("SELECT texto FROM lembretes ORDER BY id")]
        self.assertEqual(textos, ["tomar água", "ler spy family"])
        self.assertEqual(list(self.destino.glob(".*.parcial")), [])

    def test_nao_refaz_no_mesmo_dia(self):
        fazer_backup(self.destino, origem=self.banco)
        self.assertIsNone(fazer_backup(self.destino, origem=self.banco))

    def test_mantem_so_os_ultimos(self):
        self.destino.mkdir()
        for dia in range(1, 10):
            (self.destino / f"sofos-2026-01-{dia:02d}.db").write_bytes(b"velho")
        fazer_backup(self.destino, origem=self.banco, manter=7)
        restantes = sorted(p.name for p in self.destino.glob("sofos-*.db"))
        self.assertEqual(len(restantes), 7)
        self.assertEqual(restantes[-1], f"sofos-{date.today().isoformat()}.db")
        self.assertNotIn("sofos-2026-01-01.db", restantes)

    def test_banco_inexistente_falha_sem_criar_banco_vazio(self):
        sumido = self.dir / "nao_existe.db"
        with self.assertRaises(FileNotFoundError):
            fazer_backup(self.destino, origem=sumido)
        self.assertFalse(sumido.exists())
        self.assertEqual(list(self.destino.glob("sofos-*.db")) if self.destino.exists() else [], [])


if __name__ == "__main__":
    unittest.main()
