# ============================================================
#  WIDGET.PY — Janela Flutuante do Sofos (versão completa)
#
#  Funcionalidades:
#  - 📨 Enviar   → manda texto para o Sofos responder
#  - 🔍 Ver Tela → captura a tela e descreve em português
#  - 🎤 Voz      → você fala, o Sofos ouve e responde em voz
#  - 👆 Clicar   → você diz o que clicar, ele clica
#  - 🔧 Código   → Sofos modifica o próprio código
#  - 🗑 Limpar   → apaga o histórico
#
#  O orquestrador analisa o que você escreveu/falou e decide
#  automaticamente qual módulo usar.
# ============================================================

import json
import os
import re
import socket
import subprocess
import threading
import time
import tkinter as tk
import webbrowser
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, scrolledtext

import ollama
import win32api
import win32event
import winerror
from dotenv import load_dotenv

import vision
import clique
import agente
from config import SOFOS_FILES_ROOT
from files import (
    LIST_FILES_TOOL,
    OPEN_PATH_TOOL,
    OPEN_URL_TOOL,
    READ_FILE_TOOL,
    RUN_SCRIPT_TOOL,
    list_files,
    open_path,
    open_url,
    read_file,
    run_script,
)

load_dotenv()

# ── Configurações ─────────────────────────────────────────

OLLAMA_HOST  = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")
MODELO_TEXTO = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
# Modelo pequeno/rápido usado só para decidir qual ferramenta de tarefa
# chamar (arquivo/script/site) — não precisa do peso do modelo de conversa.
MODELO_TAREFAS = os.getenv("OLLAMA_FILE_PLANNING_MODEL", "llama3.2:3b")

# Voz ativada por padrão? Pode desligar pra resposta só em texto
VOZ_ATIVADA = os.getenv("SOFOS_VOZ", "true").lower() == "true"

# ── Aprendizado (documenta fatos como .md no repo do Sofos) ─
# "aprende que X" escreve um arquivo novo em aprendizados/ — nunca dá git
# add/commit sozinho (regra de segurança), fica pro Pedro revisar e comitar
# quando quiser. Bypassa o modelo por completo: é regex determinística, sem
# chance de o modelo inventar o fato ou o nome do arquivo.
APRENDIZADOS_DIR = Path(__file__).resolve().parent / "aprendizados"
_APRENDER_PATTERN = re.compile(r"\b(?:aprend\w*|document\w*|anot\w*)\s+que\s+(.+)", re.IGNORECASE)


def _extrair_aprendizado(texto: str) -> str:
    m = _APRENDER_PATTERN.search(texto)
    return m.group(1).strip().rstrip(".") if m else ""


# Tudo que é sobre o Pedro vai pro mesmo arquivo, uma linha por fato, em
# terceira pessoa ("O Pedro trabalha..."). Esse único agente só tem um
# usuário mesmo, então "informação relacionada a mim" é sempre sobre ele.
PEDRO_APRENDIZADOS_PATH = APRENDIZADOS_DIR / "pedro.md"


def _reescrever_terceira_pessoa(fato: str) -> str:
    """Usa o modelo rápido (não o de conversa) só pra reformular a frase em
    terceira pessoa — regex não dá conta de conjugação verbal em português."""
    prompt = (
        "Reescreva esta frase em terceira pessoa, começando com 'O Pedro'. "
        "Responda só com a frase reescrita, sem aspas e sem explicação:\n\n" + fato
    )
    try:
        cliente = ollama.Client(host=OLLAMA_HOST)
        resposta = cliente.chat(
            model=MODELO_TAREFAS,
            messages=[{"role": "user", "content": prompt}],
            keep_alive="30m",
            options={"num_thread": 12},
        )
        texto = resposta["message"]["content"].strip().strip('"')
        return texto or f"O Pedro {fato}"
    except Exception:
        return f"O Pedro {fato}"


def documentar_aprendizado(fato: str) -> str:
    """Acrescenta uma linha em aprendizados/pedro.md e retorna o caminho
    relativo, ou string vazia se não havia fato nenhum pra documentar."""
    fato = fato.strip().rstrip(".")
    if not fato:
        return ""

    frase = _reescrever_terceira_pessoa(fato)

    APRENDIZADOS_DIR.mkdir(exist_ok=True)
    arquivo_novo = not PEDRO_APRENDIZADOS_PATH.exists()
    with open(PEDRO_APRENDIZADOS_PATH, "a", encoding="utf-8") as f:
        if arquivo_novo:
            f.write("# Sobre o Pedro\n\n")
        f.write(f"- {frase} ({datetime.now().strftime('%d/%m/%Y')})\n")
    return "aprendizados/pedro.md"


IDENTITY_PROMPT_WIDGET = (
    "Você é Sofos, o agente pessoal do Pedro. Responda sempre em português "
    "do Brasil, de forma direta e natural. Trate os fatos listados em "
    "'Coisas que você aprendeu' como verdadeiros, a menos que o usuário os "
    "corrija. Sempre que usar um desses fatos na resposta, diga de onde "
    "veio (o arquivo, marcado como [Fonte: ...], e a data ao lado do fato) "
    "— isso é importante pro Pedro conseguir conferir a origem da "
    "informação."
)


_DIAS_SEMANA = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]


def _bloco_data_hora() -> str:
    """O modelo não tem relógio nenhum — sem isso ele confunde "hoje" com
    qualquer data que apareça nos aprendizados (ex: achava que hoje era
    aniversário do Pedro porque só via a data de nascimento no contexto)."""
    agora = datetime.now()
    dia_semana = _DIAS_SEMANA[agora.weekday()]
    return f"Hoje é {agora.strftime('%d/%m/%Y')} ({dia_semana}), agora são {agora.strftime('%H:%M')}."


def _bloco_aprendizados() -> str:
    """Lê tudo que já foi documentado em aprendizados/*.md — é isso que dá
    ao chat normal acesso ao que 'aprende que X' guardou (escrever o .md
    sozinho não bastava: o chat nunca lia de volta). Cada bloco vem
    marcado com o caminho real do arquivo, pra o Sofos poder dizer de onde
    tirou a informação quando o Pedro perguntar."""
    if not APRENDIZADOS_DIR.is_dir():
        return "Você ainda não aprendeu nada específico sobre o usuário."
    partes = []
    for arq in sorted(APRENDIZADOS_DIR.glob("*.md")):
        conteudo = arq.read_text(encoding="utf-8", errors="replace").strip()
        if conteudo:
            partes.append(f"[Fonte: aprendizados/{arq.name}, no disco local do Pedro]\n{conteudo}")
    if not partes:
        return "Você ainda não aprendeu nada específico sobre o usuário."
    return (
        "Coisas que você aprendeu sobre o usuário (cada bloco tem a fonte "
        "entre colchetes — cite o arquivo e a data ao usar essa informação):"
        "\n\n" + "\n\n---\n\n".join(partes)
    )


def comitar_aprendizado(caminho_relativo: str) -> str:
    """git add + commit do arquivo — NUNCA dá push sozinho, isso fica
    sempre manual (ação visível pra fora, pede confirmação separada)."""
    base = Path(__file__).resolve().parent
    try:
        subprocess.run(["git", "add", caminho_relativo], cwd=base, check=True, capture_output=True, text=True)
        subprocess.run(
            ["git", "commit", "-m", f"Documenta aprendizado: {caminho_relativo}"],
            cwd=base, check=True, capture_output=True, text=True,
        )
    except subprocess.CalledProcessError as exc:
        saida = ((exc.stdout or "") + (exc.stderr or "")).strip()
        return f"Não consegui comitar: {saida[:300]}"
    return f"Comitei {caminho_relativo}. Ainda não dei push — isso só faço se você pedir separado."


# ── Tarefas (arquivos, scripts, navegador) ─────────────────
# Mesmo padrão determinístico usado no llm_client.py: nunca confiar no
# modelo pequeno pra decidir sozinho se deve chamar uma ferramenta — só
# oferece as ferramentas de tarefa quando um pré-filtro (verbo + alvo)
# já indica que é esse tipo de pedido.

# ── Sala do Futuro (projeto separado, servidor Flask local) ─
# "Expansão (Noturno)" não é um script isolado — é uma rota dentro do
# app.py desse projeto, acionada por um botão na página web depois que o
# servidor (INICIAR.bat) já está de pé. Por segurança, o Sofos só garante
# que o servidor está rodando e abre a página — quem clica no botão de
# processar é o Pedro, não a automação sozinha.
SALA_FUTURO_BAT = SOFOS_FILES_ROOT / "Área de Trabalho" / "sala-futuro-alerta" / "INICIAR.bat"
SALA_FUTURO_URL = "http://127.0.0.1:5000"
SALA_FUTURO_PORTA = 5000
# app.py grava aqui o resultado real de cada verificação (quantas
# atividades processou, ou nenhuma pendente) — sem isso o Sofos só sabia
# que tinha clicado no botão, não o que aconteceu depois, dentro do
# navegador.
ULTIMA_VERIFICACAO_PATH = SOFOS_FILES_ROOT / "Área de Trabalho" / "sala-futuro-alerta" / "ultima_verificacao.json"
TIMEOUT_VERIFICACAO_SEGUNDOS = 300


def _porta_aberta(host: str, porta: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, porta)) == 0


OPEN_SALA_FUTURO_TOOL = {
    "type": "function",
    "function": {
        "name": "open_sala_futuro",
        "description": (
            "Abre o site do Sala do Futuro (checador de atividades / Expansão "
            "Noturno) no navegador, iniciando o servidor local primeiro se ele "
            "ainda não estiver rodando. Use quando o usuário pedir para "
            "'abrir'/'rodar' o Sala do Futuro, a Expansão (Noturno), ou o "
            "checador de atividades — não existe um script separado pra isso."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "nome": {
                    "type": "string",
                    "description": "Nome da pessoa cujo login usar (opcional), ex: 'Pedro', 'Bia'.",
                },
                "verificar": {
                    "type": "boolean",
                    "description": "Se true, além de abrir e preencher, já clica em 'Verificar Expansão' sozinho.",
                },
            },
            "required": [],
        },
    },
}


def _montar_url_sala_futuro(nome: str, verificar: bool) -> str:
    params = []
    if nome:
        params.append(f"login={nome}")
    if verificar:
        params.append("auto=1")
    return f"{SALA_FUTURO_URL}/?{'&'.join(params)}" if params else SALA_FUTURO_URL


def _esperar_resultado_verificacao(desde: float) -> str:
    """Espera app.py terminar de processar e gravar o resultado real — o
    processamento (login + Playwright) pode levar minutos, então isso
    bloqueia a thread de fundo até um resultado novo aparecer ou estourar
    o timeout."""
    limite = time.time() + TIMEOUT_VERIFICACAO_SEGUNDOS
    while time.time() < limite:
        if ULTIMA_VERIFICACAO_PATH.exists():
            try:
                status = json.loads(ULTIMA_VERIFICACAO_PATH.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                status = None
            if status and status.get("quando", 0) > desde:
                if not status.get("sucesso"):
                    return f"Deu erro ao processar: {status.get('mensagem', 'motivo desconhecido')}."
                atividades = status.get("atividades") or []
                if not atividades:
                    return "Verifiquei — não tinha nenhuma atividade pendente."
                lista = ", ".join(atividades)
                return f"Verifiquei e processei {len(atividades)} atividade(s): {lista}."
        time.sleep(2)
    return "Cliquei em Verificar Expansão, mas não vi o resultado terminar a tempo — confere direto na página."


def open_sala_futuro(nome: str = "", verificar: bool = False) -> str:
    desde = time.time()
    ja_estava_rodando = _porta_aberta("127.0.0.1", SALA_FUTURO_PORTA)
    url = _montar_url_sala_futuro(nome, verificar)

    if verificar and nome:
        mensagem_ok = f"Abri o Sala do Futuro com o login de {nome} e cliquei em Verificar Expansão."
    elif nome:
        mensagem_ok = f"Abri o Sala do Futuro com o login de {nome} — confere os campos."
    else:
        mensagem_ok = "Abri o Sala do Futuro — clica no botão de Expansão Noturno pra processar."

    if not ja_estava_rodando:
        if not SALA_FUTURO_BAT.exists():
            return f"Não encontrei o INICIAR.bat em {SALA_FUTURO_BAT}."
        if nome or verificar:
            # app.py abre o navegador sozinho ~1s depois de subir (fix de uma
            # sessão anterior) — passamos login/auto por variável de ambiente
            # pra ele já abrir com a URL certa, em vez de abrirmos de novo
            # aqui (duplicaria a aba, mesmo bug já corrigido antes).
            if nome:
                os.environ["SOFOS_LOGIN_PADRAO"] = nome
            if verificar:
                os.environ["SOFOS_LOGIN_AUTO"] = "1"
        os.startfile(SALA_FUTURO_BAT)
        subiu = False
        for _ in range(20):
            time.sleep(1)
            if _porta_aberta("127.0.0.1", SALA_FUTURO_PORTA):
                subiu = True
                break
        if not subiu:
            return "Iniciei o Sala do Futuro, mas o servidor não respondeu a tempo."
        if verificar:
            return f"{mensagem_ok} {_esperar_resultado_verificacao(desde)}"
        return mensagem_ok

    try:
        webbrowser.open(url)
    except Exception as exc:
        return f"Servidor já estava rodando, mas não consegui abrir o navegador: {exc}"
    if verificar:
        return f"{mensagem_ok} {_esperar_resultado_verificacao(desde)}"
    return mensagem_ok


# Login de cada pessoa pro Sala do Futuro (RA/Dígito/Senha), um .txt por
# pessoa dentro de logins/ — ex: logins/Pedro.txt, logins/Bia.txt. O Sofos
# só LÊ e MOSTRA na tela (além de pré-preencher a página, ver app.py desse
# projeto) — não digita nada sozinho via clique na tela (mais confiável,
# sem risco de digitar na janela errada se o foco não estiver no navegador).
# ATENÇÃO: fica em texto puro, sem criptografia — troca que o Pedro
# escolheu (simplicidade em vez de segurança extra), registrado aqui pra
# não ser um detalhe escondido.
LOGINS_DIR = SOFOS_FILES_ROOT / "Área de Trabalho" / "sala-futuro-alerta" / "logins"
# "login" sozinho (sem nome) é um atalho genérico pro dono do PC — os nomes
# de verdade vêm dinamicamente dos arquivos em logins/, então adicionar
# gente nova não pede mexer em código, só criar o .txt.
_LOGIN_GENERICO_PATTERN = re.compile(r"\blogin\b", re.IGNORECASE)

# Apelidos/variações que o Whisper já confundiu na prática pra cada nome —
# nome próprio é sempre frágil no reconhecimento de voz. Cada entrada aqui é
# uma transcrição errada real observada, apontando pro arquivo certo. Pra
# adicionar mais uma variação, só incluir uma linha nova.
_APELIDOS_PESSOA = {
    "tiago": "Thiago",   # "Thiago" costuma sair sem H (H é mudo em português)
    "kaue": "Caue",
    "kawe": "Caue",
    "kawai": "Caue",
    "cauê": "Caue",
    "preto": "Pedro",    # confundido com "Pedro" nos testes anteriores
}


def _pessoas_disponiveis() -> list[str]:
    if not LOGINS_DIR.is_dir():
        return []
    return [p.stem for p in LOGINS_DIR.glob("*.txt")]


def _extrair_pessoa(texto: str) -> str:
    """Acha, no texto, o nome de alguém que tem um .txt em logins/ — testa o
    nome real primeiro, depois os apelidos/variações conhecidas do Whisper
    (_APELIDOS_PESSOA), e por fim o atalho genérico "login" pro Pedro."""
    texto_lower = texto.lower()
    pessoas = _pessoas_disponiveis()
    for pessoa in pessoas:
        if re.search(rf"\b{re.escape(pessoa.lower())}\b", texto_lower):
            return pessoa
    for apelido, pessoa in _APELIDOS_PESSOA.items():
        if re.search(rf"\b{re.escape(apelido)}\b", texto_lower) and pessoa in pessoas:
            return pessoa
    if _LOGIN_GENERICO_PATTERN.search(texto) and "Pedro" in pessoas:
        return "Pedro"
    return ""


def ler_login(nome: str) -> str:
    caminho = LOGINS_DIR / f"{nome}.txt"
    if not caminho.exists():
        return f"Não encontrei login de {nome} em {LOGINS_DIR}."
    conteudo = caminho.read_text(encoding="utf-8", errors="replace").strip()
    if not conteudo:
        return f"{caminho.name} está vazio — preenche RA/Dígito/Senha nele primeiro."
    return conteudo


# Atalho determinístico: "expansão"/"sala do futuro" SEMPRE significa
# open_sala_futuro — testado na prática e o modelo pequeno não segue essa
# regra de forma confiável quando tem que escolher entre várias ferramentas
# (inventa uma URL tipo "expansao.org" em vez de chamar a ferramenta certa).
# Então nem oferece a escolha pra esse caso: pula o modelo inteiro.
_SALA_FUTURO_PATTERN = re.compile(
    r"\b(expans[aã]o|sala([ -]do[ -]futuro)?)\b", re.IGNORECASE
)

# "rodar script" genérico (sem nome de arquivo) também aponta pro Sala do
# Futuro enquanto for o único script real do Pedro — quando ele tiver mais
# de um, isso deixa de ser seguro e precisa virar uma pergunta (qual
# script?) em vez de um atalho fixo.
_SCRIPT_GENERICO_PATTERN = re.compile(
    r"\b(rod\w+|execut\w+|inici\w+)\s+(o\s+|meu\s+)?scripts?\b", re.IGNORECASE
)
_TEM_NOME_DE_ARQUIVO = re.compile(r"\.\w{2,4}\b")


def _eh_script_generico(texto: str) -> bool:
    return bool(_SCRIPT_GENERICO_PATTERN.search(texto) and not _TEM_NOME_DE_ARQUIVO.search(texto))

TASK_TOOLS = [LIST_FILES_TOOL, READ_FILE_TOOL, OPEN_PATH_TOOL, RUN_SCRIPT_TOOL, OPEN_URL_TOOL, OPEN_SALA_FUTURO_TOOL]
TASK_TOOLS_BY_NAME = {
    "list_files": list_files,
    "read_file": read_file,
    "open_path": open_path,
    "run_script": run_script,
    "open_url": open_url,
    "open_sala_futuro": open_sala_futuro,
}
MAX_TASK_ITERATIONS = 3

_VERBO_TAREFA = re.compile(
    r"\b(abr[ae]|abrir|list\w+|mostr\w+|leia|ler|conte[uú]do|rod[ae]|rodar|"
    r"execut\w+|inici\w+|acess\w+|pesquis\w+|busc\w+|procur\w+|verific\w+)\b",
    re.IGNORECASE,
)
_VERIFICAR_PATTERN = re.compile(r"\bverific\w+\b", re.IGNORECASE)
_ALVO_TAREFA = re.compile(
    r"\b(arquivos?|pastas?|scripts?|document\w+|desktop|[aá]rea de trabalho|"
    r"onedrive|computador|diret[oó]rio|site|navegador|internet|p[aá]gina|"
    r"google|youtube|gmail|github|link|expans[aã]o|sala|"
    r"atividades?)\b",
    re.IGNORECASE,
)


def _eh_pedido_de_tarefa(texto: str) -> bool:
    """Pré-filtro barato: só considera 'tarefa' se tiver um verbo de ação E
    um alvo (arquivo/pasta/script/site) — evita disparar em conversa normal."""
    return bool(_VERBO_TAREFA.search(texto) and _ALVO_TAREFA.search(texto))


TAREFA_SYSTEM = """Você é Sofos. Pedro pediu algo envolvendo arquivos, pastas,
scripts, um site ou o Sala do Futuro — você tem ferramentas REAIS para isso:
list_files, read_file, open_path, run_script, open_url, open_sala_futuro.
Chame a ferramenta certa agora, com os argumentos corretos. "Expansão",
"Expansão Noturno" e "Sala do Futuro" sempre significam open_sala_futuro —
não existe um script separado com esse nome, não tente list_files ou
run_script para isso. Nunca invente nomes de arquivo ou conteúdo — se não
souber o caminho exato de um arquivo, use list_files primeiro para descobrir
o que existe de verdade."""


def _resolver_tarefa(texto: str, cliente: "ollama.Client", status_cb) -> list[str]:
    """Roda o planejamento com o modelo rápido, executa as ferramentas reais
    chamadas e retorna a lista de resultados ('ferramenta(args): resultado').
    Lista vazia se o modelo não chamou nenhuma ferramenta."""
    if _SALA_FUTURO_PATTERN.search(texto) or _eh_script_generico(texto):
        pessoa = _extrair_pessoa(texto)
        verificar = bool(_VERIFICAR_PATTERN.search(texto))
        status_cb("Executando open_sala_futuro...")
        resultado = open_sala_futuro(pessoa, verificar)
        if pessoa:
            status_cb("Lendo login...")
            resultado += "\n\n" + ler_login(pessoa)
        return [f"open_sala_futuro({{}}):\n{resultado}"]

    mensagens = [
        {"role": "system", "content": TAREFA_SYSTEM},
        {"role": "user", "content": texto},
    ]
    resultados: list[str] = []
    for _ in range(MAX_TASK_ITERATIONS):
        resposta = cliente.chat(
            model=MODELO_TAREFAS,
            messages=mensagens,
            tools=TASK_TOOLS,
            stream=False,
            keep_alive="30m",
            options={"num_thread": 12},
        )
        chamadas = resposta.message.tool_calls
        if not chamadas:
            break
        mensagens.append(
            {"role": "assistant", "content": resposta.message.content or "", "tool_calls": chamadas}
        )
        viu_list_files = False
        for chamada in chamadas:
            nome = chamada.function.name
            args = chamada.function.arguments
            status_cb(f"Executando {nome}...")
            handler = TASK_TOOLS_BY_NAME.get(nome)
            resultado = handler(**args) if handler else f"Ferramenta desconhecida: {nome}"
            resultados.append(f"{nome}({args}):\n{resultado}")
            mensagens.append({"role": "tool", "tool_name": nome, "content": resultado})
            viu_list_files = viu_list_files or nome == "list_files"
        # Só um list_files (descoberta) justifica outra rodada — as demais
        # ferramentas já são a resposta final, sem chamada de acompanhamento.
        if not viu_list_files:
            break
    return resultados

# ── Cores e fontes ─────────────────────────────────────────

COR_FUNDO       = "#0d1117"
COR_TEXTO       = "#e6edf3"
COR_BOTAO       = "#21262d"
COR_BOTAO_HOVER = "#30363d"
COR_DESTAQUE    = "#58a6ff"
COR_ENTRADA     = "#161b22"
COR_ERRO        = "#f85149"
COR_AVISO       = "#d29922"
COR_SUCESSO     = "#3fb950"

FONTE_NORMAL  = ("Consolas", 10)
FONTE_TITULO  = ("Consolas", 11, "bold")
FONTE_PEQUENA = ("Consolas", 8)

TRANSPARENCIA  = 0.92
LARGURA_JANELA = 440
ALTURA_JANELA  = 560


# ── Janela flutuante ──────────────────────────────────────

class JanelaFlutuante:

    def __init__(self, raiz: tk.Tk):
        self.raiz = raiz
        self._codigo_pendente = None   # código gerado aguardando confirmação
        self._arquivo_pendente = None  # arquivo que será modificado
        self._commit_pendente = None   # caminho relativo (aprendizados/x.md) aguardando confirmação de commit
        self._x_inicio = 0
        self._y_inicio = 0
        self._configurar_janela()
        self._montar_interface()

    # ── Configuração da janela ─────────────────────────────

    def _configurar_janela(self):
        self.raiz.overrideredirect(True)           # sem borda
        self.raiz.attributes("-topmost", True)     # sempre por cima
        self.raiz.attributes("-alpha", TRANSPARENCIA)
        self.raiz.configure(bg=COR_FUNDO)
        largura_tela = self.raiz.winfo_screenwidth()
        pos_x = largura_tela - LARGURA_JANELA - 30
        self.raiz.geometry(f"{LARGURA_JANELA}x{ALTURA_JANELA}+{pos_x}+30")

    # ── Interface gráfica ──────────────────────────────────

    def _montar_interface(self):
        # Barra de título (também usada para arrastar)
        self.barra = tk.Frame(self.raiz, bg=COR_DESTAQUE, height=32, cursor="fleur")
        self.barra.pack(fill="x")
        self.barra.pack_propagate(False)

        tk.Label(
            self.barra, text="  🤖  SOFOS",
            bg=COR_DESTAQUE, fg=COR_FUNDO, font=FONTE_TITULO,
        ).pack(side="left", pady=5)

        # Botão de fechar
        btn_x = tk.Label(
            self.barra, text="  ×  ",
            bg=COR_DESTAQUE, fg=COR_FUNDO,
            font=("Consolas", 14, "bold"), cursor="hand2",
        )
        btn_x.pack(side="right")
        btn_x.bind("<Button-1>", lambda e: self.raiz.destroy())

        # Ativa arrastar ao clicar na barra
        self.barra.bind("<ButtonPress-1>", self._iniciar_arraste)
        self.barra.bind("<B1-Motion>",     self._mover_janela)

        # Área de saída (respostas)
        frame_saida = tk.Frame(self.raiz, bg=COR_FUNDO, padx=8, pady=8)
        frame_saida.pack(fill="both", expand=True)

        self.saida = scrolledtext.ScrolledText(
            frame_saida,
            bg=COR_ENTRADA, fg=COR_TEXTO, font=FONTE_NORMAL,
            wrap=tk.WORD, state="disabled", relief="flat", bd=0,
            padx=8, pady=8, insertbackground=COR_DESTAQUE,
        )
        self.saida.pack(fill="both", expand=True)

        # Estilos de texto
        self.saida.tag_config("destaque", foreground=COR_DESTAQUE)
        self.saida.tag_config("erro",     foreground=COR_ERRO)
        self.saida.tag_config("sistema",  foreground="#8b949e")
        self.saida.tag_config("aviso",    foreground=COR_AVISO)
        self.saida.tag_config("sucesso",  foreground=COR_SUCESSO)
        self.saida.tag_config("codigo",   foreground="#79c0ff", font=("Consolas", 9))

        # Separador
        tk.Frame(self.raiz, bg=COR_BOTAO, height=1).pack(fill="x")

        # Campo de entrada
        frame_entrada = tk.Frame(self.raiz, bg=COR_FUNDO, padx=8, pady=6)
        frame_entrada.pack(fill="x")

        self.entrada = tk.Entry(
            frame_entrada,
            bg=COR_ENTRADA, fg=COR_TEXTO, font=FONTE_NORMAL,
            relief="flat", bd=4, insertbackground=COR_DESTAQUE,
        )
        self.entrada.pack(fill="x", ipady=4)
        self.entrada.bind("<Return>", lambda e: self._processar_entrada())
        self._set_placeholder("Digite ou fale um comando...")

        # Fila de botões — linha 1
        frame_b1 = tk.Frame(self.raiz, bg=COR_FUNDO, padx=8, pady=3)
        frame_b1.pack(fill="x")

        self.btn_enviar = self._criar_botao(frame_b1, "📨 Enviar",   self._processar_entrada)
        self.btn_tela   = self._criar_botao(frame_b1, "🔍 Ver Tela", self._ver_tela)
        self.btn_voz    = self._criar_botao(frame_b1, "🎤 Voz",      self._ouvir_e_processar)

        self.btn_enviar.pack(side="left", padx=(0, 4))
        self.btn_tela.pack(side="left",   padx=(0, 4))
        self.btn_voz.pack(side="left",    padx=(0, 4))

        # Fila de botões — linha 2
        frame_b2 = tk.Frame(self.raiz, bg=COR_FUNDO, padx=8, pady=3)
        frame_b2.pack(fill="x")

        self.btn_limpar = self._criar_botao(frame_b2, "🗑 Limpar", self._limpar)
        self.btn_limpar.pack(side="right")

        self._todos_botoes = [self.btn_enviar, self.btn_tela, self.btn_voz, self.btn_limpar]

        # Barra de status
        self.status = tk.Label(
            self.raiz, text="Pronto.",
            bg=COR_FUNDO, fg="#8b949e", font=FONTE_PEQUENA, anchor="w", padx=10,
        )
        self.status.pack(fill="x", pady=(0, 4))

        # Boas-vindas
        self._mostrar("sistema", "Sofos iniciado. Olá! 👋\n")
        self._mostrar("sistema", f"Modelo: {MODELO_TEXTO}\n")
        self._mostrar("sistema", f"Voz: {'ativada 🔊' if VOZ_ATIVADA else 'desativada 🔇'}\n")
        self._mostrar("sistema", "─" * 45 + "\n\n")
        self._mostrar("sistema", "Comandos disponíveis:\n")
        self._mostrar("sistema", "  • Perguntas → resposta em texto e voz\n")
        self._mostrar("sistema", "  • 'clica em X' → clica na tela\n")
        self._mostrar("sistema", "  • 'adiciona X no widget' → modifica o código\n")
        self._mostrar("sistema", "─" * 45 + "\n\n")

    # ── Arrastar janela ────────────────────────────────────

    def _iniciar_arraste(self, evento):
        self._x_inicio = evento.x
        self._y_inicio = evento.y

    def _mover_janela(self, evento):
        x = self.raiz.winfo_pointerx() - self._x_inicio
        y = self.raiz.winfo_pointery() - self._y_inicio
        self.raiz.geometry(f"+{x}+{y}")

    # ── Criação de botões ──────────────────────────────────

    def _criar_botao(self, pai, texto, comando):
        btn = tk.Button(
            pai, text=texto, command=comando,
            bg=COR_BOTAO, fg=COR_TEXTO, font=FONTE_PEQUENA,
            relief="flat", bd=0, padx=10, pady=5,
            cursor="hand2", activebackground=COR_BOTAO_HOVER,
            activeforeground=COR_TEXTO,
        )
        btn.bind("<Enter>", lambda e: btn.configure(bg=COR_BOTAO_HOVER))
        btn.bind("<Leave>", lambda e: btn.configure(bg=COR_BOTAO))
        return btn

    # ── Placeholder ────────────────────────────────────────

    def _set_placeholder(self, texto):
        self.entrada.insert(0, texto)
        self.entrada.configure(fg="#8b949e")

        def _ao_focar(evento):
            if self.entrada.get() == texto:
                self.entrada.delete(0, "end")
                self.entrada.configure(fg=COR_TEXTO)

        def _ao_desfocar(evento):
            if not self.entrada.get():
                self.entrada.insert(0, texto)
                self.entrada.configure(fg="#8b949e")

        self.entrada.bind("<FocusIn>",  _ao_focar)
        self.entrada.bind("<FocusOut>", _ao_desfocar)

    # ── Orquestrador principal ─────────────────────────────

    def _processar_texto(self, texto: str):
        """
        Recebe um texto (digitado ou transcrito por voz) e decide
        qual módulo usar:

        1. Se for confirmação de código pendente → aplica a modificação
        2. Se for pedido de aprendizado ("aprende que X") → documenta em .md
        3. Se for pedido de tarefa (arquivo/script/site) → ferramentas reais
        4. Se for comando de clique → clique.clicar_em()
        5. Se for pedido de modificação de código → agente.gerar_modificacao()
        6. Caso contrário → Ollama (resposta de texto/voz)
        """
        if not texto or texto == "Digite ou fale um comando...":
            return

        self._mostrar("destaque", f"Você: {texto}\n")

        # ── Caso 1: Confirmação de código pendente ─────────
        if self._codigo_pendente:
            texto_lower = texto.lower().strip()

            if texto_lower in ["sim", "s", "yes", "y", "confirma", "aplica", "ok"]:
                threading.Thread(
                    target=self._aplicar_codigo_pendente,
                    daemon=True,
                ).start()
                return

            if texto_lower in ["não", "nao", "n", "no", "cancela", "cancelar"]:
                self._codigo_pendente = None
                self._arquivo_pendente = None
                self._mostrar("aviso", "Sofos: Modificação cancelada.\n\n")
                self._atualizar_status("Pronto.")
                return

        # ── Caso 1b: Confirmação de commit pendente ────────
        if self._commit_pendente:
            texto_lower = texto.lower().strip()

            if texto_lower in ["sim", "s", "yes", "y", "confirma", "comita", "ok"]:
                threading.Thread(target=self._comitar_pendente, daemon=True).start()
                return

            if texto_lower in ["não", "nao", "n", "no", "cancela", "cancelar"]:
                self._commit_pendente = None
                self._mostrar("aviso", "Sofos: Ok, não comitei.\n\n")
                self._atualizar_status("Pronto.")
                return

        # ── Caso 2: Aprendizado ("aprende que X") ──────────
        fato = _extrair_aprendizado(texto)
        if fato:
            threading.Thread(
                target=self._executar_aprendizado,
                args=(fato,),
                daemon=True,
            ).start()
            return

        # ── Caso 3: Tarefa (arquivo, script, navegador) ────
        # Checado ANTES do clique: "abre X" também bate no detector de
        # clique (clique.py), mas um alvo conhecido (arquivo/site/Sala do
        # Futuro) é sempre tarefa real, nunca um elemento pra clicar na tela.
        if _eh_pedido_de_tarefa(texto):
            threading.Thread(
                target=self._executar_tarefa,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 4: Comando de clique ──────────────────────
        alvo_clique = clique.detectar_comando_clique(texto)
        if alvo_clique:
            threading.Thread(
                target=self._executar_clique,
                args=(alvo_clique,),
                daemon=True,
            ).start()
            return

        # ── Caso 5: Modificação de código ─────────────────
        eh_mod, instrucao, arquivo = agente.detectar_comando_modificacao(texto)
        if eh_mod:
            threading.Thread(
                target=self._gerar_modificacao,
                args=(instrucao, arquivo),
                daemon=True,
            ).start()
            return

        # ── Caso 6: Pergunta normal para o Ollama ─────────
        threading.Thread(
            target=self._chamar_ollama_texto,
            args=(texto,),
            daemon=True,
        ).start()

    def _processar_entrada(self):
        """Chamado quando o usuário clica em Enviar ou pressiona Enter."""
        texto = self.entrada.get().strip()
        self.entrada.delete(0, "end")
        self._processar_texto(texto)

    # ── Ações dos botões ───────────────────────────────────

    def _ver_tela(self):
        """Captura a tela e descreve em português."""
        self._mostrar("destaque", "Você: [capturando tela...]\n")
        threading.Thread(target=self._chamar_ollama_visao, daemon=True).start()

    def _ouvir_e_processar(self):
        """Grava o microfone, transcreve e processa o comando."""
        threading.Thread(target=self._fluxo_voz, daemon=True).start()

    def _limpar(self):
        self.saida.configure(state="normal")
        self.saida.delete("1.0", "end")
        self.saida.configure(state="disabled")
        self._atualizar_status("Histórico limpo.")

    # ── Chamadas aos módulos (em threads) ──────────────────

    def _fluxo_voz(self):
        """Ouve o microfone e processa o que foi dito."""
        self._atualizar_status("🎤 Ouvindo... (fale agora!)")
        self._desabilitar_botoes()

        try:
            import voz
            texto = voz.ouvir()

            if not texto:
                self._mostrar("aviso", "Sofos: Não entendi. Tente novamente.\n\n")
                self._atualizar_status("Pronto.")
                return

            # Mostra o que foi ouvido na tela
            self._mostrar("destaque", f"Você (voz): {texto}\n")

            # Processa o texto normalmente
            self._processar_texto_interno(texto)

        except ImportError:
            self._mostrar("erro", "Erro: instale faster-whisper e sounddevice\n\n")
        except Exception as e:
            self._mostrar("erro", f"Erro de voz: {e}\n\n")
            print(f"Erro voz: {e}")
        finally:
            self._habilitar_botoes()

    def _processar_texto_interno(self, texto: str):
        """
        Versão interna do processador de texto — não desabilita botões
        (pois já foram desabilitados pelo fluxo de voz).
        """
        if self._commit_pendente:
            texto_lower = texto.lower().strip()
            if texto_lower in ["sim", "s", "yes", "y", "confirma", "comita", "ok"]:
                self._comitar_pendente()
                return
            if texto_lower in ["não", "nao", "n", "no", "cancela", "cancelar"]:
                self._commit_pendente = None
                self._mostrar("aviso", "Sofos: Ok, não comitei.\n\n")
                self._atualizar_status("Pronto.")
                return

        fato = _extrair_aprendizado(texto)
        if fato:
            self._executar_aprendizado(fato)
            return

        if _eh_pedido_de_tarefa(texto):
            self._executar_tarefa(texto)
            return

        alvo_clique = clique.detectar_comando_clique(texto)
        if alvo_clique:
            self._executar_clique(alvo_clique)
            return

        eh_mod, instrucao, arquivo = agente.detectar_comando_modificacao(texto)
        if eh_mod:
            self._gerar_modificacao(instrucao, arquivo)
            return

        self._chamar_ollama_texto(texto)

    def _chamar_ollama_texto(self, pergunta: str):
        """Envia pergunta ao Ollama e exibe + fala a resposta."""
        self._atualizar_status("Pensando...")
        self._desabilitar_botoes()

        try:
            cliente = ollama.Client(host=OLLAMA_HOST)
            mensagens = [
                {"role": "system", "content": f"{IDENTITY_PROMPT_WIDGET}\n\n{_bloco_data_hora()}\n\n{_bloco_aprendizados()}"},
                {"role": "user", "content": pergunta},
            ]
            resposta = cliente.chat(
                model=MODELO_TEXTO,
                messages=mensagens,
            )
            texto = resposta["message"]["content"]
            self._mostrar("normal", f"Sofos: {texto}\n\n")
            self._atualizar_status("Pronto.")

            if VOZ_ATIVADA:
                import voz
                voz.falar(texto)

        except Exception as e:
            self._mostrar("erro", f"Erro: {e}\n\n")
            self._atualizar_status("Erro ao conectar com o Ollama.")
        finally:
            self._habilitar_botoes()

    def _chamar_ollama_visao(self):
        """Captura a tela, descreve em inglês e traduz para português."""
        self._atualizar_status("Capturando tela...")
        self._desabilitar_botoes()

        try:
            # moondream descreve em inglês
            descricao_en = vision.perguntar_sobre_tela(
                "Describe everything you see on the screen in detail. "
                "What apps are open? What text is visible? "
                "What is the main content on screen?"
            )

            # qwen2.5 traduz para português
            self._atualizar_status("Traduzindo...")
            cliente = ollama.Client(host=OLLAMA_HOST)
            traducao = cliente.chat(
                model=MODELO_TEXTO,
                messages=[{
                    "role": "user",
                    "content": (
                        "Traduza para português brasileiro de forma natural, "
                        f"sem adicionar nada além da tradução: {descricao_en}"
                    )
                }]
            )
            resposta_pt = traducao["message"]["content"]

            self._mostrar("normal", f"Sofos (visão): {resposta_pt}\n\n")
            self._atualizar_status("Pronto.")

            if VOZ_ATIVADA:
                import voz
                voz.falar(resposta_pt)

        except Exception as e:
            self._mostrar("erro", f"Erro de visão: {e}\n\n")
            self._atualizar_status("Erro na captura de tela.")
        finally:
            self._habilitar_botoes()

    def _executar_clique(self, alvo: str):
        """Localiza o elemento na tela e clica nele."""
        self._atualizar_status(f"Procurando '{alvo}' na tela...")
        self._desabilitar_botoes()

        try:
            resultado = clique.clicar_em(alvo)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")

            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)

        except Exception as e:
            self._mostrar("erro", f"Erro ao clicar: {e}\n\n")
            self._atualizar_status("Erro no clique.")
        finally:
            self._habilitar_botoes()

    def _executar_aprendizado(self, fato: str):
        """Escreve o fato como .md em aprendizados/ — sem chamar nenhum
        modelo (regex determinística), sem risco de o fato sair distorcido.
        Depois pergunta se já pode comitar (nunca comita sem confirmar)."""
        self._atualizar_status("Documentando...")
        self._desabilitar_botoes()
        try:
            caminho_relativo = documentar_aprendizado(fato)
            if not caminho_relativo:
                resultado = "Não entendi o que devo aprender — pode repetir?"
                self._mostrar("aviso", f"Sofos: {resultado}\n\n")
            else:
                self._commit_pendente = caminho_relativo
                resultado = f"Documentei isso em {caminho_relativo}. Quer que eu já comite? (sim/não)"
                self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao documentar: {e}\n\n")
            self._atualizar_status("Erro ao documentar.")
        finally:
            self._habilitar_botoes()

    def _comitar_pendente(self):
        caminho_relativo = self._commit_pendente
        self._commit_pendente = None
        self._atualizar_status("Comitando...")
        self._desabilitar_botoes()
        try:
            resultado = comitar_aprendizado(caminho_relativo)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao comitar: {e}\n\n")
            self._atualizar_status("Erro ao comitar.")
        finally:
            self._habilitar_botoes()

    def _executar_tarefa(self, texto: str):
        """Resolve um pedido de arquivo/script/site com o modelo rápido e
        mostra o resultado direto — sem passar pelo modelo grande de novo,
        pra manter a resposta rápida (o resultado da ferramenta já é a
        resposta, não precisa de narração extra)."""
        self._atualizar_status("Executando tarefa...")
        self._desabilitar_botoes()

        def status_e_conversa(msg: str):
            self._atualizar_status(msg)
            self._mostrar("sistema", f"  → {msg}\n")

        try:
            cliente = ollama.Client(host=OLLAMA_HOST)
            resultados = _resolver_tarefa(texto, cliente, status_e_conversa)

            if resultados:
                partes = [r.split(":\n", 1)[1] if ":\n" in r else r for r in resultados]
                texto_final = "\n\n".join(partes)
                self._mostrar("sucesso", f"Sofos: {texto_final}\n\n")
                self._atualizar_status("Pronto.")
                if VOZ_ATIVADA:
                    import voz
                    voz.falar(texto_final)
            else:
                aviso = "Não consegui identificar o que fazer — pode ser mais específico?"
                self._mostrar("aviso", f"Sofos: {aviso}\n\n")
                self._atualizar_status("Pronto.")

        except Exception as e:
            self._mostrar("erro", f"Erro na tarefa: {e}\n\n")
            self._atualizar_status("Erro ao executar tarefa.")
        finally:
            self._habilitar_botoes()

    def _gerar_modificacao(self, instrucao: str, arquivo: str):
        """
        Gera uma modificação de código e pede confirmação antes de aplicar.
        O código fica em self._codigo_pendente até o usuário confirmar.
        """
        self._atualizar_status("Gerando modificação de código...")
        self._desabilitar_botoes()

        try:
            codigo_novo = agente.gerar_modificacao(instrucao, arquivo)

            # Guarda o código gerado aguardando confirmação
            self._codigo_pendente = codigo_novo
            self._arquivo_pendente = arquivo

            # Mostra preview (primeiras 30 linhas)
            preview = "\n".join(codigo_novo.split("\n")[:30])
            self._mostrar("aviso", f"\n⚠️ Sofos quer modificar '{arquivo}'.\n")
            self._mostrar("aviso", "Preview (primeiras 30 linhas):\n")
            self._mostrar("codigo", preview + "\n...\n\n")
            self._mostrar("aviso", "Digite 'sim' para aplicar ou 'não' para cancelar.\n\n")
            self._atualizar_status("Aguardando confirmação...")

        except Exception as e:
            self._mostrar("erro", f"Erro ao gerar modificação: {e}\n\n")
            self._atualizar_status("Erro.")
        finally:
            self._habilitar_botoes()

    def _aplicar_codigo_pendente(self):
        """Aplica o código que está aguardando confirmação."""
        self._atualizar_status("Aplicando modificação...")
        self._desabilitar_botoes()

        try:
            backup = agente.aplicar_modificacao(self._arquivo_pendente, self._codigo_pendente)
            self._mostrar("sucesso", f"✓ '{self._arquivo_pendente}' atualizado!\n")
            self._mostrar("sistema", f"Backup salvo em: {os.path.basename(backup)}\n")
            self._mostrar("sistema", "Reinicie o widget para ver as mudanças: python widget.py\n\n")
            self._atualizar_status("Modificação aplicada!")

            if VOZ_ATIVADA:
                import voz
                voz.falar("Código atualizado com sucesso! Reinicie o widget para ver as mudanças.")

        except Exception as e:
            self._mostrar("erro", f"Erro ao aplicar: {e}\n\n")
        finally:
            self._codigo_pendente = None
            self._arquivo_pendente = None
            self._habilitar_botoes()

    # ── Utilitários ────────────────────────────────────────

    def _mostrar(self, estilo: str, texto: str):
        """Adiciona texto na área de saída com estilo de cor."""
        self.raiz.after(0, self._mostrar_ts, estilo, texto)

    def _mostrar_ts(self, estilo: str, texto: str):
        """Thread-safe: roda na thread principal do tkinter."""
        self.saida.configure(state="normal")
        self.saida.insert("end", texto, estilo)
        self.saida.see("end")
        self.saida.configure(state="disabled")

    def _atualizar_status(self, texto: str):
        self.raiz.after(0, self.status.configure, {"text": texto})

    def _desabilitar_botoes(self):
        self.raiz.after(0, self._toggle_botoes, False)

    def _habilitar_botoes(self):
        self.raiz.after(0, self._toggle_botoes, True)

    def _toggle_botoes(self, habilitado: bool):
        estado = "normal" if habilitado else "disabled"
        for btn in self._todos_botoes:
            btn.configure(state=estado)


# ── Ponto de entrada ──────────────────────────────────────
# Mutex do Windows pra impedir duas janelas do widget ao mesmo tempo — foi
# exatamente isso que causou o "abriu duas vezes" (duas instâncias
# reagindo ao mesmo comando, cada uma abrindo o navegador). O handle
# precisa ficar vivo até o processo terminar, então fica como variável de
# módulo em vez de local — se sair de escopo, o Python libera o mutex.
_MUTEX_NAME = "SofosWidgetSingleInstance"
_mutex_handle = None


def _ja_tem_instancia_rodando() -> bool:
    global _mutex_handle
    _mutex_handle = win32event.CreateMutex(None, False, _MUTEX_NAME)
    return win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS


def iniciar():
    if _ja_tem_instancia_rodando():
        messagebox.showwarning(
            "Sofos", "O widget do Sofos já está aberto — não vou abrir uma segunda janela."
        )
        return
    raiz = tk.Tk()
    JanelaFlutuante(raiz)
    raiz.mainloop()


if __name__ == "__main__":
    iniciar()
