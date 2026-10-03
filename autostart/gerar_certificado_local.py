"""Gera um certificado HTTPS pra uma máquina do Sofos assinado por uma CA
própria ("Sofos CA"), válido pelo IP do Tailscale e pelo nome MagicDNS.

Por quê: o iPhone do Pedro não resolve nomes *.ts.net (restrição do Tempo
de Uso bloqueia o DNS do Tailscale), então o /mobile precisa ser acessado
pelo IP — e o certificado do `tailscale cert` só cobre o nome. Com a CA
instalada e marcada como confiável no iPhone uma única vez, o
https://<ip>:8000/mobile abre sem aviso (e Web Push continua funcionando,
já que segue sendo contexto seguro).

Uso (no PC principal, onde fica a chave da CA):
    venv\\Scripts\\python.exe autostart\\gerar_certificado_local.py desktop-4e7td12 100.118.121.5

Saída:
    certs/<maquina>-local.crt/.key   -> servidor_loop.ps1 prefere estes
    %LOCALAPPDATA%/Sofos/ca/          -> chave da CA (NUNCA no OneDrive)
    Sofos-CA.crt na pasta OneDrive/Documentos (só o certificado público,
    pra instalar no iPhone)
"""

import datetime as dt
import ipaddress
import os
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

PROJETO = Path(__file__).resolve().parent.parent
CA_DIR = Path(os.environ["LOCALAPPDATA"]) / "Sofos" / "ca"
TAILNET = "tail370c7b.ts.net"
# iOS recusa certificado de servidor com validade acima de 825 dias.
VALIDADE_SERVIDOR = dt.timedelta(days=820)
VALIDADE_CA = dt.timedelta(days=3650)


def _salvar_chave(chave, caminho: Path) -> None:
    caminho.write_bytes(chave.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    ))


def carregar_ou_criar_ca():
    CA_DIR.mkdir(parents=True, exist_ok=True)
    crt, key = CA_DIR / "sofos-ca.crt", CA_DIR / "sofos-ca.key"
    if crt.exists() and key.exists():
        return (x509.load_pem_x509_certificate(crt.read_bytes()),
                serialization.load_pem_private_key(key.read_bytes(), None))

    chave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Sofos CA")])
    agora = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(nome).issuer_name(nome)
        .public_key(chave.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(agora - dt.timedelta(days=1))
        .not_valid_after(agora + VALIDADE_CA)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(
            digital_signature=True, key_cert_sign=True, crl_sign=True,
            content_commitment=False, key_encipherment=False, data_encipherment=False,
            key_agreement=False, encipher_only=False, decipher_only=False,
        ), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(chave.public_key()), critical=False)
        .sign(chave, hashes.SHA256())
    )
    _salvar_chave(chave, key)
    crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert, chave


def gerar_servidor(maquina: str, ip: str, ca_cert, ca_chave) -> None:
    dns = f"{maquina}.{TAILNET}"
    chave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    agora = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, dns)]))
        .issuer_name(ca_cert.subject)
        .public_key(chave.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(agora - dt.timedelta(days=1))
        .not_valid_after(agora + VALIDADE_SERVIDOR)
        .add_extension(x509.SubjectAlternativeName([
            x509.IPAddress(ipaddress.ip_address(ip)), x509.DNSName(dns),
        ]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_chave.public_key()), critical=False)
        .sign(ca_chave, hashes.SHA256())
    )
    certs = PROJETO / "certs"
    certs.mkdir(exist_ok=True)
    _salvar_chave(chave, certs / f"{maquina}-local.key")
    # Cadeia completa (servidor + CA) — não custa nada e evita cliente
    # que não monta a cadeia sozinho.
    (certs / f"{maquina}-local.crt").write_bytes(
        cert.public_bytes(serialization.Encoding.PEM)
        + ca_cert.public_bytes(serialization.Encoding.PEM)
    )
    print(f"Certificado: certs/{maquina}-local.crt (IP {ip}, {dns}), válido até {cert.not_valid_after_utc:%d/%m/%Y}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    ca_cert, ca_chave = carregar_ou_criar_ca()
    gerar_servidor(sys.argv[1].lower(), sys.argv[2], ca_cert, ca_chave)
    publico = PROJETO.parent.parent / "Sofos-CA.crt"  # OneDrive/Documentos
    publico.write_bytes(ca_cert.public_bytes(serialization.Encoding.DER))
    print(f"CA pública pra instalar no iPhone: {publico}")
