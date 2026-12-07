"""Login único no iCloud pra localizacao.py. Rodar na máquina do servidor:

    venv\\Scripts\\python.exe scripts\\icloud_login.py

A senha e o código de verificação são digitados por você neste terminal; a
senha vai pro cofre do Windows (keyring). No fim, lista os aparelhos e
grava qual é o seu iPhone (setx).
"""

import getpass
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyicloud import PyiCloudService
from pyicloud.utils import store_password_in_keyring

from localizacao import PASTA_SESSAO

email = input("Seu Apple ID (e-mail): ").strip()
senha = getpass.getpass("Senha (não aparece na tela): ")
PASTA_SESSAO.mkdir(parents=True, exist_ok=True)
api = PyiCloudService(email, senha, cookie_directory=str(PASTA_SESSAO), with_family=False, refresh_interval=None)

if api.requires_2fa:
    api.request_2fa_code()
    codigo = input("Código de 6 dígitos que apareceu no seu aparelho: ").strip()
    if not api.validate_2fa_code(codigo):
        sys.exit("Código recusado.")
    api.trust_session()

store_password_in_keyring(email, senha)
print("\nAparelhos encontrados:")
for aparelho in api.devices:
    print(f"  - {aparelho['name']}")
nome = input("\nCopie aqui o nome do SEU iPhone: ").strip()
for variavel, valor in (("SOFOS_ICLOUD_EMAIL", email), ("SOFOS_ICLOUD_APARELHO", nome)):
    subprocess.run(["setx", variavel, valor], check=True, stdout=subprocess.DEVNULL)
print("\nPronto. Agora é só reiniciar o servidor (reiniciar.ps1).")
