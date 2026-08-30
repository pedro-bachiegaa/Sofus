"""Envio de arquivo por e-mail — hoje só cobre um caso: mandar um arquivo
do sandbox de files.py (pasta OneDrive do Pedro + alias Downloads) como
anexo pro próprio e-mail dele (SOFOS_EMAIL_DESTINO). Não é um cliente de
e-mail genérico (não lê caixa de entrada, não manda pra terceiros, não
compõe corpo livre) — dado sensível (senha de app do Gmail) e ação com
efeito colateral real do lado de fora, mantém escopo mínimo de propósito.
"""

import mimetypes
import smtplib
from email.message import EmailMessage
from pathlib import Path

from config import (
    SOFOS_EMAIL_APP_PASSWORD,
    SOFOS_EMAIL_DESTINO,
    SOFOS_EMAIL_SMTP_HOST,
    SOFOS_EMAIL_SMTP_PORT,
    SOFOS_EMAIL_USER,
)
from files import buscar_candidatos_arquivo, resolve_path
from tarefas import variar

# Limite real do Gmail é 25MB pro e-mail inteiro (corpo + anexo já
# codificado em base64, que engorda ~33%) — 20MB de arquivo cru é uma
# margem segura antes de estourar isso.
TAMANHO_MAXIMO_ANEXO = 20 * 1024 * 1024

ENVIAR_ARQUIVO_EMAIL_TOOL = {
    "type": "function",
    "function": {
        "name": "enviar_arquivo_email",
        "description": (
            "Manda um arquivo por e-mail para o próprio Pedro, como anexo. "
            "Use quando ele pedir para 'mandar'/'enviar' um arquivo 'por "
            "e-mail'/'pro e-mail'. Se não souber o caminho exato, use "
            "buscar_arquivo primeiro pra achar."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": (
                        "Caminho EXATO devolvido por buscar_arquivo, ou o "
                        "nome exato do arquivo como o usuário escreveu — "
                        "NUNCA invente um caminho ou nome de arquivo que "
                        "você não viu em nenhum resultado de ferramenta ou "
                        "na mensagem do usuário."
                    ),
                }
            },
            "required": ["path"],
        },
    },
}


def enviar_arquivo_email(path: str) -> str:
    if not SOFOS_EMAIL_USER or not SOFOS_EMAIL_APP_PASSWORD:
        return (
            "E-mail não configurado — falta SOFOS_EMAIL_USER e "
            "SOFOS_EMAIL_APP_PASSWORD no .env (senha de app do Gmail, não a "
            "senha normal da conta)."
        )
    if not SOFOS_EMAIL_DESTINO:
        return "E-mail não configurado — falta SOFOS_EMAIL_DESTINO (ou SOFOS_EMAIL_USER) no .env."

    try:
        alvo = resolve_path(path)
    except ValueError:
        alvo = None

    if alvo is None or not alvo.exists() or not alvo.is_file():
        # O modelo às vezes chuta uma pasta que não existe (ex: "Documentos/
        # Certificado Alura.pdf" pra um arquivo que na verdade está em
        # "Certificado/...") em vez de chamar buscar_arquivo antes — busca
        # só pelo NOME (Path(path).name), ignorando a pasta chutada, senão
        # a busca por substring nunca bate com o nome real do arquivo.
        nome_busca = Path(path).name
        candidatos = buscar_candidatos_arquivo(nome_busca)
        if not candidatos:
            return f"Não encontrei nenhum arquivo com '{nome_busca}' no nome."
        if len(candidatos) > 1:
            linhas = "\n".join(f"- {c}" for c in candidatos)
            return f"Achei mais de um arquivo com esse nome, qual desses?\n{linhas}"
        alvo = resolve_path(candidatos[0])

    tamanho = alvo.stat().st_size
    if tamanho > TAMANHO_MAXIMO_ANEXO:
        return (
            f"{alvo.name} tem {tamanho / (1024 * 1024):.1f}MB, grande demais "
            "pra mandar por e-mail (limite do Gmail é 25MB) — usa o servidor "
            "mobile pra baixar esse aí."
        )

    msg = EmailMessage()
    msg["Subject"] = f"Sofos: {alvo.name}"
    msg["From"] = SOFOS_EMAIL_USER
    msg["To"] = SOFOS_EMAIL_DESTINO
    msg.set_content(f"Arquivo enviado pelo Sofos a pedido do Pedro: {alvo.name}")

    tipo_mime, _ = mimetypes.guess_type(str(alvo))
    maintype, subtype = tipo_mime.split("/", 1) if tipo_mime else ("application", "octet-stream")
    msg.add_attachment(alvo.read_bytes(), maintype=maintype, subtype=subtype, filename=alvo.name)

    try:
        with smtplib.SMTP(SOFOS_EMAIL_SMTP_HOST, SOFOS_EMAIL_SMTP_PORT, timeout=20) as smtp:
            smtp.starttls()
            smtp.login(SOFOS_EMAIL_USER, SOFOS_EMAIL_APP_PASSWORD)
            smtp.send_message(msg)
    except Exception as exc:
        return f"Não consegui mandar o e-mail: {exc}"

    return variar(
        f"Mandei {alvo.name} por e-mail.",
        f"{alvo.name} enviado por e-mail.",
        f"Pronto, {alvo.name} já está no seu e-mail.",
    )
