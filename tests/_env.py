# Importado como PRIMEIRA linha em todo módulo de teste, antes de
# qualquer import do próprio Sofos (db, config, files, context_manager,
# tools_registry, tasks...). config.py lê SOFOS_DB_PATH/SOFOS_FILES_ROOT/
# SOFOS_DOWNLOADS_ROOT do ambiente NA IMPORTAÇÃO — setar aqui garante que
# os testes nunca tocam no sofos.db real nem na pasta OneDrive real do
# Pedro, e sim num banco/pasta temporários isolados, únicos por execução
# da suíte (todo módulo de teste reaproveita o mesmo, já que o Python só
# executa este arquivo uma vez e cacheia o resultado).

import os
import tempfile
from pathlib import Path

# .resolve() aqui é essencial: no Windows, tempfile.mkdtemp() pode devolver
# um caminho em formato curto 8.3 (ex: "EXT_PE~1"), enquanto files._resolve
# normaliza os caminhos que testa com Path.resolve() (formato longo) antes
# de comparar contra a raiz permitida — sem canonicalizar aqui, a mesma
# pasta "bate diferente" nas duas formas e todo caminho válido seria
# rejeitado como "fora da área permitida".
_TEST_DIR = Path(tempfile.mkdtemp(prefix="sofus_test_")).resolve()

os.environ["SOFOS_DB_PATH"] = str(_TEST_DIR / "sofus_test.db")
os.environ["SOFOS_FILES_ROOT"] = str(_TEST_DIR / "files_root")
os.environ["SOFOS_DOWNLOADS_ROOT"] = str(_TEST_DIR / "downloads_root")

FILES_ROOT = Path(os.environ["SOFOS_FILES_ROOT"])
DOWNLOADS_ROOT = Path(os.environ["SOFOS_DOWNLOADS_ROOT"])
FILES_ROOT.mkdir(parents=True, exist_ok=True)
DOWNLOADS_ROOT.mkdir(parents=True, exist_ok=True)
