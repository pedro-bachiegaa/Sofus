# ============================================================
#  WIDGET.PY — Janela Flutuante do Sofos (versão completa)
#
#  Funcionalidades:
#  - Enviar (texto) → manda texto para o Sofos responder
#  - Ver Tela → captura a tela e descreve em português
#  - Voz      → você fala, o Sofos ouve e responde em voz
#  - Clicar   → você diz o que clicar, ele clica
#  - Código   → Sofos modifica o próprio código
#  - Limpar   → apaga o histórico
#
#  O orquestrador analisa o que você escreveu/falou e decide
#  automaticamente qual módulo usar.
#
#  INTERFACE: renderizada em static/widget/ (HTML/CSS/canvas — núcleo
#  holográfico) dentro de uma janela pywebview (WebView2 nativo do
#  Windows), não mais Tkinter. Python continua dono de toda a lógica —
#  a página só desenha e manda/recebe eventos pela ponte js_api (ver
#  classe JanelaFlutuante: métodos sem "_" na frente são o que o
#  JavaScript chama via pywebview.api.<nome>; _js()/_js_call() são o
#  caminho contrário, Python -> página).
# ============================================================

import time as _time_boot
_INICIO_BOOT = _time_boot.perf_counter()  # medir quanto o widget leva pra abrir (ver _marcar_boot)


def _marcar_boot(etapa: str) -> None:
    """Marca no console quanto tempo a abertura levou até cada etapa."""
    print(f"[boot] {_time_boot.perf_counter() - _INICIO_BOOT:5.1f}s  {etapa}", flush=True)

import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import ollama
import webview
import win32api
import win32event
import winerror
from dotenv import load_dotenv

import vision
import clique
import agente
import context_manager
import groq_client
import mascote
import palavra_ativacao
import permissions
import personality
import preferencias_interface
import reference_resolver
import rotina
import tools_registry
from estado_sofos import Estado, GerenciadorEstado
from consciencia import bloco_arquitetura, eh_pergunta_sobre_si
from banco import eh_pergunta_sobre_dados, resolver_pergunta_dados
from db import get_all_messages, init_db
from downloads import eh_pedido_de_download, resolver_download
from galeria import eh_pedido_de_galeria, resolver_galeria
from historico import eh_pergunta_sobre_downloads, resolver_pergunta_downloads
from arduino import eh_pergunta_sobre_movimento, iniciar as iniciar_arduino, resolver_pergunta_sensor
from alarme import (
    desarmar as desarmar_alarme_saida,
    eh_pedido_de_armar_alarme,
    eh_pedido_de_desarmar_alarme,
    eh_pergunta_sobre_historico_alarme,
    resolver_armar_alarme,
    resolver_desarmar_alarme,
    resolver_historico_alarme,
)
from matematica import eh_pedido_de_resolver_matematica, resolver_pedido_matematica
from spotify import eh_pedido_spotify, resolver_pedido_spotify
from financas import (
    eh_pedido_de_registrar_gasto,
    eh_pedido_de_resumo_financeiro,
    resolver_registrar_gasto,
    resolver_resumo_financeiro,
)
from agenda import (
    eh_pedido_de_agenda_hoje,
    eh_pedido_de_compromisso_em_dia,
    eh_pedido_de_proximo_compromisso,
    resolver_agenda_hoje,
    resolver_compromisso_em_dia,
    resolver_proximo_compromisso,
)
from knowledge import buscar_conhecimento_relevante, ensinar_conhecimento, extrair_ensinamento, init_knowledge_db
from resumo import deve_dar_resumo_hoje, marcar_resumo_dado_hoje, montar_resumo_do_dia
from vingadores import (
    eh_pedido_de_marcar_assistido,
    eh_pedido_de_proximo_assistir,
    eh_pedido_de_quantos_faltam,
    eh_pedido_de_ultimo_assistido,
    extrair_numero_episodio,
    extrair_titulo_para_marcar,
    marcar_assistido,
    marcar_episodio_assistido,
    proximo_a_assistir,
    quantos_faltam,
    ultimo_assistido,
)
from clima import eh_pedido_de_previsao_tempo, resolver_previsao_tempo
import onibus
import onibus_aviso
import lugares
import presenca
from tasks import (
    eh_pedido_de_cancelar_task,
    eh_pedido_de_criar_task,
    eh_pedido_de_criar_task_evento,
    eh_pedido_de_evento_usuario,
    eh_pedido_de_lembrete_diario,
    eh_pedido_de_listar_tasks,
    interpretar_evento_usuario,
    resolver_cancelar_task,
    resolver_criar_task,
    resolver_criar_task_evento,
    resolver_evento_usuario,
    resolver_lembrete_diario,
    resolver_listar_tasks,
)
import tarefas_chat
from tarefas_pessoais import (
    eh_pedido_de_adicionar_tarefa,
    eh_pedido_de_concluir_tarefa,
    eh_pedido_de_listar_tarefas,
    resolver_adicionar_tarefa,
    resolver_concluir_tarefa,
    resolver_listar_tarefas,
)
from lembretes import (
    eh_pedido_de_lembrete,
    eh_pedido_de_listar_lembretes,
    lembretes_checar_e_notificar,
    resolver_lembrete,
    resolver_listar_lembretes,
)
from tarefas import (
    SALA_FUTURO_PATTERN,
    bloco_aprendizados,
    bloco_data_hora,
    comitar_aprendizado,
    criar_login,
    documentar_aprendizado,
    eh_pedido_de_sala_futuro,
    eh_pedido_de_tarefa,
    extrair_aprendizado,
    extrair_criacao_login,
    ler_login,
    resolver_sala_futuro,
    variar,
)
from transporte import (
    eh_pedido_de_estacao_casa,
    eh_pedido_de_rota,
    resolver_pedido_de_estacao_casa,
    resolver_pedido_de_rota,
)

load_dotenv()

# ── Configurações ─────────────────────────────────────────

OLLAMA_HOST  = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")
MODELO_TEXTO = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
# Ver groq_client.py — sem essa chave, tudo continua 100% Ollama local.
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
# Modelo pequeno/rápido usado só para decidir qual ferramenta de tarefa
# chamar (arquivo/script/site) — não precisa do peso do modelo de conversa.
MODELO_TAREFAS = os.getenv("OLLAMA_FILE_PLANNING_MODEL", "llama3.2:3b")

# Voz ativada por padrão? Pode desligar pra resposta só em texto
VOZ_ATIVADA = os.getenv("SOFOS_VOZ", "true").lower() == "true"

# Escuta contínua (ver JanelaFlutuante._loop_escuta_continua e
# escuta_continua.py): o mic fica sempre ligado e só age quando reconhece
# a palavra de ativação — sem isso, "Sofos" nunca dispara nada e o botão
# do mic vira só mudo/desmudo.
ESCUTA_CONTINUA_ATIVADA = os.getenv("SOFOS_ESCUTA_CONTINUA", "true").lower() == "true"
# Trecho de conversa de fundo que esperou mais que isso na fila (Whisper
# ocupado) é descartado: transcrever o passado só atrasaria o que está
# sendo dito agora.
ESCUTA_ATRASO_MAXIMO = float(os.getenv("SOFOS_ESCUTA_ATRASO_MAXIMO", "20"))
# Janela em que a próxima fala vale sem repetir "Sofos" — só em dois casos
# (ver _loop_escuta_continua): depois de "Sofos" dito sozinho (o pedido vem
# a seguir), ou depois de o Sofos fazer uma pergunta (aí só resposta curta,
# até VOZ_GRACE_MAX_PALAVRAS). Pedido com pausa no meio ("cria uma
# tarefa..." — pausa — "pra amanhã") é emendado por _esperar_resto_da_fala.
VOZ_GRACE_SEGUNDOS = float(os.getenv("SOFOS_VOZ_GRACE_SEGUNDOS", "8"))
VOZ_GRACE_MAX_PALAVRAS = 6
# Quanto tempo depois do Sofos parar de falar a escuta contínua fica em
# silêncio antes de voltar a gravar — evita ele se auto-ouvir pelo rabo do
# próprio áudio ainda ecoando pelas caixas de som (mesma ideia do
# POST_SPEECH_MUTE_MS já usado no HUD do navegador, static/main.js).
VOZ_POS_FALA_MUDO_SEGUNDOS = float(os.getenv("SOFOS_VOZ_POS_FALA_MUDO_SEGUNDOS", "0.8"))

# A palavra de ativação ("Sofos") é reconhecida pelo som, não pela grafia
# — "Sophos", "Sofus", "Zofos", "só fos"... ver palavra_ativacao.py.

# ── Servidor remoto (acesso do celular via Tailscale) ───────
# Não é ferramenta do llm_client.py de propósito: se você já está
# conversando por lá, o servidor já está rodando — só faz sentido pedir
# isso pelo widget (rodando local, o servidor pode estar desligado).
#
# Sobe como subprocesso do próprio widget.py (sem CREATE_NEW_CONSOLE) em vez
# de os.startfile no .bat — assim ele herda o console do terminal onde o
# Sofos foi iniciado, e tudo que rolar no /mobile (logs do uvicorn/app.py)
# aparece nesse mesmo terminal, não numa janela nova.
SOFOS_DIR = Path(__file__).resolve().parent
SERVIDOR_REMOTO_PYTHON = SOFOS_DIR / "venv" / "Scripts" / "python.exe"
SERVIDOR_REMOTO_PORTA = 8000
# HTTPS (não HTTP puro) desde que o Web Push entrou (push.py) — a Push API
# do navegador se recusa a registrar subscription fora de um contexto
# seguro. Certificado via `tailscale cert` pro nome MagicDNS da própria
# máquina (ver certs/), renovado a cada ~90 dias com o mesmo comando.
SERVIDOR_REMOTO_DNS = "desktop-skqgraa.tail370c7b.ts.net"
SERVIDOR_REMOTO_CERT = SOFOS_DIR / "certs" / f"{SERVIDOR_REMOTO_DNS}.crt"
SERVIDOR_REMOTO_CHAVE = SOFOS_DIR / "certs" / f"{SERVIDOR_REMOTO_DNS}.key"
# Chave de escape temporária (pedido do Pedro, "por enquanto"): quando
# SOFOS_SERVIDOR_REMOTO_HTTPS=false no .env, abrir/reiniciar sobe HTTP puro
# na rede local em vez de HTTPS+Tailscale — sem depender do certificado/
# Tailscale estarem disponíveis. Web Push não funciona nesse modo (a Push
# API exige contexto seguro), o resto do /mobile funciona normal. Padrão
# continua HTTPS — é o modo "de verdade" (acesso de qualquer lugar, não só
# na mesma rede Wi-Fi).
SERVIDOR_REMOTO_HTTPS = os.getenv("SOFOS_SERVIDOR_REMOTO_HTTPS", "true").lower() == "true"


def _ip_local() -> str:
    """IP da máquina na rede local — fallback de _ip_remoto_http() quando o
    Tailscale não responde. Socket UDP "fake" pra um IP externo (nunca
    manda pacote de verdade — UDP não conecta) só pra o SO escolher qual
    interface local seria usada pra essa rota — mais confiável que
    socket.gethostbyname(gethostname()), que numa máquina com Tailscale/
    VPN instalado às vezes devolve 127.0.0.1 ou o IP errado."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def _ip_remoto_http() -> str:
    """IP usado pra montar a URL http:// quando SERVIDOR_REMOTO_HTTPS é
    False — precisa ser o IP DO TAILSCALE (100.x.x.x), não o da rede
    local, senão a URL só funciona na mesma Wi-Fi (o ponto desse modo é
    acesso de qualquer lugar via VPN do Tailscale sem certificado). Cai
    pro IP da rede local só se o `tailscale` CLI não responder."""
    try:
        resultado = subprocess.run(
            ["tailscale", "ip", "-4"],
            capture_output=True, text=True, timeout=3, check=True,
        )
        ip = resultado.stdout.strip()
        if ip:
            return ip
    except (subprocess.SubprocessError, OSError, FileNotFoundError):
        pass
    return _ip_local()


if SERVIDOR_REMOTO_HTTPS:
    SERVIDOR_REMOTO_URL = f"https://{SERVIDOR_REMOTO_DNS}:{SERVIDOR_REMOTO_PORTA}/mobile"
else:
    SERVIDOR_REMOTO_URL = f"http://{_ip_remoto_http()}:{SERVIDOR_REMOTO_PORTA}/mobile"


def _comando_servidor_remoto() -> list[str]:
    """Monta o comando do uvicorn pro servidor remoto — HTTPS+certificado
    Tailscale por padrão, ou HTTP puro na rede local se
    SERVIDOR_REMOTO_HTTPS for False (ver comentário acima)."""
    base = [
        str(SERVIDOR_REMOTO_PYTHON), "-m", "uvicorn", "app:app",
        "--host", "0.0.0.0", "--port", str(SERVIDOR_REMOTO_PORTA),
    ]
    if SERVIDOR_REMOTO_HTTPS:
        return base + ["--ssl-certfile", str(SERVIDOR_REMOTO_CERT), "--ssl-keyfile", str(SERVIDOR_REMOTO_CHAVE)]
    return base

# Intervalo (segundos) em que o widget confere se chegou conversa nova pelo
# /mobile — widget.py e o servidor remoto (app.py) são processos separados,
# sem estado em comum, então isso é a ponte pra uma conversa do celular
# aparecer aqui também (e no console, via _mostrar → _print_console).
MOBILE_POLL_INTERVAL = 2

# Intervalo (segundos) em que o widget confere se algum lembrete venceu,
# pra disparar o toast do Windows (ver lembretes.py). Não precisa ser tão
# frequente quanto o poll do mobile — um lembrete atrasar até 1 minuto não
# faz diferença real.
LEMBRETE_POLL_INTERVAL = 60

# Quantas mensagens (pergunta+resposta somadas) da conversa comum mandar de
# volta pro modelo a cada turno — mesmo valor de HISTORY_LIMIT em
# llm_client.py, pra manter o mesmo orçamento de latência.
HISTORICO_CONVERSA_LIMITE = 6

# Só existe uma câmera hoje (Garagem), então "câmera"/"camera" sozinho já
# basta como gatilho — se um dia tiver mais de uma, extrair o nome do
# texto (igual extrair_pessoa em tarefas.py) em vez de fixar "Garagem".
_CAMERA_PATTERN = re.compile(r"\bc[aâ]mera\b", re.IGNORECASE)
# Testado na prática pelo microfone: o Whisper confundiu "câmera" com
# "câmbio" ("abriu o câmbio na garagem"). "câmbio" sozinho é uma palavra
# de verdade (dólar, moeda) — só conta como pedido de câmera se vier
# junto com "garagem", pra não disparar à toa numa pergunta real.
_CAMBIO_HINT = re.compile(r"\bc[aâ]mbio\b", re.IGNORECASE)
_GARAGEM_HINT = re.compile(r"\bgaragem\b", re.IGNORECASE)


def _eh_pedido_de_camera(texto: str) -> bool:
    if _CAMERA_PATTERN.search(texto):
        return True
    return bool(_CAMBIO_HINT.search(texto) and _GARAGEM_HINT.search(texto))

_VERBO_ABRIR_SERVIDOR = re.compile(r"\b(abr\w+|lig\w+|inici\w+|sob\w+|levant\w+)\b", re.IGNORECASE)
_VERBO_FECHAR_SERVIDOR = re.compile(r"\b(deslig\w+|fech\w+|encerr\w+|derrub\w+|par\w+)\b", re.IGNORECASE)
_VERBO_REINICIAR_SERVIDOR = re.compile(r"\b(reinici\w+|resetar?|reset\w+)\b", re.IGNORECASE)
_ALVO_SERVIDOR = re.compile(r"\bservidor\b", re.IGNORECASE)
_REMOTO_HINT = re.compile(r"\b(remot\w+|celular|mobile|tailscale)\b", re.IGNORECASE)
# "ligado" bate em _VERBO_ABRIR_SERVIDOR (lig\w+) também — por isso o status
# precisa ser checado ANTES de abrir/fechar no orquestrador, senão "o
# servidor está ligado?" dispara abrir_servidor_remoto por engano.
_STATUS_HINT = re.compile(r"\b(ligado|desligado|status|rodando|ativo|aberto|no ar)\b", re.IGNORECASE)


def _eh_ambiguo_com_sala_futuro(texto: str) -> bool:
    """O Sala do Futuro também tem seu próprio servidor (Flask local) — só
    exige a pista de 'remoto/celular/mobile/tailscale' quando o texto
    também menciona o Sala do Futuro, pra não abrir o servidor errado num
    "abre o servidor da sala/expansão". Sem essa ambiguidade (ex: só
    "abre o servidor"), a pista deixa de ser necessária — o Pedro quer
    poder pedir "abrir servidor remoto" OU simplesmente "abrir servidor"."""
    return bool(SALA_FUTURO_PATTERN.search(texto))


def _eh_pedido_de_abrir_servidor_remoto(texto: str) -> bool:
    if not (_VERBO_ABRIR_SERVIDOR.search(texto) and _ALVO_SERVIDOR.search(texto)):
        return False
    if _eh_ambiguo_com_sala_futuro(texto):
        return bool(_REMOTO_HINT.search(texto))
    return True


def _eh_pedido_de_fechar_servidor_remoto(texto: str) -> bool:
    if not (_VERBO_FECHAR_SERVIDOR.search(texto) and _ALVO_SERVIDOR.search(texto)):
        return False
    if _eh_ambiguo_com_sala_futuro(texto):
        return bool(_REMOTO_HINT.search(texto))
    return True


def _eh_pedido_de_reiniciar_servidor_remoto(texto: str) -> bool:
    if not (_VERBO_REINICIAR_SERVIDOR.search(texto) and _ALVO_SERVIDOR.search(texto)):
        return False
    if _eh_ambiguo_com_sala_futuro(texto):
        return bool(_REMOTO_HINT.search(texto))
    return True


# Só os marcos "grandes" do Sala do Futuro são falados em voz alta durante
# uma verificação (ver _executar_tarefa): entrar num curso, achar ou não
# achar pendência nele, e o resultado final. Os passos finos de resolver
# uma atividade de verdade (ver core.py do outro projeto: "Respondendo: X",
# "Lendo: X", "X: <descrição>" por item) ficam só em texto — narrar cada um
# deles deixaria a voz correndo atrás da tela por minutos, item por item.
def _eh_marco_falavel_sala_futuro(msg: str) -> bool:
    return bool(
        msg.startswith("Entrando em ")
        or msg.startswith("Logado!")
        or msg.startswith("Finalizado.")
        or msg.startswith("Interrompido")
        or msg.startswith("Erro ao abrir")
        or "pendência encontrada" in msg
        or "pendência(s) encontrada(s)" in msg
    )


# "<curso>: nenhuma pendência encontrada." / "<curso>: N pendência(s)
# encontrada(s)." — o nome do curso já foi dito no "Entrando em <curso>..."
# imediatamente antes, repetir de novo na fala fica redundante. O texto na
# tela continua mostrando a mensagem completa, só a fala é encurtada.
_RESULTADO_CURSO_PATTERN = re.compile(
    r"^.+?: (nenhuma pendência encontrada\.|\d+ pendência\(s\) encontrada\(s\)\.)$"
)


def _texto_falado_sala_futuro(msg: str) -> str:
    m = _RESULTADO_CURSO_PATTERN.match(msg)
    if not m:
        return msg
    resto = m.group(1)
    return resto[0].upper() + resto[1:] if resto[0].isalpha() else resto


# "de novo"/"repete"/"novamente" etc. — reexecuta o último comando (ver
# self._ultimo_comando em _processar_texto). Exige que a mensagem INTEIRA
# seja só isso (gatilho + palavras de enchimento como "por favor"/"faz"/
# "isso"), não só conter essas palavras em algum lugar — senão uma frase de
# verdade tipo "quando eu for de novo pro médico" dispararia por engano.
_PALAVRAS_REPETIR_ENCHIMENTO = {
    "de", "novo", "novamente", "repete", "repita", "repetir", "repetindo",
    "faz", "faça", "roda", "rode", "executa", "execute", "manda", "mande",
    "isso", "essa", "esse", "mesma", "mesmo", "por", "favor", "ai", "aí",
    "de novo",
}
_PALAVRAS_GATILHO_REPETIR = {"novamente", "repete", "repita", "repetir", "repetindo"}


def _eh_assunto_onibus(texto: str) -> bool:
    """Pergunta de ônibus, pedido de aviso ou cancelamento do aviso — tudo
    cai em _executar_onibus."""
    return (
        onibus_aviso.eh_cancelamento(texto)
        or onibus_aviso.pedido_de_aviso(texto) is not None
        or onibus.linha_pedida(texto) is not None
    )


def _eh_pedido_de_repetir(texto: str) -> bool:
    palavras = re.findall(r"[a-zà-ú]+", texto.lower())
    if not palavras:
        return False
    tem_gatilho = (
        any(p in _PALAVRAS_GATILHO_REPETIR for p in palavras)
        or ("de" in palavras and "novo" in palavras)
    )
    return tem_gatilho and all(p in _PALAVRAS_REPETIR_ENCHIMENTO for p in palavras)


# "fala pra mim"/"diga pra mim"/"me fala os dados" — pede em voz alta o
# login do Sala do Futuro que ficou de fora da narração (ver
# voz.falar_login_sala_futuro). De propósito restrito só a isso por
# enquanto (não um "repete qualquer coisa que ficou oculta" genérico).
# Mesmo cuidado do repetir: só dispara se a mensagem INTEIRA for sobre
# isso, não só conter "fala" em algum lugar (senão "fala sobre o Brasil"
# dispararia por engano).
_PALAVRAS_FALAR_LOGIN_ENCHIMENTO = {
    "fala", "diz", "diga", "me", "pra", "para", "mim", "isso", "os",
    "dados", "o", "dado", "esses", "essa", "informação", "informacao",
}
_PALAVRAS_GATILHO_FALAR_LOGIN = {"fala", "diz", "diga"}


def _eh_pedido_de_falar_login_sala_futuro(texto: str) -> bool:
    palavras = re.findall(r"[a-zà-ú]+", texto.lower())
    if not palavras:
        return False
    tem_gatilho = any(p in _PALAVRAS_GATILHO_FALAR_LOGIN for p in palavras)
    tem_alvo = any(p in ("mim", "dados", "dado", "isso", "me") for p in palavras)
    return tem_gatilho and tem_alvo and all(p in _PALAVRAS_FALAR_LOGIN_ENCHIMENTO for p in palavras)


def _eh_pergunta_status_servidor_remoto(texto: str) -> bool:
    if not (_ALVO_SERVIDOR.search(texto) and _STATUS_HINT.search(texto)):
        return False
    if _eh_ambiguo_com_sala_futuro(texto):
        return bool(_REMOTO_HINT.search(texto))
    return True


def _servidor_remoto_no_ar() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", SERVIDOR_REMOTO_PORTA)) == 0


def status_servidor_remoto() -> str:
    if _servidor_remoto_no_ar():
        return variar(
            f"O servidor remoto está ligado — acessível em {SERVIDOR_REMOTO_URL}.",
            f"Servidor no ar, sim — {SERVIDOR_REMOTO_URL}.",
        )
    return variar(
        "O servidor remoto está desligado.",
        "Servidor desligado no momento.",
    )


def abrir_servidor_remoto() -> str:
    if _servidor_remoto_no_ar():
        return variar(
            f"O servidor já estava rodando — acessa em {SERVIDOR_REMOTO_URL}.",
            f"Já tava no ar — {SERVIDOR_REMOTO_URL}.",
        )
    if not SERVIDOR_REMOTO_PYTHON.exists():
        return f"Não encontrei {SERVIDOR_REMOTO_PYTHON} — confere se a venv existe."
    if SERVIDOR_REMOTO_HTTPS and (not SERVIDOR_REMOTO_CERT.exists() or not SERVIDOR_REMOTO_CHAVE.exists()):
        return (
            f"Não encontrei o certificado HTTPS em {SERVIDOR_REMOTO_CERT} — "
            "roda `tailscale cert " + SERVIDOR_REMOTO_DNS + "` na pasta certs/ pra gerar de novo."
        )
    if not _subir_servidor_remoto():
        return "Iniciei o servidor, mas ele não respondeu a tempo — confere o servidor.log."
    return variar(
        f"Abri o servidor remoto — acessa em {SERVIDOR_REMOTO_URL}.",
        f"Servidor aberto — {SERVIDOR_REMOTO_URL}.",
        f"Servidor remoto no ar agora — {SERVIDOR_REMOTO_URL}.",
        f"Pronto, servidor ligado — {SERVIDOR_REMOTO_URL}.",
    )


# O servidor do PC (agente da câmera pro notebook) é da tarefa agendada
# SofosServidor (autostart/servidor_loop.ps1). Abrir/fechar passa por ela:
# um uvicorn solto aberto pelo widget brigava com o loop pela porta, e o
# loop voltava a subir o que o "fecha o servidor" tinha acabado de matar.
TAREFA_SERVIDOR = "SofosServidor"


def _tarefa_servidor(acao: str) -> bool:
    """Start/Stop da tarefa agendada; False se ela não existe nesta máquina."""
    resultado = subprocess.run(
        ["powershell", "-NoProfile", "-Command", f"{acao}-ScheduledTask -TaskName {TAREFA_SERVIDOR}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return resultado.returncode == 0


def _subir_servidor_remoto() -> bool:
    if not _tarefa_servidor("Start"):
        subprocess.Popen(_comando_servidor_remoto(), cwd=str(SOFOS_DIR))
    # O loop espera até 15 s entre tentativas — 40 s cobre com folga.
    for _ in range(40):
        time.sleep(1)
        if _servidor_remoto_no_ar():
            return True
    return False


def _pid_escutando_porta(porta: int) -> str:
    saida = subprocess.run(
        ["netstat", "-ano"], capture_output=True, text=True, encoding="utf-8", errors="replace"
    ).stdout
    for linha in saida.splitlines():
        if f":{porta} " in linha and "LISTENING" in linha:
            partes = linha.split()
            if partes:
                return partes[-1]
    return ""


def fechar_servidor_remoto() -> str:
    if not _servidor_remoto_no_ar():
        return "O servidor remoto já estava desligado."
    _tarefa_servidor("Stop")  # senão o loop sobe o uvicorn de novo em 15 s
    pid = _pid_escutando_porta(SERVIDOR_REMOTO_PORTA)
    if not pid:
        return "O servidor está respondendo, mas não achei o processo pra fechar — fecha a janela dele manualmente."
    try:
        subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True, text=True, check=True)
    except subprocess.CalledProcessError as exc:
        return f"Não consegui fechar o servidor: {exc}"
    return "Servidor remoto desligado."


def reiniciar_servidor_remoto() -> str:
    """Fecha (se estiver no ar) e abre de novo — um comando só em vez de
    precisar pedir "desliga" e depois "liga" separado. Único jeito de
    pegar mudança de código Python (app.py/db.py/etc) sem precisar sair
    fechando/abrindo na mão toda vez que mexo em algo do servidor mobile."""
    estava_no_ar = _servidor_remoto_no_ar()
    if estava_no_ar:
        resultado_fechar = fechar_servidor_remoto()
        if "Não consegui" in resultado_fechar:
            return resultado_fechar  # não adianta tentar abrir de novo se nem fechou
        time.sleep(1)

    if not _servidor_remoto_no_ar():  # abrir_servidor_remoto() já checa isso de novo, sem custo extra
        if not _subir_servidor_remoto():
            return "Fechei o servidor, mas ele não subiu de novo a tempo — confere o servidor.log."

    return variar(
        f"Reiniciei o servidor remoto — acessa em {SERVIDOR_REMOTO_URL}.",
        f"Servidor reiniciado — {SERVIDOR_REMOTO_URL}.",
        f"Pronto, servidor reiniciado — {SERVIDOR_REMOTO_URL}.",
    )


IDENTITY_PROMPT_WIDGET = (
    "Você é Sofos, o agente pessoal do Pedro. Responda sempre em português "
    "do Brasil, de forma direta e natural. Trate os fatos listados em "
    "'Coisas que você aprendeu' como verdadeiros, a menos que o usuário os "
    "corrija. Regra estrita sobre citação de fonte: SÓ escreva "
    "'[Fonte: ...]' quando for copiar EXATAMENTE o texto entre colchetes "
    "que já apareceu no seu contexto — nunca invente um nome de arquivo, "
    "nunca copie esse formato pra um assunto que não veio de um bloco "
    "'[Fonte: ...]' real que você recebeu. Se a pergunta não tem nenhum "
    "fato marcado com '[Fonte: ...]' no seu contexto que responda ela, "
    "NÃO cite fonte nenhuma — e se você não tem certeza absoluta da "
    "resposta, diga que não sabe em vez de inventar algo plausível."
)

MAX_TASK_ITERATIONS = 3

TAREFA_SYSTEM = """Você é Sofos. Pedro pediu algo envolvendo arquivos, pastas,
scripts, um site, e-mail, um jogo (Steam/Epic) ou o Sala do Futuro — você
tem ferramentas REAIS para isso: list_files, read_file, open_path,
run_script, open_url, open_sala_futuro, buscar_arquivo, enviar_arquivo_email,
abrir_jogo_steam, abrir_jogo_epic. Se o usuário pedir pra achar/localizar/
procurar um arquivo sem dizer a pasta exata, use buscar_arquivo (não
list_files — list_files só lista uma pasta específica, não procura em
tudo). Se pedir pra mandar/enviar um arquivo por e-mail, use
enviar_arquivo_email — se não souber o caminho exato, chame buscar_arquivo
primeiro pra achar, e só depois enviar_arquivo_email com o caminho
encontrado. Se pedir pra baixar/instalar/abrir um jogo "na Steam" ou "na
Epic", use abrir_jogo_steam ou abrir_jogo_epic com o nome do jogo — essas
ferramentas só abrem a página certa, nunca compram nada sozinhas. Chame a
ferramenta certa agora, com os argumentos corretos. "Expansão", "Expansão
Noturno" e "Sala do Futuro" sempre significam open_sala_futuro — não existe
um script separado com esse nome, não tente list_files ou run_script para
isso. Nunca invente nomes de arquivo ou conteúdo — se não souber o caminho
exato, use list_files ou buscar_arquivo primeiro para descobrir o que
existe de verdade."""


def _resolver_tarefa(
    texto: str, cliente: "ollama.Client", status_cb, on_concluido_sala_futuro=None
) -> list[str]:
    """Roda o planejamento com o modelo rápido, executa as ferramentas reais
    chamadas e retorna a lista de resultados ('ferramenta(args): resultado').
    Lista vazia se o modelo não chamou nenhuma ferramenta. Sala do
    Futuro/Expansão é resolvida à parte (tarefas.resolver_sala_futuro),
    sem passar pelo modelo — ver o comentário lá do porquê.

    `on_concluido_sala_futuro` repassado direto pra resolver_sala_futuro —
    presente (ver _executar_tarefa), faz um pedido de VERIFICAÇÃO rodar
    numa thread própria em vez de travar essa thread os minutos inteiros
    do Playwright, então o resultado real dessa chamada aqui já é só o
    aviso de "comecei"."""
    resultado_sala_futuro = resolver_sala_futuro(texto, status_cb, on_concluido=on_concluido_sala_futuro)
    if resultado_sala_futuro is not None:
        return [f"open_sala_futuro({{}}):\n{resultado_sala_futuro}"]

    # Referência contextual determinística ("abre ele", "abra isso", "abra
    # o último") — resolvida pelo Context Manager ANTES de deixar o
    # modelo pequeno tentar adivinhar um caminho de arquivo (mesmo motivo
    # do bloco acima: ele inventa em vez de perguntar). "Abra o
    # certificado" (nome explícito) não bate aqui e segue pro fluxo normal
    # do modelo com buscar_arquivo/open_path. Se não houver contexto
    # compatível e válido, cai pro fluxo normal também — nunca executa em
    # cima de um chute (ver reference_resolver.py).
    if reference_resolver.detectar_pedido_abrir_referencia(texto):
        item = reference_resolver.resolver_referencia(["file", "folder"])
        if item is not None:
            caminho = item.data.get("path") or item.resource_id
            status_cb("Executando open_path...")
            resultado = tools_registry.executar_ferramenta("open_path", {"path": caminho})
            return [f"open_path({{'path': '{caminho}'}}):\n{resultado}"]

    mensagens = [
        {"role": "system", "content": TAREFA_SYSTEM},
        {"role": "user", "content": texto},
    ]
    resultados_por_ferramenta: dict[str, str] = {}
    for _ in range(MAX_TASK_ITERATIONS):
        resposta = cliente.chat(
            model=MODELO_TAREFAS,
            messages=mensagens,
            tools=tools_registry.SCHEMAS_PLANEJADOR_LOCAL,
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
        viu_descoberta = False
        for chamada in chamadas:
            nome = chamada.function.name
            args = chamada.function.arguments
            status_cb(f"Executando {nome}...")
            # tools_registry decide sozinho se a ferramenta passa pelo
            # Permission Manager antes de rodar (ver tools_registry.py).
            resultado = tools_registry.executar_ferramenta(nome, args)
            # dict, não lista: se a MESMA ferramenta for chamada de novo
            # (ex: buscar_arquivo com um termo mais específico primeiro,
            # sem achar nada, e um termo mais genérico logo depois,
            # achando) só a última sobrescreve — visto ao vivo mostrando
            # as duas juntas, parecendo uma resposta contraditória ("não
            # encontrei" bem antes de "encontrei 1 arquivo(s)") quando só
            # a mais recente importa pro usuário. dict preserva a posição
            # da primeira aparição, só troca o valor.
            resultados_por_ferramenta[nome] = f"{nome}({args}):\n{resultado}"
            mensagens.append({"role": "tool", "tool_name": nome, "content": resultado})
            # list_files/buscar_arquivo são passos de DESCOBERTA — o
            # resultado deles costuma levar a uma chamada de acompanhamento
            # (ex: achar o arquivo com buscar_arquivo e então mandar ele por
            # e-mail). As demais ferramentas já são a resposta final.
            viu_descoberta = viu_descoberta or nome in ("list_files", "buscar_arquivo")
        if not viu_descoberta:
            break
    return list(resultados_por_ferramenta.values())


# ── Janela ────────────────────────────────────────────────
# Cores/fontes moraram em static/widget/style.css agora — a página é quem
# desenha. Só o tamanho da janela nativa continua aqui (tem que bater com
# o layout calibrado em style.css/main.js, em especial o núcleo de 246px).

HTML_WIDGET = str(SOFOS_DIR / "static" / "widget" / "index.html")
LARGURA_JANELA = 420
ALTURA_JANELA  = 700
MARGEM_TELA    = 30

# O pywebview sobe um servidor HTTP embutido cuja raiz é a PASTA do
# index.html carregado (aqui, static/widget/), e bloqueia qualquer "../"
# pra fora dela (proteção padrão contra directory traversal do bottle) —
# testado na prática: com o motor da esfera só em static/shared/holo-core.js
# (compartilhado com o mobile, que carrega via HTTP normal do FastAPI e não
# tem essa restrição), o widget carregava a página mas o script dava 404 e
# quebrava tudo, sobrando só o brilho estático em CSS por trás do canvas
# vazio. Por isso sincroniza uma cópia local aqui — a fonte de verdade
# continua sendo só o arquivo compartilhado, isso aqui só espelha.
try:
    shutil.copyfile(
        SOFOS_DIR / "static" / "shared" / "holo-core.js",
        SOFOS_DIR / "static" / "widget" / "holo-core.js",
    )
except OSError:
    pass

# "Você: X" / "Você (voz): X" / "Você (mobile): X" / "Sofos: X" / "Sofos
# (mobile): X" -> vira bolha transitória perto do núcleo (ver
# JanelaFlutuante._bolha_de). Linhas sem esse prefixo (sub-status tipo
# "  → Executando list_files...") só vão pro histórico.
_PREFIXO_VOCE = re.compile(r"^Você(?:\s*\([^)]*\))?:\s*", re.IGNORECASE)
_PREFIXO_SOFOS = re.compile(r"^Sofos(?:\s*\([^)]*\))?:\s*", re.IGNORECASE)

# Momentos que só o mascote mostra (ver _ao_mudar_estado e assets/mascot/):
# reações de poucos segundos que ficam na tela mesmo com o Sofos falando.
_REACOES_QUE_GANHAM_DA_FALA = (Estado.ALERT, Estado.MOBILE, Estado.CONFUSED, Estado.BLOCKED, Estado.EXCITED)
_FERRAMENTAS_DE_ESTUDO = {"learn_from_wikipedia", "learn_topic_deeply"}  # capivara do livro
# Qualquer resposta do Sofos dizendo que não entendeu — frase pronta do
# código ou do modelo — vira a capivara da interrogação.
_NAO_ENTENDI = re.compile(r"\bn[ãa]o (?:entendi|compreendi|consegui entender)\b", re.IGNORECASE)
# Resposta do spotify.py quando começa a tocar algo ("Tocando agora:" é a
# pergunta "o que está tocando?", não conta).
_SPOTIFY_COMECOU_A_TOCAR = re.compile(r"^Tocando (?!agora)")


# ── Janela flutuante ──────────────────────────────────────

class _PonteJS:
    """Objeto pequeno passado como js_api pro pywebview — NÃO é a mesma
    instância de JanelaFlutuante (que guarda self.window). O pywebview
    monta a ponte pywebview.api.* andando por reflexão em TODO atributo
    público não-callable do objeto passado (ver webview/util.py
    get_functions); testado na prática que passar a JanelaFlutuante
    direto (com self.window nela) fazia essa reflexão cair dentro de
    window.native (o controle .NET puro) e travar de verdade num loop
    Owner->Controls->Owner->... da AccessibilityObject do WinForms —
    RecursionError real, não só log poluído. Como o único atributo
    daqui é _janela (começa com "_", get_functions pula), a reflexão
    nunca alcança a janela nativa."""

    def __init__(self, janela: "JanelaFlutuante"):
        self._janela = janela

    def pronto(self):
        return self._janela.pronto()

    def enviar_texto(self, texto: str):
        return self._janela.enviar_texto(texto)

    def alternar_mudo(self):
        return self._janela.alternar_mudo()

    def ver_tela(self):
        return self._janela.ver_tela()

    def limpar(self):
        return self._janela.limpar()

    def fechar(self):
        return self._janela.fechar()

    def reiniciar_servidor(self):
        return self._janela.reiniciar_servidor()

    def minimizar(self):
        return self._janela.minimizar()

    def obter_preferencias(self):
        return self._janela.obter_preferencias()

    def definir_widget_sempre_no_topo(self, valor):
        return self._janela.definir_widget_sempre_no_topo(valor)

    def definir_mascote_sempre_no_topo(self, valor):
        return self._janela.definir_mascote_sempre_no_topo(valor)


class JanelaFlutuante:
    """Dona de toda a lógica do Sofos. Ver _PonteJS logo acima — é ela,
    não esta classe, que vira js_api do pywebview. Os métodos SEM "_" na
    frente aqui (enviar_texto, alternar_mudo, ver_tela, limpar, fechar,
    reiniciar_servidor, pronto) são a superfície espelhada pela ponte,
    chamada pelo JavaScript de static/widget/main.js via
    pywebview.api.<nome>; o resto é implementação interna, igual sempre
    foi."""

    def __init__(self):
        self.window = None
        self._pagina_pronta = False
        self._codigo_pendente = None   # código gerado aguardando confirmação
        self._arquivo_pendente = None  # arquivo que será modificado
        self._commit_pendente = None   # caminho relativo (aprendizados/x.md) aguardando confirmação de commit
        self._ultimo_comando = None    # último texto processado — pra "de novo"/"repete" (ver _eh_pedido_de_repetir)
        # Memória da conversa comum (_chamar_ollama_texto) — só em memória,
        # dura a sessão da janela (some ao fechar ou apertar "Limpar"). Sem
        # isso cada pergunta ia pro modelo isolada, sem lembrar da anterior
        # — "por quem foi fundada" depois de "que ano foi fundada" não
        # fazia sentido nenhum pro modelo sem o turno de antes no contexto.
        self._historico_conversa: list[dict] = []
        init_knowledge_db()  # widget.py roda sozinho, sem passar pelo app.py

        # Limpa o Context Manager (context_manager.py) ao abrir o widget —
        # achado em revisão de código: a própria docstring de clear_context
        # já prometia isso ("roda no boot de cada processo"), mas nenhum
        # boot chamava de verdade, então "último arquivo"/"última tarefa"
        # sobrevivia indefinidamente entre execuções (dias depois, "abre
        # ele" podia reabrir algo de uma sessão bem antiga).
        #
        # De propósito só AQUI, não em app.py: o contexto é compartilhado
        # entre widget.py e o servidor mobile pelo mesmo sofos.db (mesmo
        # session_id="default") — limpar também no boot do servidor
        # apagaria o contexto do desktop toda vez que o servidor remoto for
        # reiniciado (o que acontece bem mais vezes por sessão, via "abre o
        # servidor remoto"), sem o widget ter reiniciado nem de longe. O
        # widget é o processo "âncora" (fica aberto a sessão inteira), então
        # é o boot dele que representa "Sofos começando do zero" de verdade.
        context_manager.clear_context()

        # Estado da escuta contínua (ver _loop_escuta_continua) —
        # _voz_muda_ate existe pra ela nunca se auto-ouvir enquanto o
        # Sofos tá com áudio saindo pelas caixas de som (a checagem "tá
        # falando" em si usa voz.esta_falando_ou_pendente(), não um
        # atributo local — ver comentário lá pro motivo).
        self._voz_mutado = False
        self._gravando_pedido = threading.Event()  # push-to-talk em andamento
        self._voz_muda_ate = 0.0
        # Até quando o Sofos está esperando a pessoa falar (janela de graça
        # da escuta contínua) — a capivara fica "ouvindo" até lá, inclusive
        # depois que termina de falar o "Estou ouvindo." ou uma pergunta.
        self._ouvindo_ate = 0.0
        # Setado em _desabilitar_botoes, limpo em _habilitar_botoes.
        self._tarefa_em_andamento = False
        # Sinaliza a _loop_escuta_continua pra parar (checado entre um
        # ciclo e outro) — ver fechar(), que espera a thread notar e sair
        # ANTES de destruir a janela/derrubar o processo. Sem isso, visto
        # ao vivo: fechar o widget com a thread ainda no meio de um
        # stream.read() nativo (PortAudio/sounddevice) corria contra o
        # processo sendo encerrado — Windows Event Viewer confirmou
        # access violation dentro de libportaudio64bit.dll bem nessa
        # janela de corrida (não durante escuta normal, como pareceu à
        # primeira vista).
        self._parar_escuta = threading.Event()
        self._thread_escuta_continua = None

        import voz
        voz.definir_callback_estado_fala(self._callback_estado_fala)
        if ESCUTA_CONTINUA_ATIVADA:
            self._thread_escuta_continua = threading.Thread(target=self._loop_escuta_continua, daemon=True)
            self._thread_escuta_continua.start()

        # Estado do agente (estado_sofos.py) — produzido aqui
        # (_atualizar_status, fala), observado pela interface: o núcleo do
        # widget e o mascote (_ao_mudar_estado).
        self.estado = GerenciadorEstado()
        self._falando_resumo_do_dia = False  # a fala do resumo do dia vira a capivara do café
        _marcar_boot("inicialização (banco, contexto, voz)")

        largura_tela = win32api.GetSystemMetrics(0)  # SM_CXSCREEN
        pos_x = largura_tela - LARGURA_JANELA - MARGEM_TELA
        self.window = webview.create_window(
            "Sofos",
            url=HTML_WIDGET,
            width=LARGURA_JANELA,
            height=ALTURA_JANELA,
            x=pos_x,
            y=MARGEM_TELA,
            frameless=True,
            easy_drag=False,  # a barra de título já arrasta via CSS (-webkit-app-region: drag)
            # Sem isso o pywebview bloqueia seleção de texto na página toda —
            # o Pedro quer selecionar/copiar as respostas. O resto do widget
            # continua sem seleção pelo user-select: none do body (style.css).
            text_select=True,
            # Era sempre True; virou opção (painel de configurações).
            on_top=preferencias_interface.carregar()["widget_sempre_no_topo"],
            # transparent=True tirado de propósito: testado ao vivo, deixava
            # a janela INTEIRA "clique-através" (nem texto dava pra digitar,
            # teclado travava o app) — no Windows isso normalmente sai como
            # WS_EX_TRANSPARENT, que faz o SO ignorar o mouse na janela de
            # verdade, não só nos cantos. Cantos ficam quadrados por
            # enquanto — funcionar é mais importante que arredondar.
            js_api=_PonteJS(self),
        )
        # Capivara que aparece no lugar do widget quando ele é minimizado.
        self.mascote = mascote.Mascote(
            ao_abrir=self.restaurar,
            ao_configurar=self._abrir_configuracoes,
            ao_fechar=self.fechar,
            ao_receber_carinho=self.estado.acordar,
        )
        self.mascote.iniciar()
        _marcar_boot("janela e mascote criados")
        self.estado.observar(self._ao_mudar_estado)
        tools_registry.ao_executar(self._ao_executar_ferramenta)
        permissions.ao_bloquear(self._ao_bloquear_acao)
        threading.Thread(target=self._esperar_pedido_de_mostrar, daemon=True).start()
        threading.Thread(target=self._observar_chat_mobile, daemon=True).start()
        threading.Thread(target=self._checar_lembretes, daemon=True).start()
        iniciar_arduino()

    def rodar(self):
        # debug=False de propósito: com debug ligado (ou no padrão de
        # algumas versões do pywebview), o inspetor nativo fica sondando
        # propriedades do WebView2 (window.native.browser.webview.*) de
        # uma thread que não é a de UI — só gera ruído de exceção no
        # console (não afeta a janela em si), silenciado explicitamente.
        webview.start(debug=False)

    # ── Fala: acende/apaga o estado "falando" do núcleo ────
    # Registrado em voz.py (definir_callback_estado_fala) — chamado da
    # thread de fala (_worker_fala), não da principal; _js já é seguro
    # de chamar de qualquer thread (pywebview cuida disso por dentro).

    def _callback_estado_fala(self, falando: bool):
        if not falando:
            # Janela de silêncio depois que o áudio termina de tocar —
            # ver VOZ_POS_FALA_MUDO_SEGUNDOS acima.
            self._voz_muda_ate = time.monotonic() + VOZ_POS_FALA_MUDO_SEGUNDOS
        if falando:
            self._js("sofosStartAmp();")
            if self._falando_resumo_do_dia:
                self.estado.definir(Estado.MORNING)  # capivara do café
            elif self.estado.atual not in _REACOES_QUE_GANHAM_DA_FALA:
                # Reação momentânea (animada, brava, não entendi...) fica
                # na tela os segundos dela mesmo com o Sofos falando — senão
                # sumiria na hora: quase toda resposta é falada logo depois.
                self.estado.definir(Estado.SPEAKING)
        else:
            self._js("sofosStopAmp();")
            self._falando_resumo_do_dia = False
            if self.estado.atual in (Estado.SPEAKING, Estado.MORNING):
                # Terminou de falar e a escuta segue esperando o pedido/a
                # resposta: volta pra "ouvindo", não pra parada. (Só mexe se
                # ainda está "falando" — se algo já trocou o estado, como uma
                # interrupção que voltou a ouvir, não passa por cima.)
                ouvindo = time.monotonic() < self._ouvindo_ate
                self.estado.definir(Estado.LISTENING if ouvindo else Estado.IDLE)

    # ── Interface observando o estado (estado_sofos.py) ─────

    def _ao_mudar_estado(self, estado: Estado, detalhe: str):
        """Única tradução estado -> interface. O núcleo do widget mantém
        os mesmos 4 visuais de sempre (idle/ouvindo/falando/processando);
        o mascote tem um sprite pra cada estado."""
        self.mascote.definir_estado(estado.value)
        if estado is Estado.LISTENING:
            self._js_call("sofosSetState", "ouvindo")
        elif estado in (Estado.SPEAKING, Estado.MORNING):
            self._js_call("sofosSetState", "falando")
        elif estado in (Estado.IDLE, Estado.SUCCESS, Estado.SLEEPING) or estado in _REACOES_QUE_GANHAM_DA_FALA:
            self._js_call("sofosSetState", "idle")
        else:
            self._js_call("sofosSetState", "processando", detalhe)

    # ── Momentos que só o mascote mostra (livro, celular, alerta...) ──

    def _ao_executar_ferramenta(self, nome: str):
        if nome in _FERRAMENTAS_DE_ESTUDO:
            self.estado.definir(Estado.STUDYING, "Estudando...")
        elif nome == "pesquisar_na_web":
            self.estado.definir(Estado.WORKING, "Pesquisando...")

    def _ao_bloquear_acao(self, acao: str):
        self.estado.definir(Estado.BLOCKED)

    # ── Minimizar pro mascote / voltar ──────────────────────

    def minimizar(self):
        self.window.hide()
        self.mascote.mostrar()

    def restaurar(self):
        self.mascote.ocultar()
        self.window.show()

    def _abrir_configuracoes(self):
        self.restaurar()
        self._js("sofosAbrirConfiguracoes()")

    def obter_preferencias(self):
        return {
            "widget_sempre_no_topo": self.window.on_top,
            "mascote_sempre_no_topo": self.mascote.sempre_no_topo,
        }

    def definir_widget_sempre_no_topo(self, valor):
        self.window.on_top = bool(valor)
        preferencias_interface.salvar(widget_sempre_no_topo=bool(valor))

    def definir_mascote_sempre_no_topo(self, valor):
        self.mascote.definir_sempre_no_topo(bool(valor))

    def _esperar_pedido_de_mostrar(self):
        """Abrir o Sofos de novo (atalho/.bat) enquanto ele já roda —
        ex: depois de "Ocultar mascote" no menu, quando nada dele fica
        visível — traz a janela de volta em vez de só avisar que já está
        aberto (ver iniciar())."""
        evento = win32event.CreateEvent(None, False, False, _EVENTO_MOSTRAR)
        while True:
            win32event.WaitForSingleObject(evento, win32event.INFINITE)
            self.restaurar()

    # ── Ponte Python -> página ──────────────────────────────

    def _js(self, expressao: str):
        """Roda uma expressão JS na página. Silencioso se a janela ainda
        não carregou (ex: chamada muito cedo) — não é motivo pra travar
        uma thread de trabalho por causa de um efeito visual perdido.

        Checa _pagina_pronta e não só self.window: o evaluate_js do
        pywebview ESPERA a página carregar (até 20 s) antes de desistir.
        Chamado antes do webview.start() — o observador de estado é
        chamado na hora em que se registra, no __init__ — travava a thread
        principal 20 s e o widget só aparecia depois disso (visto ao
        vivo: "página carregada" em 23 s). O estado de antes da página
        carregar é sincronizado em pronto()."""
        if not self.window or not self._pagina_pronta:
            return
        try:
            self.window.evaluate_js(expressao)
        except Exception:
            pass

    def _js_call(self, funcao: str, *args):
        argumentos = ", ".join(json.dumps(a, ensure_ascii=False) for a in args)
        self._js(f"{funcao}({argumentos})")

    # ── Superfície chamada pelo JavaScript (pywebview.api.*) ───

    def pronto(self):
        """main.js chama isso assim que a página carrega — evita a
        janela de corrida de tentar falar com a página antes dela existir."""
        self._pagina_pronta = True
        _marcar_boot("página carregada (widget visível)")
        # Estado que mudou antes da página existir (ex: já ouvindo) — o
        # _js ignorava tudo até aqui.
        self._ao_mudar_estado(self.estado.atual, "")
        if not ESCUTA_CONTINUA_ATIVADA:
            self._js_call("sofosSetPushToTalk")
            try:
                import voz
                voz.precarregar_vivo()
            except ImportError:
                pass
        # Sem mais boas-vindas na tela (era "Sofos iniciado. Olá!" etc,
        # ficava parecendo terminal de chat) — só no console, pra quem
        # tá de olho no terminal onde o Sofos foi iniciado.
        self._print_console("Sofos iniciado.")
        self._print_console(f"Modelo: {MODELO_TEXTO}")
        self._print_console(f"Voz: {'ativada' if VOZ_ATIVADA else 'desativada'}")
        threading.Thread(target=self._dar_resumo_do_dia_se_ainda_nao_deu, daemon=True).start()

    def _dar_resumo_do_dia_se_ainda_nao_deu(self):
        """Sempre fala alguma coisa ao abrir o widget — o resumo do dia
        completo (lembretes de hoje, contas fixas vencendo, próximo da
        maratona MCU) na primeira abertura do dia (ver resumo.py/db.py),
        ou só uma saudação curta e variada (personality.py) nas aberturas
        seguintes no mesmo dia. Antes só o primeiro caso falava algo —
        reabrir o widget várias vezes no mesmo dia ficava em silêncio
        total, sem reconhecer que o Pedro voltou. Roda em thread pra não
        travar pronto() esperando o Firestore do Nexo/Doomsday responder.

        registrar_interacao() aqui (não só dentro de
        talvez_saudacao_de_retorno) garante que a PRIMEIRA mensagem
        digitada/falada depois do boot sempre caia no limiar mínimo de
        gap (ver personality._GAP_MINIMO_SEGUNDOS) e fique em silêncio —
        sem isso, a saudação do boot e a resposta à primeira mensagem
        competiriam pela vez de falar."""
        try:
            if deve_dar_resumo_hoje():
                resultado = montar_resumo_do_dia()
                marcar_resumo_dado_hoje()
                # Capivara do café enquanto fala o resumo (ver
                # _callback_estado_fala); sem voz, aparece uns instantes.
                if VOZ_ATIVADA:
                    self._falando_resumo_do_dia = True
                else:
                    self.estado.definir_se_livre(Estado.MORNING)
            else:
                resultado = personality.gerar_saudacao(primeira_interacao_dia=False)
            personality.registrar_interacao()
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._print_console(f"[resumo] erro ao montar resumo do dia: {e}")

    def enviar_texto(self, texto: str):
        texto = (texto or "").strip()
        # "Sofos, ..." digitado no começo sai, igual na voz — visto ao vivo
        # virando parte do título de um lembrete ("Sofos, de comprar pão").
        chamado = palavra_ativacao.achar(texto)
        if chamado and chamado[0] == 0:
            texto = texto[chamado[1]:].strip(" ,.:") or texto
        if not texto:
            return
        self.estado.acordar()  # pela voz, o "🎤" da palavra de ativação já acorda
        self._talvez_saudar_retorno()
        self._processar_texto(texto)

    def _talvez_saudar_retorno(self):
        """Chamado nas duas bordas de entrada de mensagem (aqui e no
        despacho da escuta contínua) — nunca dentro de _processar_texto/
        _processar_texto_interno, que recursam em si mesmas pro comando
        "de novo" e disparariam a saudação duas vezes nesse caso.
        personality.talvez_saudacao_de_retorno() já decide sozinho se o
        intervalo desde a última interação justifica dizer algo (None a
        maior parte do tempo, numa conversa contínua)."""
        saudacao = personality.talvez_saudacao_de_retorno()
        if not saudacao:
            return
        self._mostrar("sistema", f"Sofos: {saudacao}\n\n")
        if VOZ_ATIVADA:
            import voz
            voz.falar(saudacao)

    def alternar_mudo(self):
        """Botão do mic — não é mais push-to-talk (ver
        _loop_escuta_continua, que já ouve sozinho), só liga/desliga a
        escuta contínua. Com a escuta contínua desligada
        (SOFOS_ESCUTA_CONTINUA=false) volta a ser push-to-talk: cada clique
        grava um pedido (ver _ouvir_uma_vez)."""
        if not ESCUTA_CONTINUA_ATIVADA:
            if not self._gravando_pedido.is_set():
                threading.Thread(target=self._ouvir_uma_vez, daemon=True).start()
            return False
        self._voz_mutado = not self._voz_mutado
        self._js_call("sofosSetMuted", self._voz_mutado)
        self._mostrar("sistema", f"Microfone {'mutado' if self._voz_mutado else 'ativado'}.\n")
        return self._voz_mutado

    def _ouvir_uma_vez(self):
        """Push-to-talk: grava até o silêncio, transcreve e trata como um
        pedido falado — sem palavra de ativação, o clique já é o chamado."""
        try:
            import voz
        except ImportError:
            self._mostrar("erro", "Voz indisponível: instale faster-whisper e sounddevice.\n\n")
            return
        if voz.esta_falando_ou_pendente():
            return  # não grava o próprio áudio do Sofos
        self._gravando_pedido.set()
        try:
            self.estado.definir(Estado.LISTENING)
            self._js_call("sofosSetNivelMic", 1)
            try:
                texto = voz.ouvir_ao_vivo(lambda t: self._js_call("sofosSetParcial", t)).strip()
            except Exception as e:
                self._mostrar("erro", f"Erro ao ouvir: {e}\n\n")
                self._print_console(f"[voz] erro no push-to-talk: {e}")
                self.estado.definir(Estado.IDLE)
                return
            finally:
                self._js_call("sofosSetNivelMic", 0)
                self._js_call("sofosSetParcial", "")
            if not texto:
                self.estado.definir(Estado.IDLE)
                return
            self._mostrar("destaque", f"Você (voz): {texto}\n")
            self._talvez_saudar_retorno()
            self._desabilitar_botoes()
            try:
                self._processar_texto_interno(texto)
            except Exception as e:
                self._mostrar("erro", f"Erro de voz: {e}\n\n")
                self._print_console(f"[voz] erro ao processar comando: {e}")
            finally:
                self._habilitar_botoes()
        finally:
            self._gravando_pedido.clear()

    def ver_tela(self):
        self._mostrar("destaque", "Você: [capturando tela...]\n")
        threading.Thread(target=self._chamar_ollama_visao, daemon=True).start()

    def limpar(self):
        self._historico_conversa = []
        self._js("sofosClear()")
        self._js_call("sofosSetState", "idle", "Histórico limpo.")

    def fechar(self):
        # Sinaliza a escuta contínua (_loop_escuta_continua) pra parar e dá
        # um tempo curto pra ela sair de fato — fechando o stream do
        # PortAudio de forma limpa (stop()+close() via o "with" de
        # voz.stream_continuo) ANTES da janela ser destruída/o processo
        # encerrar. Achado ao vivo (não era o bug que parecia ser): fechar
        # com a thread ainda presa num stream.read() nativo corria contra
        # o processo sendo derrubado, e ISSO é o que batia o access
        # violation dentro do PortAudio (libportaudio64bit.dll) — não um
        # crash espontâneo em escuta normal, era sempre no fechamento.
        #
        # join(timeout=2) cobre o caso comum (ciclo de escuta ocioso, que
        # checa a flag a cada fração de segundo) sem deixar "fechar"
        # lento — se por azar fechou bem no meio de gravar uma fala real,
        # a thread pode não notar a tempo, mas isso é raro comparado a
        # "todo fechamento".
        self._parar_escuta.set()
        if self._thread_escuta_continua is not None:
            self._thread_escuta_continua.join(timeout=2)
        self.mascote.encerrar()
        if self.window:
            self.window.destroy()
        # os._exit não dá flush no stdout sozinho (ao contrário de um
        # sys.exit()/retorno normal) — sem isso, todo print console
        # "preso" no buffer (stdout bufferizado por não ser um terminal
        # de verdade) simplesmente sumia, nunca chegava a aparecer.
        sys.stdout.flush()
        sys.stderr.flush()
        # os._exit em vez de deixar o interpretador desligar sozinho:
        # pula o shutdown "arrumadinho" do Python (finalizar extensões C,
        # descarregar DLLs em ordem) — exatamente a hora em que a corrida
        # acontecia se sobrasse qualquer coisa nativa pendente, mesmo
        # depois do join acima. Encerramento já é definitivo aqui, não
        # tem nada pra salvar.
        os._exit(0)

    def reiniciar_servidor(self):
        """Botão do quick-row (qa-servidor) — mesma ação de dizer
        "reinicia o servidor" por voz/chat, só que sem precisar digitar
        nada (ver reiniciar_servidor_remoto())."""
        threading.Thread(target=self._executar_reiniciar_servidor_remoto, daemon=True).start()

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

        # ── Caso 0: Repetir o último comando ("de novo", "repete") ──
        if _eh_pedido_de_repetir(texto):
            if not self._ultimo_comando:
                self._mostrar("aviso", "Sofos: Ainda não fiz nada nessa sessão pra repetir.\n\n")
                self._atualizar_status("Pronto.")
                return
            self._processar_texto(self._ultimo_comando)
            return

        # ── Caso 0b: Falar login do Sala do Futuro oculto ("fala pra mim") ──
        if _eh_pedido_de_falar_login_sala_futuro(texto):
            if VOZ_ATIVADA:
                import voz
                if voz.falar_login_sala_futuro():
                    self._atualizar_status("Pronto.")
                    return
            self._mostrar("aviso", "Sofos: Não tenho nenhum login do Sala do Futuro guardado pra falar agora.\n\n")
            self._atualizar_status("Pronto.")
            return

        # Só grava como "último comando" fora de uma confirmação pendente
        # (sim/não pra código, commit ou ação do Permission Manager) —
        # senão "de novo" repetiria um "sim" isolado, sem sentido nenhum
        # já sem a confirmação por trás.
        if not (self._codigo_pendente or self._commit_pendente or permissions.tem_pendente()):
            self._ultimo_comando = texto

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

        # ── Caso 1c: Confirmação de ação pendente (Permission Manager) ──
        if permissions.tem_pendente():
            texto_lower = texto.lower().strip()

            if texto_lower in ["sim", "s", "yes", "y", "confirma", "ok"]:
                threading.Thread(target=self._confirmar_acao_pendente, daemon=True).start()
                return

            if texto_lower in ["não", "nao", "n", "no", "cancela", "cancelar"]:
                self._mostrar("aviso", f"Sofos: {permissions.cancelar_pendente()}\n\n")
                self._atualizar_status("Pronto.")
                return

        # ── Caso 1c-bis: Lembretes de lugar (lugares.py) ──
        if lugares.eh_assunto(texto):
            threading.Thread(target=self._executar_lugares, args=(texto,), daemon=True).start()
            return

        # ── Caso 1d: Resposta a pendência de rotina (rotina.py) ──
        if self._tratar_resposta_pendencia_rotina(texto):
            return

        # ── Caso 2: Aprendizado ("aprende que X") ──────────
        fato = extrair_aprendizado(texto)
        if fato:
            threading.Thread(
                target=self._executar_aprendizado,
                args=(fato,),
                daemon=True,
            ).start()
            return

        # ── Caso 2a: Ensino de conhecimento ("aprende sobre X que Y") ──
        # Diferente do caso 2 (fato pessoal do Pedro, vai pro .md): isso é
        # conhecimento geral (ex: video game), guardado na base de busca —
        # o regex exige "sobre" entre o verbo e o "que", então não colide.
        ensinamento = extrair_ensinamento(texto)
        if ensinamento:
            threading.Thread(
                target=self._executar_ensinar,
                args=(ensinamento,),
                daemon=True,
            ).start()
            return

        # ── Caso 2a2: Criar login novo ("cria o login de X: <dados>") ──
        # Dado sensível (RA/Dígito/Senha) — grava exatamente como digitado,
        # sem passar por modelo (mesmo motivo do caso 2a acima).
        criacao_login = extrair_criacao_login(texto)
        if criacao_login:
            threading.Thread(
                target=self._executar_criar_login,
                args=(criacao_login,),
                daemon=True,
            ).start()
            return

        # ── Caso 2b: Servidor remoto (status/abrir/fechar) ──
        # Status checado ANTES de abrir/fechar: "está ligado" também bate
        # no verbo de abrir ("lig\w+"), senão viraria um "abre" por engano.
        if _eh_pergunta_status_servidor_remoto(texto):
            threading.Thread(target=self._executar_status_servidor_remoto, daemon=True).start()
            return
        if _eh_pedido_de_reiniciar_servidor_remoto(texto):
            threading.Thread(target=self._executar_reiniciar_servidor_remoto, daemon=True).start()
            return
        if _eh_pedido_de_fechar_servidor_remoto(texto):
            threading.Thread(target=self._executar_fechar_servidor_remoto, daemon=True).start()
            return
        if _eh_pedido_de_abrir_servidor_remoto(texto):
            threading.Thread(target=self._executar_abrir_servidor_remoto, daemon=True).start()
            return

        # ── Caso 2c: Download de vídeo por URL ─────────────
        # Verbo próprio ("baix...", não bate em VERBO_TAREFA) — checado
        # antes de tarefa/clique pra não disputar com eles.
        if eh_pedido_de_download(texto):
            threading.Thread(
                target=self._executar_download,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 2d: Download de galeria/fotos por URL ─────
        if eh_pedido_de_galeria(texto):
            threading.Thread(
                target=self._executar_galeria,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 2d-bis-tarefas: Gerenciador de tarefas pelo chat
        # (tarefas_chat.py) — "coloca essa tarefa como prioridade alta",
        # "o que falta na tarefa do otorrino?". Antes do lembrete comum e
        # da lista antiga, mesmo motivo do llm_client.py.
        if tarefas_chat.eh_pedido_de_gerenciar_tarefa(texto):
            threading.Thread(
                target=self._executar_gerenciar_tarefa,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 2d-ter: Tarefa por EVENTO (tasks.py) — "quando eu chegar
        # em casa, me lembre de X" — checado ANTES do lembrete comum
        # abaixo de propósito: "amanhã quando eu chegar em casa, lembre
        # de X" também tem "amanhã" + "lembre", e o lembrete comum bateria
        # primeiro (interpretaria "amanhã às 9h" e perderia o gatilho de
        # evento) se checado depois.
        if eh_pedido_de_criar_task_evento(texto):
            threading.Thread(
                target=self._executar_criar_task_evento,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 2d-ter-b: Lembrete diário implícito (tasks.py) — "me
        # lembre DE tirar o lixo" SEM nenhuma data/hora vira tarefa
        # recorrente diária (decisão do Pedro: sem data = "todo dia até eu
        # cancelar", não um pedido incompleto). Checado antes do lembrete
        # comum, mas o próprio parser já se protege: só bate se NÃO tiver
        # data/hora nenhuma (interpretar_pedido_de_task já cobre esse caso
        # com data) e o conector for "de/pra/para" — "lembra QUE X" (fato
        # pra memória) fica de fora de propósito, sem mudança nenhuma.
        if eh_pedido_de_lembrete_diario(texto):
            threading.Thread(
                target=self._executar_lembrete_diario,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 2d-bis: Lembrete com horário ("lembra às 15h de X") ─
        # Só bate se achar um marcador de data/hora reconhecido (ver
        # lembretes.py) — "lembra que X" sem horário nenhum não entra
        # aqui, segue pro Ollama como memória comum de sempre.
        if eh_pedido_de_lembrete(texto):
            threading.Thread(
                target=self._executar_lembrete,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 2d-ter: Listar lembretes ("ver meus lembretes") ────
        # Direto do banco — sem isso, o Ollama caía no Caso 6 e INVENTAVA
        # uma resposta plausível sem saber de verdade (testado ao vivo:
        # disse "nenhum lembrete registrado" com um lembrete já marcado).
        if eh_pedido_de_listar_lembretes(texto):
            threading.Thread(target=self._executar_listar_lembretes, daemon=True).start()
            return

        # ── Caso 2d-quater: Registrar gasto no Nexo ("gastei 50 no
        # mercado") ── Checa ANTES do resumo financeiro (Caso 2d-quinquies
        # logo abaixo) porque "gastei" também bate no gatilho de "quanto"
        # de uma pergunta, mas aqui é o verbo no passado com valor — ação
        # de escrita, não consulta.
        if eh_pedido_de_registrar_gasto(texto):
            threading.Thread(
                target=self._executar_registrar_gasto,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 2d-quinquies: Resumo financeiro do Nexo ("quanto gastei
        # esse mês", "saldo do vr") ── Direto do Firestore, sem passar
        # pelo Ollama pelo mesmo motivo dos lembretes: dinheiro é dado
        # sério demais pra deixar o modelo chutar valor.
        if eh_pedido_de_resumo_financeiro(texto):
            threading.Thread(
                target=self._executar_resumo_financeiro,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 2d-sexies: Doomsday/MCU (último assistido, próximo,
        # quantos faltam, marcar como assistido) ── Direto do Firestore do
        # app, mesma lógica de lembretes/finanças: sem isso o Ollama
        # inventaria um título qualquer sem saber o que foi assistido de
        # verdade. "Marcar" checado ANTES de "próximo" e "último" porque
        # "acabei de assistir X" também tem a palavra "assisti".
        if eh_pedido_de_marcar_assistido(texto):
            threading.Thread(
                target=self._executar_marcar_assistido,
                args=(texto,),
                daemon=True,
            ).start()
            return
        if eh_pedido_de_ultimo_assistido(texto):
            threading.Thread(target=self._executar_ultimo_assistido, daemon=True).start()
            return
        if eh_pedido_de_proximo_assistir(texto):
            threading.Thread(target=self._executar_proximo_assistir, daemon=True).start()
            return
        if eh_pedido_de_quantos_faltam(texto):
            threading.Thread(target=self._executar_quantos_faltam, daemon=True).start()
            return

        # ── Caso 2d-septies: Agenda de hoje (Google Calendar, pessoal +
        # trabalho) ── Direto do agenda.py, mesmo motivo dos outros: sem
        # isso o Ollama inventaria compromisso que não existe. "Próximo
        # compromisso" checado ANTES do genérico: as duas frases batem no
        # mesmo gatilho ("compromisso"/"reunião"), mas "próximo" pede um
        # filtro diferente (só o que ainda não passou, não a lista toda).
        if eh_pedido_de_proximo_compromisso(texto):
            threading.Thread(target=self._executar_proximo_compromisso, daemon=True).start()
            return
        if eh_pedido_de_compromisso_em_dia(texto):
            threading.Thread(
                target=self._executar_compromisso_em_dia,
                args=(texto,),
                daemon=True,
            ).start()
            return
        if eh_pedido_de_agenda_hoje(texto):
            threading.Thread(target=self._executar_agenda_hoje, daemon=True).start()
            return

        # ── Caso 2d-septies-b: Task Manager (tasks.py) — tarefa COM prazo/
        # recorrência, checado ANTES de tarefas_pessoais logo abaixo:
        # "adiciona uma tarefa de X amanhã às 19h" bate no verbo+substantivo
        # das duas, mas só aqui o prazo é entendido — checando tarefas_
        # pessoais primeiro, a data seria descartada silenciosamente.
        # (Tarefa por EVENTO já foi checada mais acima, ANTES do lembrete
        # com horário — "amanhã quando eu chegar em casa..." também tem
        # "amanhã" e "lembre", e o lembrete comum bateria primeiro.)
        if eh_pedido_de_criar_task(texto):
            threading.Thread(
                target=self._executar_criar_task,
                args=(texto,),
                daemon=True,
            ).start()
            return
        if eh_pedido_de_listar_tasks(texto):
            threading.Thread(target=self._executar_listar_tasks, daemon=True).start()
            return
        if eh_pedido_de_cancelar_task(texto):
            threading.Thread(
                target=self._executar_cancelar_task,
                args=(texto,),
                daemon=True,
            ).start()
            return
        # "Cheguei"/"saí de X" — dispara tarefa(s) por evento esperando
        # esse gatilho (ver tasks.resolver_evento_usuario). Palavra bem
        # específica, sem risco real de colidir com os outros gatilhos.
        if eh_pedido_de_evento_usuario(texto):
            threading.Thread(
                target=self._executar_evento_usuario,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 2d-octies: Lista de tarefas sem prazo (tarefas_pessoais.py)
        # ── "adiciona" checado antes de "concluir" antes de "listar", mas
        # eh_pedido_de_listar_tarefas já se auto-exclui se bater nos outros
        # dois, então a ordem exata aqui não é crítica.
        if eh_pedido_de_adicionar_tarefa(texto):
            threading.Thread(
                target=self._executar_adicionar_tarefa,
                args=(texto,),
                daemon=True,
            ).start()
            return
        if eh_pedido_de_concluir_tarefa(texto):
            threading.Thread(
                target=self._executar_concluir_tarefa,
                args=(texto,),
                daemon=True,
            ).start()
            return
        if eh_pedido_de_listar_tarefas(texto):
            threading.Thread(target=self._executar_listar_tarefas, daemon=True).start()
            return

        # ── Caso 2d-novies: Previsão do tempo (clima.py) ────
        if eh_pedido_de_previsao_tempo(texto):
            threading.Thread(target=self._executar_previsao_tempo, daemon=True).start()
            return

        # ── Caso 2d-decies: Quando passa o ônibus (onibus.py) ────
        if _eh_assunto_onibus(texto):
            threading.Thread(target=self._executar_onibus, args=(texto,), daemon=True).start()
            return

        # ── Caso 2e: Pergunta sobre downloads passados ─────
        # Checado antes do Ollama de propósito — testado na prática, um
        # bloco de contexto sozinho não bastou pro modelo não inventar
        # detalhes (data e fonte falsas). Resposta direto do banco.
        if eh_pergunta_sobre_downloads(texto):
            threading.Thread(
                target=self._executar_pergunta_downloads,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 2ey: Pergunta sobre o sensor de movimento (arduino.py) —
        # mesmo motivo do caso 2e acima: estado em tempo real de sensor
        # nunca passa pelo Ollama.
        if eh_pergunta_sobre_movimento(texto):
            threading.Thread(
                target=self._executar_pergunta_sensor,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 2ez: Armar/desarmar o alarme de saída (alarme.py) —
        # checado ANTES de eh_pedido_de_evento_usuario de propósito: "para
        # o alarme" não deve competir com nenhum gatilho de tarefa por
        # evento (só "cheguei"/"saí de X" batem lá, sem colisão real, mas
        # a ordem deixa a intenção explícita).
        if eh_pedido_de_armar_alarme(texto):
            threading.Thread(
                target=self._executar_armar_alarme,
                args=(texto,),
                daemon=True,
            ).start()
            return
        if eh_pedido_de_desarmar_alarme(texto):
            threading.Thread(
                target=self._executar_desarmar_alarme,
                args=(texto,),
                daemon=True,
            ).start()
            return
        if eh_pergunta_sobre_historico_alarme(texto):
            threading.Thread(
                target=self._executar_historico_alarme,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 2ez2: Resolver problema de matemática pela câmera
        # (matematica.py) — "resolve essa conta/continha". Operação lenta
        # (foto + modelo de visão), mas roda inteira dentro da própria
        # thread abaixo, então não trava a UI nem a leitura do Arduino.
        if eh_pedido_de_resolver_matematica(texto):
            threading.Thread(
                target=self._executar_problema_matematica,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 2ez3: Spotify (spotify.py) — conectar/desconectar,
        # adicionar/remover música de playlist, música atual, dispositivos,
        # tocar em um dispositivo. Regex cobre as frases mais comuns antes
        # do tool-calling: testado ao vivo que o modelo local às vezes só
        # CONVERSA sobre Spotify em vez de chamar a ferramenta.
        if eh_pedido_spotify(texto):
            threading.Thread(
                target=self._executar_spotify,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 2f: Pergunta analítica sobre os dados ("quantas
        # mensagens eu mandei") — banco.py traduz pra SQL e roda direto,
        # sem o Ollama narrar o número (mesmo motivo do caso 2e acima).
        if eh_pergunta_sobre_dados(texto):
            threading.Thread(
                target=self._executar_pergunta_dados,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 2fx: Estação de casa ("minhas estações de casa são
        # X e Y") — origem padrão pra "quero ir para X" sem dizer de onde.
        if eh_pedido_de_estacao_casa(texto):
            threading.Thread(
                target=self._executar_estacao_casa,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 2g: Rota de metrô/CPTM ("caminho de X até Y") ─────
        # Cálculo 100% em código (grafo real, transporte.py) — caminho
        # errado aqui faz você chegar atrasado de verdade, não é trivia.
        if eh_pedido_de_rota(texto):
            threading.Thread(
                target=self._executar_rota,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 3: Tarefa (arquivo, script, navegador) ────
        # Checado ANTES do clique: "abre X" também bate no detector de
        # clique (clique.py), mas um alvo conhecido (arquivo/site/Sala do
        # Futuro) é sempre tarefa real, nunca um elemento pra clicar na tela.
        #
        # "ou detectar_pedido_abrir_referencia"/"ou eh_pedido_de_sala_futuro"
        # — achado testando ao vivo, os dois: eh_pedido_de_tarefa exige um
        # ALVO_TAREFA concreto (substantivo tipo "arquivo"/"pasta" ou uma
        # extensão). "abre ele" sozinho (sem nome nenhum, o caso de USO do
        # Context Manager) e "verifica <módulo> <pessoa>" (sem "expansão"/
        # "atividades" nem palavra-categoria nenhuma) não batiam em
        # ALVO_TAREFA — os dois caíam mais pra frente no dispatch (fluxo
        # normal/chat genérico) e nada acontecia de verdade.
        if (
            eh_pedido_de_tarefa(texto)
            or reference_resolver.detectar_pedido_abrir_referencia(texto)
            or eh_pedido_de_sala_futuro(texto)
        ):
            threading.Thread(
                target=self._executar_tarefa,
                args=(texto,),
                daemon=True,
            ).start()
            return

        # ── Caso 3b: Câmera (Yoosee) ────────────────────────
        # Checado ANTES do clique genérico pelo mesmo motivo do Caso 3:
        # "abre a câmera" bate no detector de clique também, mas câmera é
        # sempre a automação dedicada (clique.abrir_camera), nunca um
        # elemento genérico pra procurar na tela.
        if _eh_pedido_de_camera(texto):
            threading.Thread(target=self._executar_abrir_camera, daemon=True).start()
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

    # ── Chamadas aos módulos (em threads) ──────────────────

    def _loop_escuta_continua(self):
        """Escuta ambiente sempre ligada (ver ESCUTA_CONTINUA_ATIVADA,
        iniciada em __init__). Só age quando reconhece a palavra de
        ativação "Sofos" (palavra_ativacao.py), ou num trecho falado dentro
        da janela de graça logo depois de um pedido reconhecido
        (VOZ_GRACE_SEGUNDOS) — pra um pedido em duas partes ("Sofos, cria
        uma tarefa" — pausa — "pra amanhã às 10h") não precisar repetir
        o nome.

        Esta thread só TRANSCREVE: quem lê o microfone, sem nunca parar, é
        o escuta_continua.Captador, que entrega os trechos de fala numa
        fila (ver o porquê lá — antes, transcrever deixava o Sofos surdo).
        Enquanto mutado (alternar_mudo) ou com o Sofos falando + a janela
        curta depois (VOZ_POS_FALA_MUDO_SEGUNDOS), o captador descarta o
        áudio — evita ele se auto-ouvir pelo próprio eco.

        Cada trecho fora da janela de graça é conferido primeiro no modo
        rápido do Whisper, e só o que tem "Sofos" é transcrito de novo com
        qualidade normal — ver _transcrever_trecho."""
        try:
            import escuta_continua
            import voz
        except ImportError:
            self._print_console("[voz] escuta contínua desligada: instale faster-whisper e sounddevice.")
            return

        captador = escuta_continua.Captador(
            pausado=lambda: (
                self._voz_mutado
                or voz.esta_falando_ou_pendente()
                or time.monotonic() < self._voz_muda_ate
            ),
            parar=self._parar_escuta,
            ao_erro=self._print_console,
        )
        self._captador = captador
        captador.iniciar()
        threading.Thread(target=self._mostrar_nivel_mic, args=(captador,), daemon=True).start()

        grace_ate = 0.0
        graca_so_resposta_curta = False  # janela aberta só pra responder uma pergunta do Sofos
        devolvido = None  # trecho tirado da fila esperando continuação, mas que era fala nova
        try:
            while not self._parar_escuta.is_set():
                if devolvido is not None:
                    trecho_audio, devolvido = devolvido, None
                else:
                    try:
                        trecho_audio = captador.fila.get(timeout=0.3)
                    except queue.Empty:
                        if grace_ate and time.monotonic() > grace_ate:
                            grace_ate, graca_so_resposta_curta = 0.0, False
                            if self.estado.atual is Estado.LISTENING:
                                self.estado.definir(Estado.IDLE)  # ninguém falou: para de ouvir
                        continue
                if self._voz_mutado:
                    continue

                em_graca = trecho_audio.inicio < grace_ate
                # Conversa de fundo que ficou pra trás enquanto o Whisper
                # estava ocupado: transcrever o passado agora só atrasaria
                # o que está sendo dito agora.
                if not em_graca and time.monotonic() - trecho_audio.fim > ESCUTA_ATRASO_MAXIMO:
                    continue

                try:
                    texto = self._transcrever_trecho(voz, trecho_audio, em_graca)
                except Exception as e:
                    self._print_console(f"[voz] erro transcrevendo: {e}")
                    continue
                if not texto:
                    continue

                trecho = palavra_ativacao.achar(texto)
                if trecho:
                    inicio, fim = trecho
                    resto = (texto[:inicio] + " " + texto[fim:]).strip(" ,.")
                elif em_graca and graca_so_resposta_curta and len(texto.split()) > VOZ_GRACE_MAX_PALAVRAS:
                    # Esperando um "sim"/"foi normal" — falação comprida sem
                    # "Sofos" é conversa de outra pessoa, não a resposta.
                    self._print_console(f"  (ouvido, sem chamar o Sofos: {texto.strip()})")
                    continue
                elif em_graca:
                    resto = texto.strip()
                else:
                    continue  # _transcrever_trecho já deixou registrado no console

                # A janela de graça é usada UMA vez — não se renova sozinha.
                # Antes cada pedido reabria a janela, e com conversa no fundo
                # ela se emendava sem fim (visto ao vivo: "ai que bonitinho"
                # das pessoas na sala virando pedidos, e um "eu acho que não"
                # respondendo a pergunta da rotina).
                grace_ate, graca_so_resposta_curta = 0.0, False
                self._ouvindo_ate = 0.0
                if not resto:
                    # Só disse "Sofos" sozinho — confirma em voz que está
                    # ouvindo (pedido do Pedro: sem isso ficava em silêncio
                    # total e não dava pra saber se funcionou) e abre a
                    # janela de graça pro pedido vir a seguir, de qualquer
                    # tamanho, sem repetir a palavra de ativação.
                    grace_ate = self._ouvindo_ate = time.monotonic() + VOZ_GRACE_SEGUNDOS
                    self.estado.definir(Estado.LISTENING)
                    self._mostrar("sistema", "Sofos: Estou ouvindo...\n\n")
                    if VOZ_ATIVADA:
                        voz.falar("Estou ouvindo.")
                    continue

                resto, devolvido = self._esperar_resto_da_fala(voz, captador, trecho_audio, resto)

                self._mostrar("destaque", f"Você (voz): {resto}\n")
                self._talvez_saudar_retorno()
                self._desabilitar_botoes()
                try:
                    self._processar_texto_interno(resto)
                except Exception as e:
                    self._mostrar("erro", f"Erro de voz: {e}\n\n")
                    self._print_console(f"[voz] erro ao processar comando: {e}")
                finally:
                    self._habilitar_botoes()
                    # Só reabre se o Sofos FEZ uma pergunta (confirmação,
                    # rotina) — e aí só pra resposta curta. Contado a partir
                    # do fim da resposta, não do começo do áudio.
                    if self._esperando_resposta_curta():
                        grace_ate = self._ouvindo_ate = time.monotonic() + VOZ_GRACE_SEGUNDOS
                        graca_so_resposta_curta = True
                        if self.estado.atual not in (Estado.SPEAKING, Estado.MORNING):
                            self.estado.definir(Estado.LISTENING)  # a pergunta já foi falada
        finally:
            # Espera o captador fechar o microfone de forma limpa (ver
            # fechar()) antes desta thread acabar.
            captador.esperar_fim(1.5)

    def _esperando_resposta_curta(self) -> bool:
        """O Sofos acabou de perguntar algo que se responde em poucas
        palavras: confirmação do Permission Manager ou do commit, código
        pendente, ou a pergunta da rotina ("foi tudo normal?")."""
        return bool(
            permissions.tem_pendente()
            or self._commit_pendente
            or self._codigo_pendente
            or rotina.tem_pendencia_aberta()
        )

    def _esperar_resto_da_fala(self, voz, captador, ultimo, texto: str):
        """Se o pedido parece ter parado no meio (pausa pra pensar —
        escuta_continua.parece_incompleta), espera o próximo trecho por
        até ESPERA_CONTINUACAO e junta. Visto ao vivo: "...estou querendo
        formatar..." foi respondido só pela metade. Devolve (texto,
        trecho_que_não_era_continuação | None) — esse volta pro loop como
        fala nova, nada é jogado fora."""
        import escuta_continua

        for _ in range(3):  # no máximo 3 emendas
            if not escuta_continua.parece_incompleta(texto):
                break
            self._atualizar_status("🎤 Ouvindo o resto...")
            try:
                proximo = captador.fila.get(timeout=escuta_continua.ESPERA_CONTINUACAO)
            except queue.Empty:
                break
            if proximo.inicio - ultimo.fim > escuta_continua.ESPERA_CONTINUACAO + 0.5:
                return texto, proximo
            continuacao = voz.transcrever(proximo.audio).strip()
            texto = f"{texto.rstrip(' .…')} {continuacao}".strip()
            ultimo = proximo
        return texto, None

    def _transcrever_trecho(self, voz, trecho, em_graca: bool) -> str | None:
        """Texto do trecho, ou None se não era pra gente.

        Na janela de graça, transcreve direto no modo normal (é
        continuação de um pedido). Fora dela, confere o trecho inteiro no
        modo rápido atrás do "Sofos" — inteiro, não só o começo: o Whisper
        trabalha em blocos de 30 s, então 3 s ou 16 s de áudio custam quase
        o mesmo (medido: ~1,5 s x ~2 s), e conferir só o começo perderia um
        "Sofos" emendado no meio da fala de outra pessoa. Achou o nome:
        transcreve de novo no modo normal, pro pedido sair com qualidade."""
        if em_graca:
            return voz.transcrever(trecho.audio)

        visto = voz.transcrever(trecho.audio, rapido=True, registrar=False)
        if palavra_ativacao.achar(visto):
            # Chamou o Sofos: a capivara aponta o microfone enquanto o pedido
            # é transcrito com qualidade (e enquanto espera o resto da fala).
            self.estado.definir(Estado.LISTENING)
            return voz.transcrever(trecho.audio)

        if visto.strip():
            # Fica no console (só nele) pra dar pra ver como o Whisper
            # escreveu um chamado que não foi reconhecido e ensinar a
            # grafia nova em palavra_ativacao.py.
            self._print_console(f"  (ouvido, sem chamar o Sofos: {visto.strip()})")
        return None

    def _mostrar_nivel_mic(self, captador):
        """Faz o botão do microfone pulsar com o volume que está chegando —
        dá pra ver na hora se o Sofos está ouvindo, sem abrir o console.
        Thread à parte de propósito: o evaluate_js espera a página
        responder, e o captador não pode parar de ler o microfone por
        causa disso."""
        ultimo = -1.0
        while not self._parar_escuta.is_set():
            nivel = 0.0 if self._voz_mutado else round(captador.nivel, 2)
            mascote_ = getattr(self, "mascote", None)  # a escuta pode subir antes do mascote
            if mascote_ is not None:
                mascote_.definir_nivel_microfone(nivel)  # microfone/tracinhos da capivara ouvindo
            if abs(nivel - ultimo) >= 0.03:
                self._js_call("sofosSetNivelMic", nivel)
                ultimo = nivel
            time.sleep(0.12)

    def _processar_texto_interno(self, texto: str):
        """
        Versão interna do processador de texto — não desabilita botões
        (pois já foram desabilitados pelo fluxo de voz).
        """
        # ── Caso 0: Repetir o último comando ("de novo", "repete") ──
        if _eh_pedido_de_repetir(texto):
            if not self._ultimo_comando:
                self._mostrar("aviso", "Sofos: Ainda não fiz nada nessa sessão pra repetir.\n\n")
                self._atualizar_status("Pronto.")
                return
            self._processar_texto_interno(self._ultimo_comando)
            return

        # ── Caso 0b: Falar login do Sala do Futuro oculto ("fala pra mim") ──
        if _eh_pedido_de_falar_login_sala_futuro(texto):
            if VOZ_ATIVADA:
                import voz
                if voz.falar_login_sala_futuro():
                    self._atualizar_status("Pronto.")
                    return
            self._mostrar("aviso", "Sofos: Não tenho nenhum login do Sala do Futuro guardado pra falar agora.\n\n")
            self._atualizar_status("Pronto.")
            return

        # Só grava como "último comando" fora de uma confirmação pendente
        # (sim/não pro commit ou pra ação do Permission Manager) — senão
        # "de novo" repetiria um "sim" isolado, sem sentido nenhum já sem
        # a confirmação por trás.
        if not (self._commit_pendente or permissions.tem_pendente()):
            self._ultimo_comando = texto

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

        if permissions.tem_pendente():
            texto_lower = texto.lower().strip()
            if texto_lower in ["sim", "s", "yes", "y", "confirma", "ok"]:
                self._confirmar_acao_pendente()
                return
            if texto_lower in ["não", "nao", "n", "no", "cancela", "cancelar"]:
                self._mostrar("aviso", f"Sofos: {permissions.cancelar_pendente()}\n\n")
                self._atualizar_status("Pronto.")
                return

        if lugares.eh_assunto(texto):
            self._executar_lugares(texto)
            return

        if self._tratar_resposta_pendencia_rotina(texto):
            return

        fato = extrair_aprendizado(texto)
        if fato:
            self._executar_aprendizado(fato)
            return

        ensinamento = extrair_ensinamento(texto)
        if ensinamento:
            self._executar_ensinar(ensinamento)
            return

        criacao_login = extrair_criacao_login(texto)
        if criacao_login:
            self._executar_criar_login(criacao_login)
            return

        if _eh_pergunta_status_servidor_remoto(texto):
            self._executar_status_servidor_remoto()
            return
        if _eh_pedido_de_reiniciar_servidor_remoto(texto):
            self._executar_reiniciar_servidor_remoto()
            return
        if _eh_pedido_de_fechar_servidor_remoto(texto):
            self._executar_fechar_servidor_remoto()
            return
        if _eh_pedido_de_abrir_servidor_remoto(texto):
            self._executar_abrir_servidor_remoto()
            return

        if eh_pedido_de_download(texto):
            self._executar_download(texto)
            return

        if eh_pedido_de_galeria(texto):
            self._executar_galeria(texto)
            return

        if tarefas_chat.eh_pedido_de_gerenciar_tarefa(texto):
            self._executar_gerenciar_tarefa(texto)
            return

        # Tarefa por EVENTO checada ANTES do lembrete comum, mesmo motivo
        # da versão em thread acima: "amanhã quando eu chegar em casa,
        # lembre de X" também bate no lembrete comum se checado primeiro.
        if eh_pedido_de_criar_task_evento(texto):
            self._executar_criar_task_evento(texto)
            return

        if eh_pedido_de_lembrete_diario(texto):
            self._executar_lembrete_diario(texto)
            return

        if eh_pedido_de_lembrete(texto):
            self._executar_lembrete(texto)
            return

        if eh_pedido_de_listar_lembretes(texto):
            self._executar_listar_lembretes()
            return

        if eh_pedido_de_registrar_gasto(texto):
            self._executar_registrar_gasto(texto)
            return

        if eh_pedido_de_resumo_financeiro(texto):
            self._executar_resumo_financeiro(texto)
            return

        if eh_pedido_de_marcar_assistido(texto):
            self._executar_marcar_assistido(texto)
            return
        if eh_pedido_de_ultimo_assistido(texto):
            self._executar_ultimo_assistido()
            return
        if eh_pedido_de_proximo_assistir(texto):
            self._executar_proximo_assistir()
            return
        if eh_pedido_de_quantos_faltam(texto):
            self._executar_quantos_faltam()
            return
        if eh_pedido_de_proximo_compromisso(texto):
            self._executar_proximo_compromisso()
            return
        if eh_pedido_de_compromisso_em_dia(texto):
            self._executar_compromisso_em_dia(texto)
            return
        if eh_pedido_de_agenda_hoje(texto):
            self._executar_agenda_hoje()
            return

        if eh_pedido_de_criar_task(texto):
            self._executar_criar_task(texto)
            return
        if eh_pedido_de_listar_tasks(texto):
            self._executar_listar_tasks()
            return
        if eh_pedido_de_cancelar_task(texto):
            self._executar_cancelar_task(texto)
            return
        if eh_pedido_de_evento_usuario(texto):
            self._executar_evento_usuario(texto)
            return

        if eh_pedido_de_adicionar_tarefa(texto):
            self._executar_adicionar_tarefa(texto)
            return
        if eh_pedido_de_concluir_tarefa(texto):
            self._executar_concluir_tarefa(texto)
            return
        if eh_pedido_de_listar_tarefas(texto):
            self._executar_listar_tarefas()
            return
        if eh_pedido_de_previsao_tempo(texto):
            self._executar_previsao_tempo()
            return
        if _eh_assunto_onibus(texto):
            self._executar_onibus(texto)
            return

        if eh_pergunta_sobre_downloads(texto):
            self._executar_pergunta_downloads(texto)
            return

        if eh_pergunta_sobre_movimento(texto):
            self._executar_pergunta_sensor(texto)
            return

        if eh_pedido_de_armar_alarme(texto):
            self._executar_armar_alarme(texto)
            return
        if eh_pedido_de_desarmar_alarme(texto):
            self._executar_desarmar_alarme(texto)
            return
        if eh_pergunta_sobre_historico_alarme(texto):
            self._executar_historico_alarme(texto)
            return

        if eh_pedido_de_resolver_matematica(texto):
            self._executar_problema_matematica(texto)
            return

        if eh_pedido_spotify(texto):
            self._executar_spotify(texto)
            return

        if eh_pergunta_sobre_dados(texto):
            self._executar_pergunta_dados(texto)
            return

        if eh_pedido_de_estacao_casa(texto):
            self._executar_estacao_casa(texto)
            return

        if eh_pedido_de_rota(texto):
            self._executar_rota(texto)
            return

        if (
            eh_pedido_de_tarefa(texto)
            or reference_resolver.detectar_pedido_abrir_referencia(texto)
            or eh_pedido_de_sala_futuro(texto)
        ):
            self._executar_tarefa(texto)
            return

        if _eh_pedido_de_camera(texto):
            self._executar_abrir_camera()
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
            # bloco_arquitetura só entra quando a pergunta é sobre o próprio
            # Sofos — incluir sempre pesava tokens extras em toda mensagem
            # (mesmo um "bom dia"), latência real na CPU. Pergunta sobre
            # downloads passados nem chega aqui — ver Caso 2e mais acima
            # (resolvida direto do banco, sem passar pelo modelo).
            arquitetura = f"\n\n{bloco_arquitetura()}" if eh_pergunta_sobre_si(pergunta) else ""
            # Busca leve (sem modelo, só FTS local) por conhecimento que
            # você já ensinou (ensinar_conhecimento) e seja relevante pra
            # essa pergunta — se achar, o modelo narra com naturalidade
            # (diferente de dado/download, aqui o objetivo é conversar
            # sobre o assunto, não repetir um número exato). Usa também as
            # últimas mensagens da conversa, não só a pergunta isolada:
            # "por quem foi fundada" sozinho não tem palavra-chave nenhuma
            # (nem "Nintendo") — só funciona porque herda o assunto do
            # turno anterior.
            texto_p_busca = " ".join(
                m["content"] for m in self._historico_conversa[-2:]
            ) + " " + pergunta
            try:
                conhecimento = buscar_conhecimento_relevante(texto_p_busca)
            except Exception:
                conhecimento = None
            bloco_conhecimento = (
                "\n\nVocê já estudou/aprendeu isso antes — use com "
                "naturalidade na resposta, como conhecimento seu, sem "
                "citar que veio de uma busca:\n\n" + conhecimento
                if conhecimento
                else ""
            )
            mensagens = [
                {
                    "role": "system",
                    "content": (
                        f"{IDENTITY_PROMPT_WIDGET}\n\n{bloco_data_hora()}\n\n"
                        f"{bloco_aprendizados()}{arquitetura}{bloco_conhecimento}"
                    ),
                },
                *self._historico_conversa[-HISTORICO_CONVERSA_LIMITE:],
                {"role": "user", "content": pergunta},
            ]
            # Com GROQ_API_KEY configurada (config.py), esse passo final
            # (nenhum Caso de regex acima bateu) roda num modelo maior via
            # Groq, com ferramentas ativas — resolve pedidos como "Sofos,
            # conecta o Spotify" que não batem em regex nenhum e antes só
            # viravam conversa (o Ollama local aqui nunca teve tools=, por
            # latência). Sem a chave, ou se a Groq falhar, cai pro Ollama
            # local de sempre, sem ferramentas — mesmo comportamento de
            # antes. Ver groq_client.py pro raciocínio completo.
            texto = None
            if GROQ_API_KEY:
                try:
                    texto = groq_client.responder_com_ferramentas(mensagens)
                except permissions.PrecisaConfirmacao as exc:
                    texto = exc.mensagem  # a pergunta "Confirma?" é a resposta
                except Exception as e:
                    print(f"[GROQ] falhou, caindo pro Ollama local: {e}")
            if texto is None:
                resposta = cliente.chat(
                    model=MODELO_TEXTO,
                    messages=mensagens,
                )
                texto = resposta["message"]["content"]
            self._historico_conversa.append({"role": "user", "content": pergunta})
            self._historico_conversa.append({"role": "assistant", "content": texto})
            # Guarda mais do que manda pro modelo (HISTORICO_CONVERSA_LIMITE),
            # só pra não crescer sem limite numa sessão longa.
            self._historico_conversa = self._historico_conversa[-(HISTORICO_CONVERSA_LIMITE * 2):]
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
            if vision.GROQ_ATIVO:
                # Visão em nuvem já responde em português, sem tradução.
                resposta_pt = vision.perguntar_sobre_tela(
                    "Descreva em português do Brasil, de forma curta e natural, o que está na "
                    "tela: quais programas estão abertos e qual é o conteúdo principal."
                )
                self._mostrar("normal", f"Sofos (visão): {resposta_pt}\n\n")
                self._atualizar_status("Pronto.")
                if VOZ_ATIVADA:
                    import voz
                    voz.falar(resposta_pt)
                return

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
            # Permission Manager (computer.mouse = CONFIRMAR): só tira o print
            # e clica depois do "sim" — nada da tela vai pra nuvem antes.
            try:
                resultado = permissions.executar(
                    "computer.mouse", f"clicar em '{alvo}' na tela",
                    lambda: clique.clicar_em(alvo),
                )
            except permissions.PrecisaConfirmacao as exc:
                self._mostrar("aviso", f"Sofos: {exc.mensagem}\n\n")
                self._atualizar_status("Aguardando confirmação...")
                if VOZ_ATIVADA:
                    import voz
                    voz.falar(f"Quer que eu clique em {alvo} na tela?")
                return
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

    def _executar_abrir_camera(self):
        """Abre o Yoosee e mostra a câmera da garagem ao vivo (ver
        clique.abrir_camera — usa geometria da janela, não visão)."""
        self._atualizar_status("Abrindo câmera...")
        self._desabilitar_botoes()

        try:
            resultado = clique.abrir_camera()
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")

            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)

        except Exception as e:
            self._mostrar("erro", f"Erro ao abrir câmera: {e}\n\n")
            self._atualizar_status("Erro ao abrir câmera.")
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

    def _executar_ensinar(self, ensinamento: tuple[str, str]):
        """Conhecimento geral ("aprende sobre X que Y") — grava direto na
        base de busca (knowledge.py), sem passar por nenhum modelo, sem
        risco de sair distorcido. Não precisa de confirmação de commit
        (não é um arquivo versionado, é o banco)."""
        topico, conteudo = ensinamento
        self._atualizar_status("Aprendendo...")
        self._desabilitar_botoes()
        try:
            resultado = ensinar_conhecimento(topico, conteudo)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao aprender: {e}\n\n")
            self._atualizar_status("Erro ao aprender.")
        finally:
            self._habilitar_botoes()

    def _executar_criar_login(self, criacao_login: tuple[str, str]):
        """'cria o login de X: <dados>' — grava direto em logins/X.txt
        (tarefas.py), sem passar por modelo: RA/Dígito/Senha não pode sair
        parafraseado. Nunca sobrescreve login que já existe."""
        nome, conteudo = criacao_login
        self._atualizar_status("Criando login...")
        self._desabilitar_botoes()
        try:
            resultado = criar_login(nome, conteudo)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao criar login: {e}\n\n")
            self._atualizar_status("Erro ao criar login.")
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

    def _executar_abrir_servidor_remoto(self):
        """Abre o INICIAR_SERVIDOR.bat (sem passar por nenhum modelo — é
        regex determinística) e espera confirmar que subiu."""
        self._atualizar_status("Abrindo servidor remoto...")
        self._desabilitar_botoes()
        try:
            resultado = abrir_servidor_remoto()
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao abrir servidor: {e}\n\n")
            self._atualizar_status("Erro ao abrir servidor.")
        finally:
            self._habilitar_botoes()

    def _executar_fechar_servidor_remoto(self):
        self._atualizar_status("Fechando servidor remoto...")
        self._desabilitar_botoes()
        try:
            resultado = fechar_servidor_remoto()
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao fechar servidor: {e}\n\n")
            self._atualizar_status("Erro ao fechar servidor.")
        finally:
            self._habilitar_botoes()

    def _executar_reiniciar_servidor_remoto(self):
        """Um comando só ("reinicia o servidor") em vez de precisar pedir
        fechar e depois abrir separado — ver reiniciar_servidor_remoto()."""
        self._atualizar_status("Reiniciando servidor remoto...")
        self._desabilitar_botoes()
        try:
            resultado = reiniciar_servidor_remoto()
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao reiniciar servidor: {e}\n\n")
            self._atualizar_status("Erro ao reiniciar servidor.")
        finally:
            self._habilitar_botoes()

    def _executar_status_servidor_remoto(self):
        self._atualizar_status("Checando servidor remoto...")
        self._desabilitar_botoes()
        try:
            resultado = status_servidor_remoto()
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao checar servidor: {e}\n\n")
            self._atualizar_status("Erro ao checar servidor.")
        finally:
            self._habilitar_botoes()

    def _executar_tarefa(self, texto: str):
        """Resolve um pedido de arquivo/script/site com o modelo rápido e
        mostra o resultado direto — sem passar pelo modelo grande de novo,
        pra manter a resposta rápida (o resultado da ferramenta já é a
        resposta, não precisa de narração extra)."""
        self._atualizar_status("Executando tarefa...")
        self._desabilitar_botoes()

        # Sala do Futuro/Expansão é o único caso onde o progresso passo a
        # passo (curso a curso) é narrado em voz alta em tempo real — nas
        # outras tarefas (arquivo, script, site) só o resultado final fala,
        # senão toda etapa intermediária ("Listando pasta...", "Lendo
        # arquivo...") ficaria narrada à toa.
        eh_sala_futuro = bool(SALA_FUTURO_PATTERN.search(texto))

        def status_e_conversa(msg: str):
            self._atualizar_status(msg)
            self._mostrar("sistema", f"  → {msg}\n")
            if eh_sala_futuro and VOZ_ATIVADA and _eh_marco_falavel_sala_futuro(msg):
                import voz
                voz.falar(_texto_falado_sala_futuro(msg))

        try:
            cliente = ollama.Client(host=OLLAMA_HOST)
            resultados = _resolver_tarefa(
                texto, cliente, status_e_conversa,
                on_concluido_sala_futuro=self._anunciar_resultado_sala_futuro,
            )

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

        except permissions.PrecisaConfirmacao as exc:
            # Confirmation UX determinístico: mostra a mensagem exata que
            # ficou pendente no Permission Manager, sem passar por
            # nenhuma narração — o "sim"/"não" da próxima mensagem
            # confirma ESSA ação específica (ver Caso 1c em
            # _processar_texto/_processar_texto_interno).
            self._mostrar("aviso", f"Sofos: {exc.mensagem}\n\n")
            self._atualizar_status("Aguardando confirmação...")
        except Exception as e:
            self._mostrar("erro", f"Erro na tarefa: {e}\n\n")
            self._atualizar_status("Erro ao executar tarefa.")
        finally:
            self._habilitar_botoes()

    def _anunciar_resultado_sala_futuro(self, resultado: str):
        """Chamado pela thread própria que tarefas.resolver_sala_futuro
        cria pra rodar a verificação (ver lá), minutos depois de
        _executar_tarefa já ter retornado — é o resultado REAL
        ("verifiquei e processei N atividade(s)...") de um pedido de
        verificação que rodou em paralelo sem travar o chat. Várias podem
        chamar isso ao mesmo tempo (uma por pessoa verificada em
        paralelo — pedido do Pedro, não fila mais). Não mexe em
        _desabilitar_botoes/_habilitar_botoes: o chat nunca ficou
        bloqueado esperando isso, então não há nada pra reabilitar aqui —
        só mostra e fala o resultado assim que ele chega."""
        self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
        self._atualizar_status("Pronto.")
        if VOZ_ATIVADA:
            import voz
            voz.falar(resultado)

    def _executar_download(self, texto: str):
        """Baixa um vídeo (Instagram, YouTube, TikTok...) por URL via
        yt-dlp — determinístico, sem passar pelo Ollama (ver downloads.py).
        Pode levar até alguns minutos, então roda sempre em thread."""
        self._atualizar_status("Baixando vídeo...")
        self._desabilitar_botoes()

        def status_e_conversa(msg: str):
            self._atualizar_status(msg)
            self._mostrar("sistema", f"  → {msg}\n")

        try:
            resultado = resolver_download(texto, status_e_conversa)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao baixar vídeo: {e}\n\n")
            self._atualizar_status("Erro ao baixar vídeo.")
        finally:
            self._habilitar_botoes()

    def _executar_lembrete(self, texto: str):
        """Cria um lembrete com horário — determinístico, sem passar pelo
        Ollama (ver lembretes.py). Rápido (só grava no banco), mas ainda
        assim roda em thread pra seguir o mesmo padrão dos outros casos."""
        self._desabilitar_botoes()
        try:
            resultado = resolver_lembrete(texto)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao criar lembrete: {e}\n\n")
            self._atualizar_status("Erro ao criar lembrete.")
        finally:
            self._habilitar_botoes()

    def _executar_listar_lembretes(self):
        """"Ver meus lembretes" — direto do banco (ver lembretes.py),
        mesmo motivo de eh_pergunta_sobre_downloads: sem isso o Ollama
        inventa uma resposta sem checar de verdade."""
        self._desabilitar_botoes()
        try:
            resultado = resolver_listar_lembretes()
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao listar lembretes: {e}\n\n")
            self._atualizar_status("Erro ao listar lembretes.")
        finally:
            self._habilitar_botoes()

    def _executar_registrar_gasto(self, texto: str):
        """Registra um gasto direto no Firestore do Nexo (ver financas.py)
        — determinístico (regex de valor/categoria/forma de pagamento),
        sem passar pelo Ollama pelo mesmo motivo de lembretes/downloads."""
        self._desabilitar_botoes()
        try:
            resultado = resolver_registrar_gasto(texto)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao registrar gasto: {e}\n\n")
            self._atualizar_status("Erro ao registrar gasto.")
        finally:
            self._habilitar_botoes()

    def _executar_resumo_financeiro(self, texto: str):
        """Consulta de saldo/gasto do Nexo (ver financas.py) — direto do
        Firestore, sem Ollama."""
        self._desabilitar_botoes()
        try:
            resultado = resolver_resumo_financeiro(texto)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao consultar finanças: {e}\n\n")
            self._atualizar_status("Erro ao consultar finanças.")
        finally:
            self._habilitar_botoes()

    def _executar_ultimo_assistido(self):
        """Último filme/série assistido no Doomsday (ver vingadores.py)."""
        self._desabilitar_botoes()
        try:
            resultado = ultimo_assistido()
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao consultar Doomsday: {e}\n\n")
            self._atualizar_status("Erro ao consultar Doomsday.")
        finally:
            self._habilitar_botoes()

    def _executar_proximo_assistir(self):
        self._desabilitar_botoes()
        try:
            resultado = proximo_a_assistir()
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao consultar Doomsday: {e}\n\n")
            self._atualizar_status("Erro ao consultar Doomsday.")
        finally:
            self._habilitar_botoes()

    def _executar_quantos_faltam(self):
        self._desabilitar_botoes()
        try:
            resultado = quantos_faltam()
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao consultar Doomsday: {e}\n\n")
            self._atualizar_status("Erro ao consultar Doomsday.")
        finally:
            self._habilitar_botoes()

    def _executar_agenda_hoje(self):
        """Compromissos de hoje (pessoal + trabalho, ver agenda.py)."""
        self._desabilitar_botoes()
        try:
            resultado = resolver_agenda_hoje()
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao consultar a agenda: {e}\n\n")
            self._atualizar_status("Erro ao consultar a agenda.")
        finally:
            self._habilitar_botoes()

    def _executar_proximo_compromisso(self):
        """Só o próximo evento que ainda não passou (ver agenda.py) —
        diferente de _executar_agenda_hoje, que lista o dia inteiro."""
        self._desabilitar_botoes()
        try:
            resultado = resolver_proximo_compromisso()
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao consultar a agenda: {e}\n\n")
            self._atualizar_status("Erro ao consultar a agenda.")
        finally:
            self._habilitar_botoes()

    def _executar_compromisso_em_dia(self, texto: str):
        """Compromisso de um dia específico ("que horas é meu compromisso
        segunda", ver agenda.py) — não só hoje."""
        self._desabilitar_botoes()
        try:
            resultado = resolver_compromisso_em_dia(texto)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao consultar a agenda: {e}\n\n")
            self._atualizar_status("Erro ao consultar a agenda.")
        finally:
            self._habilitar_botoes()

    def _executar_adicionar_tarefa(self, texto: str):
        self._desabilitar_botoes()
        try:
            resultado = resolver_adicionar_tarefa(texto)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao adicionar na lista: {e}\n\n")
            self._atualizar_status("Erro ao adicionar na lista.")
        finally:
            self._habilitar_botoes()

    def _executar_concluir_tarefa(self, texto: str):
        self._desabilitar_botoes()
        try:
            resultado = resolver_concluir_tarefa(texto)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao tirar da lista: {e}\n\n")
            self._atualizar_status("Erro ao tirar da lista.")
        finally:
            self._habilitar_botoes()

    def _executar_gerenciar_tarefa(self, texto: str):
        self._desabilitar_botoes()
        try:
            try:
                resultado = tarefas_chat.resolver_pedido(texto)
            except permissions.PrecisaConfirmacao as exc:
                resultado = exc.mensagem
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao mexer na tarefa: {e}\n\n")
            self._atualizar_status("Erro na tarefa.")
        finally:
            self._habilitar_botoes()

    def _executar_listar_tarefas(self):
        self._desabilitar_botoes()
        try:
            resultado = resolver_listar_tarefas()
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao listar tarefas: {e}\n\n")
            self._atualizar_status("Erro ao listar tarefas.")
        finally:
            self._habilitar_botoes()

    def _executar_previsao_tempo(self):
        self._desabilitar_botoes()
        try:
            resultado = resolver_previsao_tempo()
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao consultar o tempo: {e}\n\n")
            self._atualizar_status("Erro ao consultar o tempo.")
        finally:
            self._habilitar_botoes()

    def _executar_onibus(self, texto: str):
        """O widget fica no PC de casa, então usa a localização de casa
        (SOFOS_CASA_LAT/LON) — ver onibus.responder_pergunta."""
        self._desabilitar_botoes()
        self._atualizar_status("Vendo o ônibus...")
        try:
            resultado = (
                onibus_aviso.cancelar(texto)
                or onibus_aviso.criar(texto, None, None, notificar=self._notificar_onibus)
                or onibus.responder_pergunta(texto)
            )
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                # Sem resumo: o modelo cortava o "pela tabela" e poderia
                # trocar os minutos.
                voz.falar(resultado, resumir=False)
        except Exception as e:
            self._mostrar("erro", f"Erro ao ver o ônibus: {e}\n\n")
            self._atualizar_status("Erro ao ver o ônibus.")
        finally:
            self._habilitar_botoes()

    def _executar_lugares(self, texto: str):
        self._desabilitar_botoes()
        try:
            resultado = lugares.responder(texto)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado, resumir=False)
        except Exception as e:
            self._mostrar("erro", f"Erro no lembrete de lugar: {e}\n\n")
            self._atualizar_status("Erro no lembrete de lugar.")
        finally:
            self._habilitar_botoes()

    def _notificar_onibus(self, titulo: str, texto: str):
        """Aviso de ônibus pedido pelo widget (onibus_aviso.py) — chega da
        thread que acompanha o ônibus: mostra, fala e acende o "!" da
        capivara."""
        self._mostrar("aviso", f"Sofos: {texto}\n\n")
        self.estado.definir_se_livre(Estado.ALERT)
        if VOZ_ATIVADA:
            import voz
            voz.falar(texto, resumir=False)

    def _executar_criar_task(self, texto: str):
        self._desabilitar_botoes()
        try:
            resultado = resolver_criar_task(texto, source="widget")
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao criar tarefa: {e}\n\n")
            self._atualizar_status("Erro ao criar tarefa.")
        finally:
            self._habilitar_botoes()

    def _executar_listar_tasks(self):
        self._desabilitar_botoes()
        try:
            resultado = resolver_listar_tasks()
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao listar tarefas agendadas: {e}\n\n")
            self._atualizar_status("Erro ao listar tarefas agendadas.")
        finally:
            self._habilitar_botoes()

    def _executar_cancelar_task(self, texto: str):
        self._desabilitar_botoes()
        try:
            resultado = resolver_cancelar_task(texto)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao cancelar tarefa: {e}\n\n")
            self._atualizar_status("Erro ao cancelar tarefa.")
        finally:
            self._habilitar_botoes()

    def _executar_lembrete_diario(self, texto: str):
        self._desabilitar_botoes()
        try:
            resultado = resolver_lembrete_diario(texto, source="widget")
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao criar lembrete diário: {e}\n\n")
            self._atualizar_status("Erro ao criar lembrete diário.")
        finally:
            self._habilitar_botoes()

    def _executar_criar_task_evento(self, texto: str):
        self._desabilitar_botoes()
        try:
            resultado = resolver_criar_task_evento(texto, source="widget")
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao criar tarefa por evento: {e}\n\n")
            self._atualizar_status("Erro ao criar tarefa por evento.")
        finally:
            self._habilitar_botoes()

    def _executar_evento_usuario(self, texto: str):
        """"Cheguei"/"saí de X" — resolver_evento_usuario devolve None
        quando não há nenhuma tarefa esperando esse evento; nesse caso não
        mostra nada de tarefa (só o "cheguei" seguiu seu fluxo normal de
        chat antes disso, se existir).

        "Cheguei" também desarma o alarme de saída (alarme.py) como
        efeito colateral silencioso — sem frase própria, pra não duplicar
        o "cheguei" num regex separado nem competir com este dispatch;
        quem já avisou "cheguei" não precisa de confirmação extra de que
        o alarme parou."""
        evento = interpretar_evento_usuario(texto)
        if evento is not None and evento[0] == "chegada":
            desarmar_alarme_saida()
        self._desabilitar_botoes()
        try:
            resultado = resolver_evento_usuario(texto)
            if resultado:
                self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
                self._atualizar_status("Pronto.")
                if VOZ_ATIVADA:
                    import voz
                    voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao checar tarefas por evento: {e}\n\n")
            self._atualizar_status("Erro ao checar tarefas por evento.")
        finally:
            self._habilitar_botoes()

    def _executar_marcar_assistido(self, texto: str):
        self._desabilitar_botoes()
        try:
            titulo = extrair_titulo_para_marcar(texto)
            numero_ep = extrair_numero_episodio(texto)
            if numero_ep is not None:
                resultado = marcar_episodio_assistido(titulo, numero_ep)
            else:
                resultado = marcar_assistido(titulo)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao marcar como assistido: {e}\n\n")
            self._atualizar_status("Erro ao marcar como assistido.")
        finally:
            self._habilitar_botoes()

    def _executar_galeria(self, texto: str):
        """Baixa uma galeria/fotos (Instagram, X, Pixiv...) por URL via
        gallery-dl — determinístico, sem passar pelo Ollama (ver
        galeria.py). Mesmo formato de _executar_download."""
        self._atualizar_status("Baixando galeria...")
        self._desabilitar_botoes()

        def status_e_conversa(msg: str):
            self._atualizar_status(msg)
            self._mostrar("sistema", f"  → {msg}\n")

        try:
            resultado = resolver_galeria(texto, status_e_conversa)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao baixar galeria: {e}\n\n")
            self._atualizar_status("Erro ao baixar galeria.")
        finally:
            self._habilitar_botoes()

    def _executar_pergunta_downloads(self, texto: str):
        """Responde "onde baixou"/"cadê" direto do banco (historico.py) —
        determinístico, sem passar pelo Ollama. Testado: um bloco de
        contexto sozinho não bastou, o modelo inventava detalhes por cima."""
        self._atualizar_status("Consultando downloads...")
        self._desabilitar_botoes()
        try:
            resultado = resolver_pergunta_downloads(texto, abrir=True)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao consultar downloads: {e}\n\n")
            self._atualizar_status("Erro.")
        finally:
            self._habilitar_botoes()

    def _executar_pergunta_sensor(self, texto: str):
        """Responde sobre o sensor de movimento (Arduino) direto do estado
        em memória (arduino.py) — determinístico, sem passar pelo Ollama
        (mesmo motivo do historico.py: estado de sensor em tempo real não
        pode virar algo que o modelo "lembra" de contexto)."""
        self._atualizar_status("Consultando sensor...")
        self._desabilitar_botoes()
        try:
            resultado = resolver_pergunta_sensor(texto)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao consultar o sensor: {e}\n\n")
            self._atualizar_status("Erro.")
        finally:
            self._habilitar_botoes()

    def _executar_armar_alarme(self, texto: str):
        """"Estou saindo"/"ativa o alarme" (alarme.py) — arma o alarme de
        movimento, determinístico, sem passar pelo Ollama."""
        self._atualizar_status("Armando alarme...")
        self._desabilitar_botoes()
        try:
            resultado = resolver_armar_alarme(texto)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao armar o alarme: {e}\n\n")
            self._atualizar_status("Erro.")
        finally:
            self._habilitar_botoes()

    def _executar_desarmar_alarme(self, texto: str):
        """"Desativa o alarme" (alarme.py) — desarme explícito, pedido
        direto pelo usuário (diferente de "cheguei", que desarma sozinho
        como efeito colateral em _executar_evento_usuario)."""
        self._atualizar_status("Desarmando alarme...")
        self._desabilitar_botoes()
        try:
            resultado = resolver_desarmar_alarme(texto)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao desarmar o alarme: {e}\n\n")
            self._atualizar_status("Erro.")
        finally:
            self._habilitar_botoes()

    def _executar_historico_alarme(self, texto: str):
        """"O que o alarme pegou hoje" (alarme.py) — histórico de disparos
        direto do banco, determinístico, sem passar pelo Ollama."""
        self._atualizar_status("Consultando histórico do alarme...")
        self._desabilitar_botoes()
        try:
            resultado = resolver_historico_alarme(texto)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao consultar o histórico do alarme: {e}\n\n")
            self._atualizar_status("Erro.")
        finally:
            self._habilitar_botoes()

    def _executar_problema_matematica(self, texto: str):
        """"Resolve essa conta/continha" (matematica.py) — tira uma foto da
        câmera do quarto, o modelo de visão só transcreve a expressão, e o
        cálculo de verdade roda em código puro (nunca confia na conta que
        o modelo de visão "faz" sozinho)."""
        self._atualizar_status("Lendo o problema na câmera...")
        self._desabilitar_botoes()
        try:
            resultado = resolver_pedido_matematica(texto)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao resolver o problema: {e}\n\n")
            self._atualizar_status("Erro.")
        finally:
            self._habilitar_botoes()

    def _executar_spotify(self, texto: str):
        """Comandos de Spotify (spotify.py) — conectar/desconectar,
        adicionar/remover música de playlist, música atual, dispositivos,
        tocar em um dispositivo. resolver_pedido_spotify já decide sozinha
        qual ação bate com o texto (regex fast-path, ver spotify.py)."""
        self._atualizar_status("Falando com o Spotify...")
        self._desabilitar_botoes()
        try:
            resultado = resolver_pedido_spotify(texto)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if _SPOTIFY_COMECOU_A_TOCAR.match(resultado):
                self.estado.definir(Estado.EXCITED)  # capivara animada
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao falar com o Spotify: {e}\n\n")
            self._atualizar_status("Erro.")
        finally:
            self._habilitar_botoes()

    def _executar_pergunta_dados(self, texto: str):
        """Pergunta analítica sobre os dados do Sofos ("quantas mensagens
        eu mandei") — banco.py traduz pra SQL (modelo grande, mais
        confiável nisso que o pequeno) e roda direto, sem o Ollama narrar
        o número (mesma lição do caso de downloads acima)."""
        self._atualizar_status("Consultando banco...")
        self._desabilitar_botoes()
        try:
            resultado = resolver_pergunta_dados(texto)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                # Só fala o resultado, não a linha "SQL: ..." — ler uma
                # query em voz alta não ajuda ninguém.
                falado = resultado.split("\n\n", 1)[-1] if resultado else resultado
                voz.falar(falado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao consultar o banco: {e}\n\n")
            self._atualizar_status("Erro.")
        finally:
            self._habilitar_botoes()

    def _executar_rota(self, texto: str):
        """Rota de metrô/CPTM ("caminho de X até Y") — cálculo 100% em
        código (grafo real, transporte.py), nunca narrado pelo Ollama:
        caminho errado aqui te atrasa de verdade."""
        self._atualizar_status("Calculando rota...")
        self._desabilitar_botoes()
        try:
            resultado = resolver_pedido_de_rota(texto)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao calcular rota: {e}\n\n")
            self._atualizar_status("Erro.")
        finally:
            self._habilitar_botoes()

    def _executar_estacao_casa(self, texto: str):
        """'minhas estações de casa são X e Y' — grava direto (regex
        determinística), sem passar por modelo, vira a origem padrão de
        'quero ir para X' sem precisar dizer de onde está saindo."""
        self._atualizar_status("Guardando...")
        self._desabilitar_botoes()
        try:
            resultado = resolver_pedido_de_estacao_casa(texto)
            self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
            self._atualizar_status("Pronto.")
            if VOZ_ATIVADA:
                import voz
                voz.falar(resultado)
        except Exception as e:
            self._mostrar("erro", f"Erro ao guardar estação de casa: {e}\n\n")
            self._atualizar_status("Erro.")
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

    def _confirmar_acao_pendente(self):
        """Roda a ação que estava esperando 'sim' do Permission Manager
        (ver permissions.py) — ex: mandar um e-mail que o modelo pediu."""
        self._atualizar_status("Executando...")
        resultado = permissions.confirmar_pendente()
        self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
        self._atualizar_status("Pronto.")

    def _tratar_resposta_pendencia_rotina(self, texto: str) -> bool:
        """Resolve uma resposta a uma pendência de rotina em aberto
        (rotina.py) — "não fui", "meu pai me buscou", "sim"... Devolve
        True se a mensagem foi consumida (já mostrou/falou a resposta,
        quem chamou deve retornar sem despachar mais nada), False se não
        era resposta a nada (segue o despacho normal, texto intocado)."""
        try:
            if not rotina.eh_resposta_a_pendencia(texto):
                return False
            resultado = rotina.processar_resposta_pendencia(texto)
        except Exception:
            return False
        if not resultado:
            return False
        self._mostrar("sucesso", f"Sofos: {resultado}\n\n")
        self._atualizar_status("Pronto.")
        if VOZ_ATIVADA:
            import voz
            voz.falar(resultado)
        return True

    # ── Utilitários ────────────────────────────────────────

    def _observar_chat_mobile(self):
        """Roda em background a partir do __init__: fica de olho na tabela
        `messages` do banco esperando conversa que chegou pelo /mobile.
        Só o app.py grava nessa tabela (o widget nunca salva a própria
        conversa nela), então qualquer mensagem nova ali veio do celular —
        e cai aqui via _mostrar, que já espelha no console e na janela."""
        init_db()
        try:
            vistas = len(get_all_messages())
        except Exception:
            vistas = 0
        while True:
            time.sleep(MOBILE_POLL_INTERVAL)
            try:
                mensagens = get_all_messages()
            except Exception:
                continue
            primeira, novas = vistas, mensagens[vistas:]
            vistas = len(mensagens)
            if novas:
                self.estado.definir_se_livre(Estado.MOBILE)  # capivara do tablet
            for i, msg in enumerate(novas, primeira):
                texto = msg["content"]
                if msg["role"] == "user":
                    self._mostrar("destaque", f"Você (mobile): {texto}\n")
                elif presenca.eh_aviso(texto, mensagens[i - 1]["role"] if i else None):
                    presenca.entregar(texto, lambda t=texto: self._entregar_aviso(t))
                else:
                    self._mostrar("normal", f"Sofos (mobile): {texto}\n\n")

    def _entregar_aviso(self, texto: str):
        self._mostrar("normal", f"Sofos (mobile): {texto}\n\n")
        self._talvez_falar_aviso(texto)

    def _talvez_falar_aviso(self, texto: str):
        """Aviso de WhatsApp (whatsapp/index.js) ou de lugar (lugares.py)
        gravado pelo servidor: além de mostrar, fala."""
        if not texto.startswith(("💬", "📍")):
            return
        self.estado.definir_se_livre(Estado.ALERT)
        if VOZ_ATIVADA:
            import voz
            voz.falar(texto.lstrip("💬📍 ").replace("WhatsApp\n\n", ""), resumir=False)

    def _checar_lembretes(self):
        """Roda em background a partir do __init__: a cada
        LEMBRETE_POLL_INTERVAL segundos, confere se algum lembrete venceu e
        dispara o toast do Windows pra cada um (ver
        lembretes.lembretes_checar_e_notificar — quem risca do banco pra
        não notificar de novo é ela, aqui só chama). Push, contas fixas,
        agenda, tarefas agendadas e rotina rodam no relógio do servidor
        sempre ligado (relogio.py), pra não dependerem do PC ligado."""
        while True:
            time.sleep(LEMBRETE_POLL_INTERVAL)
            try:
                if lembretes_checar_e_notificar(presenca.entregar):
                    self.estado.definir_se_livre(Estado.ALERT)  # capivara do "!"
            except Exception as e:
                self._print_console(f"[lembretes] erro ao checar: {e}")

    def _print_console(self, texto: str):
        """Espelha no console (PowerShell) o que aparece na janela — antes
        só a voz tinha isso (via os prints de voz.py), texto digitado ficava
        só na janela flutuante. try/except porque o console do Windows pode
        não ser UTF-8 (cp1252/cp437) e travar num emoji derrubaria o widget
        inteiro por causa de uma linha de log."""
        try:
            print(texto, end="" if texto.endswith("\n") else "\n")
        except UnicodeEncodeError:
            print(texto.encode("ascii", errors="replace").decode("ascii"), end="")

    def _bolha_de(self, texto: str) -> tuple[str, str] | None:
        """"Você: X" / "Você (voz): X" / "Sofos: X" -> ("you"/"sofos", X) —
        vira a bolha transitória perto do núcleo. Linhas sem esse prefixo
        (ex: "  → Executando list_files...", sub-status de tarefa) voltam
        None: só entram no histórico, não na bolha — bate com o pedido de
        não narrar passo a passo na tela principal."""
        corpo = texto.strip()
        if not corpo:
            return None
        m = _PREFIXO_VOCE.match(corpo)
        if m:
            return "you", corpo[m.end():].strip()
        m = _PREFIXO_SOFOS.match(corpo)
        if m:
            return "sofos", corpo[m.end():].strip()
        return None

    def _mostrar(self, estilo: str, texto: str):
        """Manda o texto pro histórico da página (sempre) e, se for uma
        fala real de VOCÊ/SOFOS (não um sub-status tipo "  → ..."), também
        pra bolha transitória perto do núcleo."""
        self._print_console(texto)
        self._js_call("sofosAddHistory", estilo, texto.strip("\n"))
        bolha = self._bolha_de(texto)
        if bolha:
            quem, corpo = bolha
            if corpo:
                self._js_call("sofosAddMessage", quem, corpo)
            if quem == "sofos" and _NAO_ENTENDI.search(corpo):
                self.estado.definir(Estado.CONFUSED)  # capivara da interrogação

    def _atualizar_status(self, texto: str):
        self._print_console(f"[status] {texto}")
        # Quem desenha (núcleo e mascote) observa o estado — ver
        # _ao_mudar_estado e estado_sofos.estado_do_status.
        self.estado.definir_por_status(texto)

    def _desabilitar_botoes(self):
        self._tarefa_em_andamento = True
        self._js_call("sofosSetBusy", True)

    def _habilitar_botoes(self):
        self._tarefa_em_andamento = False
        self._js_call("sofosSetBusy", False)


# ── Ponto de entrada ──────────────────────────────────────
# Mutex do Windows pra impedir duas janelas do widget ao mesmo tempo — foi
# exatamente isso que causou o "abriu duas vezes" (duas instâncias
# reagindo ao mesmo comando, cada uma abrindo o navegador). O handle
# precisa ficar vivo até o processo terminar, então fica como variável de
# módulo em vez de local — se sair de escopo, o Python libera o mutex.
_MUTEX_NAME = "SofosWidgetSingleInstance"
# Segunda instância sinaliza esse evento pra primeira reaparecer (ver
# JanelaFlutuante._esperar_pedido_de_mostrar) — com o widget minimizado e
# o mascote oculto, abrir o Sofos de novo é o jeito de trazê-lo de volta.
_EVENTO_MOSTRAR = "SofosWidgetMostrar"
_mutex_handle = None


def _ja_tem_instancia_rodando() -> bool:
    global _mutex_handle
    _mutex_handle = win32event.CreateMutex(None, False, _MUTEX_NAME)
    return win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS


def iniciar():
    _marcar_boot("imports")
    if _ja_tem_instancia_rodando():
        # Em vez de avisar "já está aberto", traz a janela que já roda pra
        # frente (pode estar minimizada no mascote, ou com o mascote oculto).
        try:
            evento = win32event.OpenEvent(win32event.EVENT_MODIFY_STATE, False, _EVENTO_MOSTRAR)
            win32event.SetEvent(evento)
        except Exception:
            win32api.MessageBox(0, "O Sofos já está aberto.", "Sofos", 0x40)  # MB_ICONINFORMATION
        return
    JanelaFlutuante().rodar()


if __name__ == "__main__":
    iniciar()
