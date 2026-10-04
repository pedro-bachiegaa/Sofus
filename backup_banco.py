"""Backup diário do sofos.db.

Desde que o banco saiu do OneDrive (ver README, "Servidor numa segunda
máquina"), ele só existe no notebook — sem isto, um disco ruim levaria
lembretes, tarefas, memórias e histórico junto. Duas cópias, em máquinas
diferentes:

  - notebook: relogio.py chama fazer_backup() todo dia, em
    <pasta do banco>/backups (banco corrompido/apagado por engano);
  - PC principal: tarefa agendada SofosBackup roda este arquivo e grava
    na pasta do OneDrive (disco do notebook morrer):
        pythonw backup_banco.py "C:\\...\\OneDrive\\Backups Sofos"

Usa a API de backup do SQLite, não cópia de arquivo: tira uma foto
consistente mesmo com o Sofos gravando no meio. A cópia passa por
integrity_check antes de valer, e fica com os últimos MANTER dias.

Restaurar: com o Sofos fechado nas duas máquinas, copiar o
sofos-AAAA-MM-DD.db escolhido por cima de C:\\SofosData\\sofos.db.
"""

import os
import sqlite3
import sys
from datetime import date
from pathlib import Path

MANTER = 7


def caminho_banco() -> Path:
    """O banco de verdade. Lê SOFOS_DB_PATH do ambiente e, se não tiver,
    direto do registro (tarefa agendada aberta antes de um setx herda o
    ambiente velho). Nunca cai no sofos.db local do config.py: um backup
    "com sucesso" de um banco vazio é pior que um backup que falha."""
    caminho = os.environ.get("SOFOS_DB_PATH")
    if not caminho and sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as chave:
                caminho = winreg.QueryValueEx(chave, "SOFOS_DB_PATH")[0]
        except OSError:
            pass
    if not caminho:
        raise RuntimeError("SOFOS_DB_PATH não configurado — não sei qual é o banco de verdade.")
    return Path(caminho)


def fazer_backup(pasta: Path, origem: Path | None = None, manter: int = MANTER) -> Path | None:
    """Faz o backup de hoje em `pasta`. Devolve o arquivo criado, ou None
    se o de hoje já existe. Levanta exceção se algo der errado — a cópia
    parcial nunca fica com o nome final."""
    origem = origem or caminho_banco()
    if not origem.exists():
        # Checado antes do connect: o sqlite3 criaria um banco vazio.
        raise FileNotFoundError(f"Banco não encontrado em {origem}")

    pasta.mkdir(parents=True, exist_ok=True)
    final = pasta / f"sofos-{date.today().isoformat()}.db"
    if final.exists():
        return None

    parcial = pasta / f".{final.name}.parcial"
    parcial.unlink(missing_ok=True)
    fonte = sqlite3.connect(str(origem), timeout=30)
    copia = sqlite3.connect(str(parcial))
    try:
        fonte.backup(copia)
        integridade = copia.execute("PRAGMA integrity_check").fetchone()[0]
        tabelas = copia.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
    finally:
        copia.close()
        fonte.close()
    if integridade != "ok" or tabelas == 0:
        parcial.unlink(missing_ok=True)
        raise RuntimeError(f"Cópia inválida (integrity_check={integridade!r}, tabelas={tabelas})")
    os.replace(parcial, final)

    # Nome com a data em ISO: ordem alfabética = ordem cronológica.
    for velho in sorted(pasta.glob("sofos-*.db"))[:-manter]:
        velho.unlink()
    return final


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(f"uso: {Path(sys.argv[0]).name} <pasta de destino>")
    destino = Path(sys.argv[1])
    log = destino / "backup.log"
    try:
        feito = fazer_backup(destino)
        msg = f"ok: {feito.name}" if feito else "já feito hoje"
    except Exception as exc:
        msg = f"FALHOU: {exc}"
    destino.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as f:
        from datetime import datetime
        f.write(f"[{datetime.now():%Y-%m-%d %H:%M}] {msg}\n")
    print(msg)
    sys.exit(0 if not msg.startswith("FALHOU") else 1)
