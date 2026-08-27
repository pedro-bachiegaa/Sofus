"""Ferramentas de tarefa compartilhadas entre o widget (desktop) e o
llm_client.py (navegador/celular) — Sala do Futuro e aprendizados sobre o
Pedro. Extraído do widget.py pra não duplicar lógica (e os bugs junto) nas
duas interfaces."""

import json
import os
import random
import re
import subprocess
import time
import webbrowser
from datetime import datetime
from pathlib import Path

import ollama

from config import OLLAMA_FILE_PLANNING_MODEL, OLLAMA_HOST, SOFOS_FILES_ROOT

BASE_DIR = Path(__file__).resolve().parent


def variar(*opcoes: str) -> str:
    """Escolhe aleatoriamente entre frases equivalentes pra confirmar uma
    ação — sem isso, toda vez que o Sofos termina a mesma coisa (abrir
    servidor, baixar vídeo, etc.) ele fala/mostra exatamente as mesmas
    palavras, o que fica repetitivo rápido numa conversa por voz. Usado só
    em confirmações de sucesso — mensagens de erro continuam fixas, de
    propósito, pra manter clareza na hora de depurar um problema real."""
    return random.choice(opcoes)


def _porta_aberta(host: str, porta: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, porta)) == 0


_DIAS_SEMANA = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]


def bloco_data_hora() -> str:
    """O modelo não tem relógio nenhum — sem isso ele confunde "hoje" com
    qualquer data que apareça nos aprendizados (ex: achava que hoje era
    aniversário do Pedro porque só via a data de nascimento no contexto)."""
    agora = datetime.now()
    dia_semana = _DIAS_SEMANA[agora.weekday()]
    return f"Hoje é {agora.strftime('%d/%m/%Y')} ({dia_semana}), agora são {agora.strftime('%H:%M')}."


# ── Aprendizado (documenta fatos como .md no repo do Sofos) ─
# "aprende que X" escreve/acrescenta em aprendizados/pedro.md — nunca dá git
# add/commit sozinho (regra de segurança), fica pro Pedro revisar e confirmar
# o commit. Bypassa o modelo grande por completo pra decidir SE deve
# documentar: é regex determinística, sem chance do modelo inventar o fato.
APRENDIZADOS_DIR = BASE_DIR / "aprendizados"
PEDRO_APRENDIZADOS_PATH = APRENDIZADOS_DIR / "pedro.md"
_APRENDER_PATTERN = re.compile(r"\b(?:aprend\w*|document\w*|anot\w*)\s+que\s+(.+)", re.IGNORECASE)


def extrair_aprendizado(texto: str) -> str:
    m = _APRENDER_PATTERN.search(texto)
    return m.group(1).strip().rstrip(".") if m else ""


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
            model=OLLAMA_FILE_PLANNING_MODEL,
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


def bloco_aprendizados() -> str:
    """Lê tudo que já foi documentado em aprendizados/*.md — cada bloco vem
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
    try:
        subprocess.run(["git", "add", caminho_relativo], cwd=BASE_DIR, check=True, capture_output=True, text=True)
        subprocess.run(
            ["git", "commit", "-m", f"Documenta aprendizado: {caminho_relativo}"],
            cwd=BASE_DIR, check=True, capture_output=True, text=True,
        )
    except subprocess.CalledProcessError as exc:
        saida = ((exc.stdout or "") + (exc.stderr or "")).strip()
        return f"Não consegui comitar: {saida[:300]}"
    return variar(
        f"Comitei {caminho_relativo}. Ainda não dei push — isso só faço se você pedir separado.",
        f"Pronto, {caminho_relativo} comitado. Push continua manual, só se você pedir.",
        f"Commit feito em {caminho_relativo}. Fica faltando só o push, se você quiser.",
    )


# ── Sala do Futuro (projeto separado, servidor Flask local) ─
# "Expansão (Noturno)" não é um script isolado — é uma rota dentro do
# app.py desse projeto, acionada por um botão na página web depois que o
# servidor (INICIAR.bat) já está de pé. Por segurança, o Sofos só garante
# que o servidor está rodando e abre a página — quem clica no botão de
# processar é o Pedro, não a automação sozinha (só quando "verificar" pede
# explicitamente, ver open_sala_futuro).
SALA_FUTURO_BAT = SOFOS_FILES_ROOT / "Projetos" / "sala-futuro-alerta" / "INICIAR.bat"
SALA_FUTURO_URL = "http://127.0.0.1:5000"
SALA_FUTURO_PORTA = 5000
# app.py grava aqui o resultado real de cada verificação (quantas
# atividades processou, ou nenhuma pendente) — sem isso o Sofos só sabia
# que tinha clicado no botão, não o que aconteceu depois, dentro do
# navegador.
ULTIMA_VERIFICACAO_PATH = SOFOS_FILES_ROOT / "Projetos" / "sala-futuro-alerta" / "ultima_verificacao.json"
# app.py sobrescreve isso a cada etapa (logou, abriu curso X, respondendo
# item Y...) — é o que dá visibilidade em tempo real de dentro do
# navegador, não só o resultado final depois de tudo pronto.
PROGRESSO_PATH = SOFOS_FILES_ROOT / "Projetos" / "sala-futuro-alerta" / "progresso.json"
# Uma verificação real (com pendência de verdade) pode passar fácil de 5min
# — cada questão leva ~60s só de "tempo de leitura" configurado, fora
# carregamento de página e a IA pensando. 5min só dava pra runs vazias
# ("nenhuma pendência"). Com o progresso em tempo real já mostrando o que
# está acontecendo, esperar mais tempo deixou de ser um problema de UX.
TIMEOUT_VERIFICACAO_SEGUNDOS = 1800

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


def _esperar_resultado_verificacao(desde: float, status_cb=lambda msg: None) -> str:
    """Espera app.py terminar de processar e gravar o resultado real — o
    processamento (login + Playwright) pode levar minutos, então isso
    bloqueia a thread de fundo até um resultado novo aparecer ou estourar
    o timeout. Enquanto espera, também repassa pro status_cb cada nova
    etapa que app.py for gravando em progresso.json (logou, abriu curso X,
    respondendo item Y...) — sem isso, quem está esperando (widget ou
    celular) fica sem nenhum sinal de vida durante os minutos do
    processamento.

    progresso.json é uma LISTA que só cresce (app.py acrescenta, nunca
    sobrescreve) — precisa ser lida assim: senão, quando duas etapas
    acontecem entre um poll e outro (comum em curso sem pendência, que
    processa rápido), a mais antiga das duas some sem nunca ser vista."""
    limite = time.time() + TIMEOUT_VERIFICACAO_SEGUNDOS
    ultimo_progresso_visto = desde
    while time.time() < limite:
        if PROGRESSO_PATH.exists():
            try:
                historico = json.loads(PROGRESSO_PATH.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                historico = []
            if isinstance(historico, dict):
                historico = [historico]  # compatibilidade com formato antigo
            if isinstance(historico, list):
                novos = sorted(
                    (h for h in historico if h.get("quando", 0) > ultimo_progresso_visto),
                    key=lambda h: h.get("quando", 0),
                )
                for entrada in novos:
                    ultimo_progresso_visto = entrada["quando"]
                    status_cb(entrada.get("mensagem", ""))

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
                    return variar(
                        "Verifiquei — não tinha nenhuma atividade pendente.",
                        "Já conferi — nada pendente por lá.",
                        "Deu uma olhada certinho, sem atividade pendente nenhuma.",
                    )
                lista = ", ".join(atividades)
                return variar(
                    f"Verifiquei e processei {len(atividades)} atividade(s): {lista}.",
                    f"Encontrei e resolvi {len(atividades)} atividade(s): {lista}.",
                    f"Prontinho — {len(atividades)} atividade(s) processada(s): {lista}.",
                )
        # 0.5s (não 2s): cursos sem pendência processam rápido — com 2s de
        # intervalo, a mensagem "X: nenhuma pendência encontrada" às vezes
        # já tinha sido sobrescrita pela do próximo curso antes de sermos
        # checados de novo, e o Sofos nunca chegava a ver/falar ela.
        time.sleep(0.5)
    return "Cliquei em Verificar Expansão, mas não vi o resultado terminar a tempo — confere direto na página."


def open_sala_futuro(nome: str = "", verificar: bool = False, status_cb=lambda msg: None) -> str:
    desde = time.time()
    ja_estava_rodando = _porta_aberta("127.0.0.1", SALA_FUTURO_PORTA)
    url = _montar_url_sala_futuro(nome, verificar)

    if verificar and nome:
        mensagem_ok = variar(
            f"Abri o Sala do Futuro com o login de {nome} e cliquei em Verificar Expansão.",
            f"Entrei com o login de {nome} e já mandei verificar a Expansão.",
            f"Login de {nome} feito, Verificar Expansão acionado.",
        )
    elif nome:
        mensagem_ok = variar(
            f"Abri o Sala do Futuro com o login de {nome} — confere os campos.",
            f"Sala do Futuro aberta com o login de {nome} — dá uma conferida nos campos.",
            f"Abri e preenchi com o login de {nome}, só falta você conferir.",
        )
    else:
        mensagem_ok = variar(
            "Abri o Sala do Futuro — clica no botão de Expansão Noturno pra processar.",
            "Sala do Futuro aberta — é só clicar em Expansão Noturno.",
        )

    if not ja_estava_rodando:
        if not SALA_FUTURO_BAT.exists():
            return f"Não encontrei o INICIAR.bat em {SALA_FUTURO_BAT}."
        if nome or verificar:
            # app.py abre o navegador sozinho ~1s depois de subir — passamos
            # login/auto por variável de ambiente pra ele já abrir com a URL
            # certa, em vez de abrirmos de novo aqui (duplicaria a aba).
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
            return f"{mensagem_ok} {_esperar_resultado_verificacao(desde, status_cb)}"
        return mensagem_ok

    try:
        webbrowser.open(url)
    except Exception as exc:
        return f"Servidor já estava rodando, mas não consegui abrir o navegador: {exc}"
    if verificar:
        return f"{mensagem_ok} {_esperar_resultado_verificacao(desde, status_cb)}"
    return mensagem_ok


# Login de cada pessoa pro Sala do Futuro (RA/Dígito/Senha), um .txt por
# pessoa dentro de logins/ — ex: logins/Pedro.txt, logins/Bia.txt. O Sofos
# só LÊ e MOSTRA (além de pré-preencher a página, ver app.py desse projeto)
# — não digita nada sozinho via clique na tela (mais confiável, sem risco
# de digitar na janela errada se o foco não estiver no navegador).
# ATENÇÃO: fica em texto puro, sem criptografia — troca que o Pedro
# escolheu (simplicidade em vez de segurança extra), registrado aqui pra
# não ser um detalhe escondido.
LOGINS_DIR = SOFOS_FILES_ROOT / "Projetos" / "sala-futuro-alerta" / "Logins"
# "login" sozinho (sem nome) é um atalho genérico pro dono do PC — os nomes
# de verdade vêm dinamicamente dos arquivos em logins/, então adicionar
# gente nova não pede mexer em código, só criar o .txt.
_LOGIN_GENERICO_PATTERN = re.compile(r"\blogin\b", re.IGNORECASE)

# Apelidos/variações que o Whisper já confundiu na prática pra cada nome —
# nome próprio é sempre frágil no reconhecimento de voz. Cada entrada aqui é
# uma transcrição errada real observada, apontando pro arquivo certo. Pra
# adicionar mais uma variação, só incluir uma linha nova.
APELIDOS_PESSOA = {
    "tiago": "Thiago",   # "Thiago" costuma sair sem H (H é mudo em português)
    "kaue": "Caue",
    "kawe": "Caue",
    "kawai": "Caue",
    "cauê": "Caue",
    "preto": "Pedro",    # confundido com "Pedro" nos testes anteriores
    "sofia": "Sophia",   # grafia em português, sem H e com F em vez de PH
}


def pessoas_disponiveis() -> list[str]:
    if not LOGINS_DIR.is_dir():
        return []
    return [p.stem for p in LOGINS_DIR.glob("*.txt")]


def extrair_pessoa(texto: str) -> str:
    """Acha, no texto, o nome de alguém que tem um .txt em logins/ — testa o
    nome real primeiro, depois os apelidos/variações conhecidas do Whisper
    (APELIDOS_PESSOA), e por fim o atalho genérico "login" pro Pedro."""
    texto_lower = texto.lower()
    pessoas = pessoas_disponiveis()
    for pessoa in pessoas:
        if re.search(rf"\b{re.escape(pessoa.lower())}\b", texto_lower):
            return pessoa
    for apelido, pessoa in APELIDOS_PESSOA.items():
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


# "cria o login de <nome>: <conteúdo>" — pelo /mobile, cadastrar gente nova
# sem precisar mexer em arquivo na mão. "de/do/da/para/pra" é opcional
# ("cria login <nome>: ..." também funciona) — testado na prática que o
# Pedro tentou sem a preposição e não bateu.
_CRIAR_LOGIN_INICIO = re.compile(
    r"\bcria(?:r)?\s+(?:o\s+)?login\s+(?:(?:de|do|da|para|pra)\s+)?", re.IGNORECASE
)
# Onde o nome termina e o conteúdo começa: o que vier PRIMEIRO entre um
# ":" ou uma palavra-chave de campo (RA/Dígito/Senha) — precisa ser o
# mínimo dos dois porque "teste RA: 00000 Digito:7 Senha: 1234" (sem
# dois-pontos logo após o nome, testado na prática) tem o primeiro ":"
# depois de "RA", não depois do nome; usar só o primeiro ":" pegava
# "teste RA" inteiro como nome.
_CAMPO_LOGIN_PATTERN = re.compile(r"\b(?:r\.?a\.?|d[ií]gito|senha)\b", re.IGNORECASE)
_NOME_INVALIDO_PATTERN = re.compile(r"[\\/:*?\"<>|]|\.\.")

# O autofill do Sala do Futuro (outro projeto) espera 3 linhas exatas:
# "RA: valor", "Digito: valor", "Senha: valor", cada campo na sua linha,
# com espaço depois dos dois-pontos (confirmado lendo um login real que já
# funciona). Colado do celular geralmente vem tudo grudado, sem quebra de
# linha e às vezes sem espaço ("Digito: 7Senha: xyz") — por isso extrai os
# 3 valores de qualquer jeito que vierem e remonta no formato certo, em
# vez de gravar o texto cru.
_LOGIN_RA_LABEL = re.compile(r"^(?:r\.?a\.?\s*:?\s*)", re.IGNORECASE)
_LOGIN_DIGITO_LABEL = re.compile(r"d[ií]gito\s*:?\s*", re.IGNORECASE)
_LOGIN_SENHA_LABEL = re.compile(r"senha\s*:?\s*", re.IGNORECASE)


def _normalizar_login(bruto: str) -> str | None:
    """Extrai RA/Dígito/Senha do texto colado (com ou sem quebra de linha,
    com ou sem espaço, com ou sem o rótulo "RA:") e devolve já no formato
    de 3 linhas que o autofill espera. None se não achar Dígito e Senha —
    sem os dois marcadores não dá pra separar os campos com confiança."""
    texto = bruto.strip()
    m_digito = _LOGIN_DIGITO_LABEL.search(texto)
    m_senha = _LOGIN_SENHA_LABEL.search(texto)
    if not m_digito or not m_senha or m_senha.start() < m_digito.end():
        return None

    ra = _LOGIN_RA_LABEL.sub("", texto[: m_digito.start()].strip()).strip()
    digito = texto[m_digito.end() : m_senha.start()].strip()
    senha = texto[m_senha.end() :].strip()
    if not ra or not digito or not senha:
        return None
    return f"RA: {ra}\nDigito: {digito}\nSenha: {senha}"


def extrair_criacao_login(texto: str) -> tuple[str, str] | None:
    """'cria o login de <nome>: <conteúdo>' -> (nome, conteúdo), ou None
    se o texto não é esse tipo de pedido."""
    m_inicio = _CRIAR_LOGIN_INICIO.search(texto)
    if not m_inicio:
        return None
    resto = texto[m_inicio.end():]

    m_campo = _CAMPO_LOGIN_PATTERN.search(resto)
    pos_campo = m_campo.start() if m_campo else None
    pos_dois_pontos = resto.find(":")
    pos_dois_pontos = pos_dois_pontos if pos_dois_pontos != -1 else None

    candidatos = [p for p in (pos_campo, pos_dois_pontos) if p is not None]
    if not candidatos:
        return None
    corte = min(candidatos)

    nome = resto[:corte].strip().rstrip(":").strip()
    conteudo = resto[corte:].lstrip(":").strip()
    if not nome or not conteudo:
        return None
    return nome, conteudo


def criar_login(nome: str, conteudo: str) -> str:
    if _NOME_INVALIDO_PATTERN.search(nome):
        return f"Nome inválido: '{nome}' — não pode ter barra, dois-pontos nem '..'."

    caminho = LOGINS_DIR / f"{nome}.txt"
    if caminho.exists():
        return (
            f"Já existe um login pra {nome} em {caminho.name} — não sobrescrevi "
            "pra não perder o que já tinha. Apaga o arquivo na mão primeiro se "
            "quiser substituir."
        )

    normalizado = _normalizar_login(conteudo)
    if normalizado is None:
        return (
            "Não consegui separar RA/Dígito/Senha nesse texto — manda com "
            "'Digito:' e 'Senha:' identificados (ex: '000123 Digito: 5 "
            "Senha: abc123'), mesmo sem quebra de linha que eu remonto certo."
        )
    conteudo = normalizado

    LOGINS_DIR.mkdir(parents=True, exist_ok=True)
    caminho.write_text(conteudo + "\n", encoding="utf-8")
    return variar(
        f"Criei o login de {nome} em {caminho}.",
        f"Pronto, login de {nome} salvo em {caminho}.",
        f"Guardei o login de {nome} em {caminho}.",
    )


# ── Detecção determinística de pedido de tarefa/Sala do Futuro ─
# Mesmo padrão em widget.py e llm_client.py: nunca confiar no modelo pra
# decidir sozinho se deve chamar uma ferramenta — só oferece as ferramentas
# quando um pré-filtro (verbo + alvo) já indica que é esse tipo de pedido.
# E "expansão"/"sala do futuro"/"atividades" nunca passa pela escolha do
# modelo: vira open_sala_futuro direto (testado: o modelo pequeno inventa
# uma URL tipo "expansao.org" em vez de chamar a ferramenta certa quando
# tem escolha). "atividades" é o apelido que o Pedro usa no dia a dia
# ("verificar Atividades <nome>") em vez de "verificar sala".
SALA_FUTURO_PATTERN = re.compile(r"\b(expans[aã]o|sala([ -]do[ -]futuro)?|atividades?)\b", re.IGNORECASE)

# "rodar script" genérico (sem nome de arquivo) também aponta pro Sala do
# Futuro enquanto for o único script real do Pedro — quando ele tiver mais
# de um, isso deixa de ser seguro e precisa virar uma pergunta (qual
# script?) em vez de um atalho fixo.
_SCRIPT_GENERICO_PATTERN = re.compile(
    r"\b(rod\w+|execut\w+|inici\w+)\s+(o\s+|meu\s+)?scripts?\b", re.IGNORECASE
)
_TEM_NOME_DE_ARQUIVO = re.compile(r"\.\w{2,4}\b")


def eh_script_generico(texto: str) -> bool:
    return bool(_SCRIPT_GENERICO_PATTERN.search(texto) and not _TEM_NOME_DE_ARQUIVO.search(texto))


VERBO_TAREFA = re.compile(
    r"\b(abr[ae]|abrir|list\w+|mostr\w+|leia|ler|conte[uú]do|rod[ae]|rodar|"
    r"execut\w+|inici\w+|acess\w+|pesquis\w+|bus[cq]\w+|procur\w+|verif\w+|"
    r"ach\w+|localiz\w+|mand\w+|envi\w+|baix\w+|instal\w+)\b",
    re.IGNORECASE,
)
# "verific" sozinho não cobre "verifique" (verificar -> verific-ar, mas
# verific-AR -> verifiQUE no imperativo/subjuntivo, troca de c por qu antes
# de e — mesmo tipo de bug já visto em "documenta"/"documente" e
# "anota"/"anote"). "verif" é o radical comum a toda conjugação.
VERIFICAR_PATTERN = re.compile(r"\bverif\w+\b", re.IGNORECASE)
ALVO_TAREFA = re.compile(
    r"\b(arquivos?|pastas?|scripts?|document\w+|desktop|[aá]rea de trabalho|"
    r"onedrive|computador|diret[oó]rio|site|navegador|internet|p[aá]gina|"
    r"google|youtube|gmail|github|link|expans[aã]o|sala|"
    r"atividades?|e-?mails?|steam|epic|jogos?|games?)\b"
    # OU um nome de arquivo direto, tipo "Insano.replay" — sem isso, "busca
    # Insano.replay" não batia (tinha o verbo "busca", mas nenhuma das
    # palavras-categoria acima), caía no chat normal e o modelo inventava
    # uma resposta em vez de procurar de verdade.
    r"|\.\w{2,6}\b",
    re.IGNORECASE,
)


def eh_pedido_de_tarefa(texto: str) -> bool:
    """Pré-filtro barato: só considera 'tarefa' se tiver um verbo de ação E
    um alvo (arquivo/pasta/script/site) — evita disparar em conversa normal."""
    return bool(VERBO_TAREFA.search(texto) and ALVO_TAREFA.search(texto))


def resolver_sala_futuro(texto: str, status_cb) -> str | None:
    """Se o texto é sobre Sala do Futuro/Expansão/script genérico, resolve
    determinísticamente (sem passar pelo modelo) e retorna o resultado
    formatado. Retorna None se o texto não é sobre isso."""
    if not (SALA_FUTURO_PATTERN.search(texto) or eh_script_generico(texto)):
        return None
    pessoa = extrair_pessoa(texto)
    verificar = bool(VERIFICAR_PATTERN.search(texto))
    status_cb("Executando open_sala_futuro...")
    resultado = open_sala_futuro(pessoa, verificar, status_cb)
    # RA/Dígito/Senha sempre voltam no texto (útil pra conferir depois,
    # verificação ou não) — mas nunca são falados por padrão, dado
    # sensível (ver voz._remover_login_sala_futuro). Se quiser ouvir, é só
    # pedir "fala pra mim"/"diga pra mim" logo em seguida.
    if pessoa:
        status_cb("Lendo login...")
        resultado += "\n\n" + ler_login(pessoa)
    return resultado
