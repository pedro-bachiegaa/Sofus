# Sofos

Agente pessoal (estilo JARVIS) que roda localmente numa máquina Windows: um
widget desktop flutuante com núcleo holográfico, escuta contínua por voz,
memória persistente, uma base de conhecimento que você alimenta, um Task
Manager com tarefas por horário/recorrência/evento, e acesso pelo celular via
PWA. O núcleo do assistente usa um modelo de IA **local e gratuito** via
[Ollama](https://ollama.com) — sem chave de API nem custo por uso. Algumas
integrações são *opcionais* e usam serviços de terceiros (ver mais abaixo).

## O que o Sofos faz hoje

- **Widget desktop** (`widget.py`) — janela flutuante nativa (WebView2 via
  pywebview), chat por texto ou voz. A escuta fica **sempre ligada**: basta
  dizer "Sofos"/"Sofus" + o pedido, sem apertar botão nenhum (o botão do
  microfone só muta/desmuta a escuta). Fala as respostas em voz (Piper,
  edge-tts ou ElevenLabs).
- **Task Manager** (`tasks.py`) — tarefas com prazo, recorrência (todo dia,
  toda semana, todo mês) e por **evento**: "quando eu chegar em casa, me
  lembre de X" cria uma tarefa que dispara quando você diz "cheguei"
  depois — sem GPS, só por frase. "Me lembre de X" sem nenhuma data vira
  lembrete recorrente diário automaticamente.
- **Lembretes** com horário simples, memória de fatos ("lembra que..."),
  base de conhecimento (estuda artigos da Wikipédia e responde consultando
  o que já estudou), lista de tarefas soltas sem prazo.
- **Alarme de saída** (`alarme.py`) — "Sofos, estou saindo" arma o alarme:
  qualquer movimento novo detectado pelo sensor PIR (Arduino, ver abaixo)
  dispara um Web Push pro celular, grava um clipe de 15s da câmera do
  quarto e guarda o evento no histórico ("o que o alarme pegou hoje"),
  com um intervalo mínimo entre disparos pra não virar spam. "Cheguei"
  desarma sozinho (mesmo gatilho do Task Manager por evento); "desativa o
  alarme" desarma direto a qualquer hora.
- **Permission Manager** (`permissions.py`) — toda ação arriscada (arquivo,
  sistema, rede, ação externa) passa por uma checagem de risco antes de
  rodar; o modelo de IA nunca decide sozinho se algo é permitido.
- **Acesso pelo celular** — PWA em `/mobile` (via Tailscale + HTTPS),
  espelhando chat, arquivos, câmera, lembretes e tarefas do desktop, com
  Web Push mesmo de app fechado.
- **Integrações opcionais**: Google Calendar (agenda), Firestore do app
  pessoal Nexo (finanças), e-mail (Gmail), download de vídeo/galeria
  (yt-dlp/gallery-dl), webcam (contador de dominó, leitor de cartas),
  sensor de movimento (Arduino/PIR via serial).

## Pré-requisitos

- **Windows.** O widget desktop (`pywebview` + `pywin32` + WebView2) só roda
  no Windows — não tem equivalente Mac/Linux hoje. Boa parte das
  integrações (toast nativo, câmera, Arduino serial) também são
  Windows-specific. O servidor (`app.py`) sozinho é mais portável, mas não
  foi testado fora do Windows.
- Python 3.10 ou mais recente.
- [Ollama](https://ollama.com) instalado e rodando, com os modelos:
  ```powershell
  ollama pull qwen2.5:7b        # modelo principal de conversa
  ollama pull llama3.2:3b       # modelo pequeno, planeja qual ferramenta chamar
  ```
  Sem placa de vídeo dedicada, os dois rodam na CPU — a maioria das
  respostas leva de 10 a 30 segundos. Pra mais rápido (e menos preciso),
  troque `OLLAMA_MODEL` no `.env` por um modelo menor.

## Configuração inicial

Abra o PowerShell nesta pasta e rode:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Abra o `.env` recém-criado e preencha o que for usar. A maioria das
variáveis já tem um valor padrão sensato — o Sofos funciona sem preencher
nada além do básico do Ollama; cada seção do `.env.example` está comentada
explicando pra que serve e se é opcional.

## Rodando o Sofos

### Widget desktop (a forma principal de usar)

```powershell
python widget.py
```

Abre a janela flutuante no canto da tela. Fala "Sofos, ..." (escuta
contínua, sem precisar apertar nada) ou digita na caixa de texto.

Na primeira transcrição de voz, o modelo Whisper (`faster-whisper`, tamanho
`small` por padrão) é baixado sozinho — demora um pouco só dessa vez.

### Servidor (acesso pelo celular)

Widget e servidor são processos independentes. O widget consegue subir o
servidor sozinho por comando de voz/texto ("abre o servidor remoto"), ou
rode direto:

```powershell
.\INICIAR_SERVIDOR.bat
```

ou, sem HTTPS (só útil na rede local, sem Web Push):

```powershell
uvicorn app:app --host 0.0.0.0 --reload
```

HTTPS de verdade (obrigatório pro Web Push) exige um certificado válido —
ver "Acesso pelo celular" abaixo.

## Voz

- **Entrada (STT)** — `faster-whisper`, 100% local, sem chave de API. Baixa
  o modelo sozinho na primeira transcrição (`WHISPER_MODEL` no `.env`,
  padrão `small`; `tiny`/`base` são mais rápidos e menos precisos,
  `medium` é mais preciso e mais lento).
- **Saída (TTS)** — escolhida por `SOFOS_TTS_PROVIDER` no `.env`:
  - `edge` (padrão) — gratuito, precisa de internet.
  - `piper` — neural, 100% local/offline, **mas o modelo de voz `.onnx` não
    vem no repositório** (arquivo binário grande). Baixe um em
    https://github.com/rhasspy/piper/blob/master/VOICES.md (o `.onnx` e o
    `.onnx.json` correspondente) e aponte `PIPER_VOICE_PATH` pro arquivo.
  - `elevenlabs` — qualidade premium, paga, precisa de
    `SOFOS_ELEVENLABS_API_KEY`.
- **Escuta contínua** — ligada por padrão (`SOFOS_ESCUTA_CONTINUA=true`): o
  widget ouve o tempo todo em segundo plano e só age ao reconhecer a
  palavra de ativação "Sofos"/"Sofus" (tolera algumas variações comuns de
  erro de transcrição). Dá pra desligar (`SOFOS_ESCUTA_CONTINUA=false`) se
  preferir só o mudo/desmudo manual sem escuta nenhuma.

## Acesso pelo celular

A Push API do navegador exige HTTPS de verdade (contexto seguro) — os
passos abaixo usam o [Tailscale](https://tailscale.com) (rede privada entre
seus dispositivos, gratuito no plano pessoal):

1. Instale o Tailscale nesse PC e no celular, logados na mesma conta.
2. Gere o certificado HTTPS pro nome MagicDNS **dessa máquina específica**
   (**não dá pra copiar de outra máquina** — o certificado é atrelado à
   identidade Tailscale do dispositivo):
   ```powershell
   tailscale cert nome-da-maquina.sua-rede.ts.net
   ```
   Guarde os `.crt`/`.key` gerados numa pasta `certs/` na raiz do projeto
   (crie se não existir — fica fora do git de propósito).
3. **Atualize o hostname MagicDNS em 3 lugares** — ele é fixo no código, não
   vem do `.env` (decisão consciente, evita reconstruir a URL em runtime):
   - `widget.py` → constante `SERVIDOR_REMOTO_DNS`
   - `static/widget/main.js` → constante `SERVIDOR_LOCAL`
   - `INICIAR_SERVIDOR.bat` → as linhas que citam o hostname/certificado
4. Defina `SOFOS_MOBILE_PIN` no `.env` — sem PIN, o login do `/mobile` fica
   **sempre bloqueado** (falha fechada, de propósito); o resto do Sofos no
   PC continua funcionando normal mesmo sem isso.
5. *(Opcional)* Web Push — pra receber notificação de lembrete mesmo com o
   app fechado. Gere um par de chaves VAPID **uma única vez**:
   ```powershell
   .\venv\Scripts\vapid.exe --gen
   .\venv\Scripts\vapid.exe --applicationServerKey -k private_key.pem
   ```
   Preencha no `.env`: `VAPID_PRIVATE_KEY` com o caminho do
   `private_key.pem` gerado, `VAPID_PUBLIC_KEY` com o valor impresso por
   `--applicationServerKey`, e `VAPID_CLAIMS_EMAIL` com um e-mail seu.
   **Nunca regenere depois que algum celular já tiver aceitado
   notificação** — invalida a inscrição de todo mundo já cadastrado.

Depois disso, suba o servidor (`INICIAR_SERVIDOR.bat` ou o widget abrindo
pra você) e acesse `https://<seu-hostname>:8000/mobile` pelo navegador do
celular.

## Integrações opcionais

Nenhuma é necessária pro Sofos funcionar — cada uma só liga se você
configurar; sem isso, o recurso correspondente fica indisponível e o resto
do app continua normal.

| Recurso | O que precisa |
|---|---|
| Agenda (Google Calendar) | `AGENDA_TRABALHO_EMAIL`/`NEXO_GOOGLE_EMAIL` no `.env` + `secrets/financas-firebase-adminsdk.json` (conta de serviço com acesso de leitura aos calendários) |
| Finanças (app pessoal Nexo) | a mesma chave de serviço acima |
| E-mail (enviar arquivo por e-mail) | `SOFOS_EMAIL_USER` + `SOFOS_EMAIL_APP_PASSWORD` — senha de app do Gmail (com 2FA ativado), **não** a senha normal da conta |
| Download de galeria (Instagram etc.) | `cookies_instagram.txt` exportado do navegador logado, ou `SOFOS_GALLERY_DL_BROWSER` apontando pro navegador logado |
| Câmera do quarto (webcam, dominó/cartas) | variáveis `SOFOS_WEBCAM_*` no `.env` (índice do dispositivo, resolução, etc.) |
| Sensor de movimento (Arduino, PIR via serial) | `SOFOS_SERIAL_PORT`/`SOFOS_SERIAL_BAUD_RATE` no `.env` |

## Banco de dados e histórico

`sofos.db` (SQLite) guarda tarefas, lembretes, memória de fatos, base de
conhecimento e histórico de conversa — **não vai pro git** (é dado pessoal
seu). Numa instalação nova ele começa vazio, criado sozinho na primeira
execução. Se quiser levar o histórico de uma máquina pra outra, copie esse
arquivo manualmente (com o Sofos fechado nas duas pontas, pra não
corromper o banco no meio de uma escrita).

## Levando pra outra máquina — checklist rápido

1. `git clone` + os passos de "Configuração inicial" acima.
2. Baixar os modelos do Ollama (`qwen2.5:7b`, `llama3.2:3b`) na máquina nova.
3. Se for usar voz Piper: baixar o `.onnx` de novo e apontar
   `PIPER_VOICE_PATH` — não vem no repositório.
4. Se for usar o celular: gerar um certificado Tailscale **novo** (não dá
   pra copiar da outra máquina) + atualizar o hostname nos 3 lugares
   listados em "Acesso pelo celular" + preencher `SOFOS_MOBILE_PIN`.
5. *(Opcional)* Copiar `sofos.db` da máquina antiga, se quiser manter
   histórico/tarefas/memória.
6. *(Opcional)* Copiar `secrets/`, `cookies_instagram.txt`, se for usar as
   integrações que dependem deles.
7. **Nunca rode o Sofos como Administrador** — quebra a entrada de
   texto/voz do WebView2 (bug conhecido do pywebview sob elevação). Se
   algum dia alguma ação precisar de privilégio de admin, isole ela via
   Agendador de Tarefas do Windows em vez de elevar o app inteiro.

## Estudar um assunto (base de conhecimento)

Peça algo como "estude sobre [assunto]" e o Sofos busca o artigo da
Wikipédia em português e guarda o conteúdo permanentemente (tabela
`knowledge`, busca de texto completo via SQLite FTS5). Depois, pergunte
sobre o assunto — ele consulta o que já estudou antes de responder, em vez
de inventar.
