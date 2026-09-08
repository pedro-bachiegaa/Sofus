"""File-system tools for the LLM: list/read files, open them, and run
existing scripts — all sandboxed to SOFOS_FILES_ROOT (Pedro's OneDrive
folder, which covers Documentos, Área de Trabalho, etc). No tool here can
escape that root, create/edit/delete files, or run an arbitrary shell
string — run_script only executes a script that already exists on disk, by
path."""

import os
import re
import shlex
import subprocess
import sys
import webbrowser
from pathlib import Path

from config import SOFOS_DOWNLOADS_ROOT, SOFOS_FILES_ROOT
from tarefas import variar

MAX_LIST_ENTRIES = 200
MAX_OUTPUT_CHARS = 8000
SCRIPT_TIMEOUT_SECONDS = 30

_RUNNERS = {
    ".py": [sys.executable],
    ".bat": ["cmd", "/c"],
    ".cmd": ["cmd", "/c"],
    ".ps1": ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"],
}

# Downloads lives outside SOFOS_FILES_ROOT (see config.py) but is still
# fair game — reachable through the "Downloads/..." alias, and included as
# a second root in buscar_arquivo's search. Gravações do alarme (alarme.py)
# não precisam de alias — SOFOS_GRAVACOES_ROOT já mora DENTRO de
# SOFOS_FILES_ROOT (ver config.py), então caem no branch normal abaixo.
_EXTRA_ROOTS = {"downloads": SOFOS_DOWNLOADS_ROOT}


def _resolve(relative_path: str) -> Path:
    """Raises ValueError for anything that would escape an allowed root
    (SOFOS_FILES_ROOT, or an _EXTRA_ROOTS alias like "Downloads/...") —
    every tool below calls this before touching disk."""
    relative_path = relative_path.strip().strip("/\\")
    parts = Path(relative_path).parts if relative_path else ()

    if parts and parts[0].lower() in _EXTRA_ROOTS:
        root = _EXTRA_ROOTS[parts[0].lower()]
        candidate = (root / Path(*parts[1:])).resolve() if len(parts) > 1 else root.resolve()
    else:
        root = SOFOS_FILES_ROOT
        candidate = (root / relative_path).resolve()

    if candidate != root and root not in candidate.parents:
        raise ValueError(f"Caminho fora da pasta permitida: {relative_path}")
    return candidate


LIST_FILES_TOOL = {
    "type": "function",
    "function": {
        "name": "list_files",
        "description": (
            "Lista arquivos e pastas dentro da área permitida (a pasta OneDrive "
            "de Pedro, que cobre Documentos, Área de Trabalho, etc). Use um "
            "caminho relativo, ex: 'Documentos/IA' ou 'Área de Trabalho'. Deixe "
            "vazio para listar a raiz."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Caminho relativo à pasta OneDrive. Vazio para a raiz.",
                }
            },
            "required": [],
        },
    },
}


def list_files(path: str = "") -> str:
    try:
        target = _resolve(path)
    except ValueError as exc:
        return str(exc)

    if not target.exists():
        return f"Caminho não encontrado: {path or '.'}"
    if not target.is_dir():
        return f"'{path}' não é uma pasta."

    entries = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
    if not entries:
        return "Pasta vazia."

    lines = [f"- [{'pasta' if e.is_dir() else 'arquivo'}] {e.name}" for e in entries[:MAX_LIST_ENTRIES]]
    if len(entries) > MAX_LIST_ENTRIES:
        lines.append(f"... e mais {len(entries) - MAX_LIST_ENTRIES} itens.")
    return "\n".join(lines)


def resolve_path(relative_path: str) -> Path:
    """Wrapper público de _resolve — pro app.py validar caminho vindo do
    celular (download de arquivo) sem acessar o helper "privado" direto.
    Levanta ValueError pra qualquer caminho fora da área permitida."""
    return _resolve(relative_path)


def list_files_entries(path: str = "") -> list[dict]:
    """Mesma lógica do list_files, mas devolve dados estruturados (pra
    servir de JSON no /api/files/list, usado pela aba Arquivos do
    celular) em vez de texto formatado pro modelo."""
    target = _resolve(path)
    if not target.exists() or not target.is_dir():
        return []

    entries = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
    resultado = []
    for entry in entries[:MAX_LIST_ENTRIES]:
        is_dir = entry.is_dir()
        resultado.append(
            {
                "name": entry.name,
                "is_dir": is_dir,
                "size": None if is_dir else entry.stat().st_size,
            }
        )
    return resultado


BUSCAR_ARQUIVO_TOOL = {
    "type": "function",
    "function": {
        "name": "buscar_arquivo",
        "description": (
            "Procura um arquivo pelo nome (ou parte do nome) em toda a área "
            "permitida, sem precisar saber em qual pasta está — é uma busca "
            "de verdade, não a busca do Explorador de Arquivos do Windows. "
            "Use quando o usuário pedir para 'achar', 'localizar', "
            "'procurar' ou 'buscar' um arquivo. Se ele já disser a pasta "
            "certa, use list_files em vez disso (mais rápido)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "nome": {
                    "type": "string",
                    "description": "Nome do arquivo, ou parte dele, ex: 'relatorio' ou 'foto.jpg'.",
                }
            },
            "required": ["nome"],
        },
    },
}

# Pastas que só atrapalham uma busca por nome de arquivo — dependências,
# cache, controle de versão — nunca é isso que o Pedro está procurando.
_PASTAS_IGNORADAS_BUSCA = {"node_modules", "__pycache__", ".git", "venv", ".venv", "dist", "build"}
MAX_RESULTADOS_BUSCA = 30
LIMITE_ARQUIVOS_VARRIDOS_BUSCA = 50_000  # segurança contra a busca travar numa pasta gigante


def _buscar_candidatos_arquivo(nome: str) -> list[str]:
    """Lógica de busca de buscar_arquivo, sem formatação — devolve os
    caminhos relativos encontrados (mesmo formato que _resolve aceita de
    volta), pra quem precisa do resultado bruto (ex: correio.py, achando
    o arquivo certo pra anexar num e-mail)."""
    nome = nome.strip()
    if not nome:
        return []
    nome_lower = nome.lower()

    encontrados: list[str] = []
    varridos = 0
    limite_atingido = False

    # Raiz principal (OneDrive) sem prefixo, raízes extras (ex: Downloads
    # real do Windows) com o alias como prefixo do caminho relativo.
    raizes = [(SOFOS_FILES_ROOT, "")] + [(r, alias.capitalize()) for alias, r in _EXTRA_ROOTS.items()]

    for raiz_base, prefixo in raizes:
        if limite_atingido or len(encontrados) >= MAX_RESULTADOS_BUSCA:
            break
        if not raiz_base.exists():
            continue
        for raiz, pastas, arquivos in os.walk(raiz_base):
            pastas[:] = [p for p in pastas if p not in _PASTAS_IGNORADAS_BUSCA and not p.startswith(".")]
            for arquivo in arquivos:
                varridos += 1
                if varridos > LIMITE_ARQUIVOS_VARRIDOS_BUSCA:
                    limite_atingido = True
                    break
                if nome_lower in arquivo.lower():
                    relativo = Path(raiz).joinpath(arquivo).relative_to(raiz_base)
                    caminho = str(Path(prefixo) / relativo) if prefixo else str(relativo)
                    encontrados.append(caminho)
                    if len(encontrados) >= MAX_RESULTADOS_BUSCA:
                        break
            if limite_atingido or len(encontrados) >= MAX_RESULTADOS_BUSCA:
                break

    return encontrados


def buscar_candidatos_arquivo(nome: str) -> list[str]:
    """Wrapper público de _buscar_candidatos_arquivo — pro correio.py achar
    o arquivo certo pra anexar sem acessar o helper "privado" direto."""
    return _buscar_candidatos_arquivo(nome)


def buscar_arquivo(nome: str) -> str:
    encontrados = _buscar_candidatos_arquivo(nome)
    if not encontrados:
        return f"Não encontrei nenhum arquivo com '{nome}' no nome."

    linhas = "\n".join(f"- {c}" for c in encontrados)
    aviso = "\n\n(mostrando só os primeiros resultados, tem mais)" if len(encontrados) >= MAX_RESULTADOS_BUSCA else ""
    return f"Encontrei {len(encontrados)} arquivo(s):\n{linhas}{aviso}"


READ_FILE_TOOL = {
    "type": "function",
    "function": {
        "name": "read_file",
        "description": (
            "Lê o conteúdo de um arquivo de texto dentro da área permitida. Use "
            "para ver o conteúdo de código, notas, configs, etc."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Caminho relativo à pasta OneDrive, ex: 'Documentos/IA/README.md'.",
                }
            },
            "required": ["path"],
        },
    },
}


def read_file(path: str) -> str:
    try:
        target = _resolve(path)
    except ValueError as exc:
        return str(exc)

    if not target.exists():
        return f"Arquivo não encontrado: {path}"
    if not target.is_file():
        return f"'{path}' não é um arquivo."

    try:
        content = target.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        return f"Não consegui ler o arquivo: {exc}"

    if len(content) > MAX_OUTPUT_CHARS:
        content = content[:MAX_OUTPUT_CHARS] + f"\n\n[conteúdo cortado — arquivo tem {len(content)} caracteres no total]"
    return content


OPEN_PATH_TOOL = {
    "type": "function",
    "function": {
        "name": "open_path",
        "description": (
            "Abre um arquivo ou pasta no programa padrão do Windows (ex: abre uma "
            "pasta no Explorer, um PDF no leitor padrão). Use quando o usuário "
            "pedir para 'abrir' algo que já existe no computador dele."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Caminho relativo à pasta OneDrive do que abrir.",
                }
            },
            "required": ["path"],
        },
    },
}


def open_path(path: str) -> str:
    try:
        target = _resolve(path)
    except ValueError as exc:
        return str(exc)

    if not target.exists():
        return f"Caminho não encontrado: {path}"

    try:
        os.startfile(target)
    except Exception as exc:
        return f"Não consegui abrir: {exc}"
    return variar(
        f"Abri {target.name}.",
        f"{target.name} aberto.",
        f"Pronto, {target.name} está aberto.",
    )


OPEN_URL_TOOL = {
    "type": "function",
    "function": {
        "name": "open_url",
        "description": (
            "Abre um site no navegador padrão. Use quando o usuário pedir para "
            "'abrir' um site ou serviço online (ex: 'abre o YouTube', 'abre o "
            "Gmail', 'abre github.com')."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "URL ou domínio a abrir, ex: 'youtube.com' ou 'https://gmail.com'.",
                }
            },
            "required": ["url"],
        },
    },
}

_URL_SCHEME = re.compile(r"^https?://", re.IGNORECASE)


def open_url(url: str) -> str:
    url = url.strip()
    if not url:
        return "Nenhuma URL informada."
    if not _URL_SCHEME.match(url):
        url = f"https://{url}"
    try:
        webbrowser.open(url)
    except Exception as exc:
        return f"Não consegui abrir o navegador: {exc}"
    return variar(
        f"Abri {url} no navegador.",
        f"{url} aberto no navegador.",
        f"Pronto, {url} já está aberto.",
    )


RUN_SCRIPT_TOOL = {
    "type": "function",
    "function": {
        "name": "run_script",
        "description": (
            "Executa um script que já existe (.py, .bat, .cmd ou .ps1) dentro da "
            "área permitida e devolve a saída. Não cria nem edita scripts — só "
            "roda um que já existe. Use quando o usuário pedir para "
            "'rodar'/'executar' algo."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Caminho relativo à pasta OneDrive do script a rodar, ex: 'Área de Trabalho/script.py'.",
                },
                "args": {
                    "type": "string",
                    "description": "Argumentos de linha de comando, opcional.",
                },
            },
            "required": ["path"],
        },
    },
}


def run_script(path: str, args: str = "") -> str:
    try:
        target = _resolve(path)
    except ValueError as exc:
        return str(exc)

    if not target.exists() or not target.is_file():
        return f"Script não encontrado: {path}"

    ext = target.suffix.lower()
    runner = _RUNNERS.get(ext)
    if runner is None:
        return f"Só sei rodar scripts .py, .bat, .cmd ou .ps1 (recebi '{ext}')."

    command = [*runner, str(target)]
    if args:
        command.extend(shlex.split(args))

    try:
        result = subprocess.run(
            command,
            cwd=target.parent,
            capture_output=True,
            text=True,
            timeout=SCRIPT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return f"O script demorou mais de {SCRIPT_TIMEOUT_SECONDS}s e foi interrompido."
    except Exception as exc:
        return f"Não consegui rodar o script: {exc}"

    output = ((result.stdout or "") + (result.stderr or "")).strip() or "(sem saída)"
    if len(output) > MAX_OUTPUT_CHARS:
        output = output[:MAX_OUTPUT_CHARS] + "\n[saída cortada]"
    return f"Código de saída: {result.returncode}\n{output}"
