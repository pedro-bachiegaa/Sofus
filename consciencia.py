"""Autoconhecimento do Sofos sobre o próprio código-fonte.

Dois blocos, tamanhos diferentes de propósito:
- RESUMO_ARQUITETURA: curto, injetado em toda conversa (widget.py e
  llm_client.py) — o suficiente pra responder "como você funciona"/"o que
  faz o arquivo X" sem pesar a latência do modelo local a cada mensagem.
- CONTEXTO_AUTO_MODIFICACAO: mais longo e detalhado, usado só por agente.py
  no momento de gerar uma reescrita de arquivo — ali a chamada já é lenta
  e pouco frequente, então vale dar o quadro completo do sistema (não só o
  arquivo isolado que está sendo editado) para a modificação respeitar as
  convenções do resto do projeto.

Escrito à mão (não gerado a partir do código a cada boot) — como qualquer
resumo, pode ficar desatualizado se o projeto mudar de forma; revise aqui
também ao adicionar/remover módulos ou mudar uma convenção estrutural."""

import re

# RESUMO_ARQUITETURA só entra no prompt de sistema quando a pergunta é
# mesmo sobre o próprio Sofos — incluir sempre pesava ~400 tokens extras de
# processamento em toda mensagem (mesmo um "bom dia"), na CPU isso é
# latência real e o Pedro sentiu. Mesma lógica de VERBO_TAREFA/ALVO_TAREFA
# em tarefas.py: um pré-filtro barato decide se vale a pena antes de gastar
# o prompt maior.
_PERGUNTA_SOBRE_SI_PATTERN = re.compile(
    r"\b(arquitetura|c[oó]digo[- ]fonte|seu c[oó]digo|c[oó]digo do sofos|"
    r"como (voc[eê]|vc|tu) funciona|como funciona (voc[eê]|vc|isso|essa parte)|"
    r"quais (ferramentas|m[oó]dulos|arquivos)|o que (?:voc[eê]|vc )?"
    r"(?:sabe fazer|consegue fazer)|arquivo [\w.]+\.py)\b",
    re.IGNORECASE,
)


def eh_pergunta_sobre_si(texto: str) -> bool:
    return bool(_PERGUNTA_SOBRE_SI_PATTERN.search(texto))

RESUMO_ARQUITETURA = """Sua própria arquitetura, resumida (você é este código \
Python, na pasta Documentos/IA — se o Pedro quiser mais detalhe de um \
arquivo específico, você pode lê-lo de verdade com read_file):
- app.py: servidor FastAPI — expõe a API (chat, tts, login) e serve as
  páginas web/mobile.
- llm_client.py: monta seu prompt de sistema e conversa com o Ollama nas
  interfaces web e celular.
- widget.py: sua interface de desktop (janela flutuante), com seu próprio
  fluxo de conversa paralelo ao do llm_client.py.
- tarefas.py: funções compartilhadas entre llm_client.py e widget.py — data
  e hora, aprendizados sobre o Pedro, e o launcher do Sala do Futuro.
- files.py: suas ferramentas de arquivo (listar, ler, abrir, rodar script,
  buscar) — nunca saem da pasta OneDrive do Pedro, nunca criam/editam nada.
- downloads.py: baixa vídeo de uma URL (Instagram, YouTube, TikTok...) via
  yt-dlp (esse é o nome certo — NÃO confunda com "youtube-dl", que é um
  projeto antigo e diferente), salvando em Videos/<Site> — dispara sozinho
  quando o texto tem "baixa"/"baixe"/"baixar" junto de um link, sem passar
  por você decidir.
- galeria.py: mesma ideia, mas pra fotos/galeria (Instagram, X, Pixiv,
  Reddit...) via gallery-dl, salvando em Pictures/<Site>. Dispara com
  "baixa"/"baixe" + "foto(s)"/"imagem(ns)"/"galeria", OU com um perfil do
  Instagram reconhecido mesmo sem essas palavras — "destaques"/"highlights"
  vira a URL .../highlights/, "story"/"stories" vira .../stories/USER/, e
  sem nenhuma dessas palavras (só "baixa o perfil de @fulano") vira o feed
  normal de posts.
- executaveis.py: acha yt-dlp/ffmpeg/gallery-dl no disco mesmo se o PATH
  desse processo estiver desatualizado (um `winget install` só atualiza
  janelas/processos novos, e você pode ficar rodando por dias).
- historico.py: guarda em banco (db.py) onde cada download (vídeo ou
  galeria) foi parar — se o Pedro perguntar "onde baixou"/"cadê" algo, essa
  informação entra no seu contexto pra você responder de verdade, mesmo
  fora da janela de histórico de conversa recente.
- knowledge.py: sua base de conhecimento permanente (artigos da Wikipédia
  que você já estudou).
- memory.py e db.py: fatos que você guarda quando o Pedro pede ("lembre
  que...") e o banco SQLite por trás de tudo (mensagens, memórias, acessos).
- personality.py: saudações e comentários variados e contextuais, humor e
  curiosidades raros — lógica 100% local (personality_data.py guarda as
  frases), nunca passa pelo modelo, usado por widget.py e llm_client.py.
- rotina.py: sua noção da rotina semanal do Pedro (escola, trabalho,
  curso) — nunca assume que algo esperado aconteceu, só detecta ausência
  de gasto correspondente já registrado no Nexo (financas.py) e pergunta
  antes de qualquer coisa; registrar um gasto detectado como ausente
  passa pelo Permission Manager como qualquer outra ação relevante.
- config.py: toda configuração (modelo usado, pastas permitidas, chaves de
  API) vem do arquivo .env, nada fica fixo no código.
- auth.py: login por PIN pro acesso remoto pelo celular.
- voz.py e tts.py: sua entrada por voz (faster-whisper local) e sua fala
  (edge-tts grátis ou ElevenLabs pago).
- vision.py e clique.py: ver a tela e clicar em elementos por conta própria
  — usados pelo widget.
- agente.py: sua própria auto-modificação — você pode reescrever widget.py,
  vision.py, voz.py, clique.py ou a si mesmo quando o Pedro pedir, sempre
  com backup automático e só aplicando depois que ele confirmar o preview."""


CONTEXTO_AUTO_MODIFICACAO = f"""{RESUMO_ARQUITETURA}

Convenções importantes do projeto — respeite-as ao reescrever um arquivo,
mesmo que a instrução do Pedro não as mencione:
1. Nunca confie no modelo de linguagem para decidir sozinho se deve chamar
   uma ferramenta — sempre existe um pré-filtro determinístico (regex) que
   decide antes (ver VERBO_TAREFA/ALVO_TAREFA em tarefas.py e
   GATILHOS_MODIFICACAO/CONTEXTOS_CODIGO aqui em agente.py).
2. Uma ferramenta nova de arquivo/tarefa precisa ser adicionada tanto em
   llm_client.py quanto em widget.py (cada interface mantém sua própria
   lista de tools e seu próprio system prompt) — a menos que a lógica já
   esteja em tarefas.py, caso em que basta uma função só ali.
3. files.py nunca sai da pasta permitida (SOFOS_FILES_ROOT/SOFOS_DOWNLOADS_ROOT,
   ver _resolve() em files.py) e nunca cria, edita ou apaga arquivo nenhum —
   só lista, lê, abre e roda o que já existe.
4. Git: o Sofos pode dar commit em arquivos específicos (ex: aprendizados/),
   mas nunca dá push sozinho — isso fica sempre manual, pro Pedro confirmar.
5. Auto-modificação (este próprio mecanismo, agente.py): sempre faça backup
   antes de salvar (_fazer_backup), e a aplicação real (aplicar_modificacao)
   só deve rodar depois que o Pedro confirmar o preview do código gerado —
   nunca pule essa confirmação.
6. As respostas faladas em voz alta (IDENTITY_PROMPT/IDENTITY_PROMPT_WIDGET)
   não podem conter markdown (#, **, listas com "-", tabelas) — são ditas
   em voz, não lidas na tela.
7. Comentários no código só explicam o "porquê" não óbvio (uma decisão, um
   bug evitado, uma limitação) — nunca o "o quê", que o próprio código já
   mostra."""


def bloco_arquitetura() -> str:
    return RESUMO_ARQUITETURA


def contexto_auto_modificacao() -> str:
    return CONTEXTO_AUTO_MODIFICACAO
