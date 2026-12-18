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

### Servidor numa segunda máquina (opcional)

Dá pra rodar `app.py` numa máquina separada da que roda `widget.py` — por
exemplo um notebook sempre ligado, pra não depender do PC principal estar
de pé pra acessar o `/mobile`. `widget.py` continua rodando no PC
principal (voz, lembretes, e qualquer hardware físico — webcam do quarto,
Arduino — que só existe nessa máquina).

1. **Código fora do OneDrive no servidor.** Com o Files On-Demand, arquivo
   novo chega como "só na nuvem" e o servidor rodando em segundo plano não
   consegue lê-lo (`OSError: [Errno 22] Invalid argument`), nem com a pasta
   marcada pra manter no dispositivo. O servidor roda de uma pasta comum
   (ex: `C:\SofosData\app`), atualizada a partir do PC principal com
   `robocopy . \\<servidor>\SofosData\app /MIR /XD venv .git __pycache__ /XF "sofos.db*"`.
   O venv também é próprio (`C:\SofosVenv`) — venv não é portátil.
2. **Banco compartilhado via SMB.** `sofos.db` mora no servidor (ex:
   `C:\SofosData\sofos.db`, compartilhado como `SofosData`) e o PC
   principal aponta `SOFOS_DB_PATH` pro caminho de rede. Funciona porque o
   banco roda em `journal_mode=delete` (não WAL), o modo que lida bem com
   locking sobre SMB — **não mude o journal_mode sem entender isso**.
   Nunca deixe o banco dentro do OneDrive com duas máquinas usando:
   ele não respeita lock e corrompe/duplica o arquivo. No PC principal,
   salve a senha do servidor (`cmdkey /add:<servidor> /user:<usuário>
   /pass:...`) pra pasta voltar sozinha depois de reiniciar.
3. **Variáveis por máquina vão em `setx`, não no `.env`** — o `.env` é
   compartilhado pelo OneDrive. `SOFOS_DB_PATH` nas duas; no servidor
   (que não tem a webcam do quarto) também `SOFOS_WEBCAM_REMOTO_URL`/
   `SOFOS_WEBCAM_PROXY_TOKEN` (ver `.env.example`) — sem elas um notebook
   abriria a própria câmera em vez da do quarto. Processo aberto antes do
   `setx` não enxerga a variável e cai silenciosamente num `sofos.db`
   local vazio.
4. **Início automático:** `autostart\instalar_autostart.ps1 -Notebook`
   (PowerShell como Administrador) no servidor — sobe na inicialização
   mesmo sem login, reinicia se cair e desliga o sono na tomada. No PC
   principal, `autostart\instalar_autostart.ps1` (sem `-Notebook`) sobe o
   `app.py` local ao fazer logon, que serve a câmera pro servidor. Log em
   `%LOCALAPPDATA%\Sofos\servidor.log`.
5. **iPhone sem DNS do Tailscale** (ex: bloqueado pelo Tempo de Uso): o
   certificado do `tailscale cert` só vale pelo nome. Gere um que vale
   também pelo IP com `python autostart\gerar_certificado_local.py
   <maquina> <ip-tailscale>` (cria a "Sofos CA" em
   `%LOCALAPPDATA%\Sofos\ca`, fora do OneDrive), instale `Sofos-CA.crt`
   no iPhone e ative em Ajustes → Geral → Sobre → Ajustes de Confiança de
   Certificado. Aí o celular usa `https://<ip-tailscale>:8000/mobile`.
6. **Relógio de fundo:** `setx SOFOS_SERVIDOR_PRINCIPAL true` só no
   servidor — o `app.py` dele passa a rodar a cada minuto o push dos
   lembretes, contas fixas, agenda, tarefas agendadas e rotina
   (`relogio.py`), pra tudo funcionar mesmo com o PC desligado. O widget
   fica só com o toast do Windows.

7. **Backup do banco** (`backup_banco.py`): fora do OneDrive, o `sofos.db`
   não tem mais cópia nenhuma por conta própria. O relógio do servidor
   faz uma por dia em `C:\SofosData\backups`, e no PC principal a tarefa
   agendada `SofosBackup` (todo dia às 13h e ao logar) grava outra em
   `OneDrive\Backups Sofos`, que vai pra nuvem. Cada lugar guarda os últimos
   7 dias, e o resultado de cada execução fica em `backup.log`. Pra
   restaurar: Sofos fechado nas duas máquinas, copiar o
   `sofos-AAAA-MM-DD.db` escolhido por cima de `C:\SofosData\sofos.db`.

Os streams MJPEG de dominó/leitor de cartas continuam só locais (usados só
pela UI do próprio widget, nunca pelo celular).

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

## Widget no notebook servidor (2026-11-02) — pendente de levar pro PC principal

Com o PC principal fora do ar, o widget passou a rodar também no notebook
servidor. Tudo abaixo foi feito lá; quando o PC principal voltar, dá pra
trazer o que for útil.

**No código (vale pras duas máquinas):**
- **Push-to-talk com transcrição ao vivo.** Com `SOFOS_ESCUTA_CONTINUA=false`
  (já no `.env`), o botão do mic grava um pedido por clique, sem palavra de
  ativação, e o texto aparece na caixa enquanto se fala (`widget.py`
  `_ouvir_uma_vez`, `voz.py` `ouvir_ao_vivo`). A transcrição ao vivo usa um
  Whisper menor (`VOZ_MODELO_VIVO`, padrão `base`) e o texto final sai dele
  também; `VOZ_FINAL_PRECISA=true` refaz o final com o modelo principal
  (melhor, mais lento). Pra voltar à escuta contínua: `SOFOS_ESCUTA_CONTINUA=true`.
- **Microfone padrão ausente.** Se o Windows não tem microfone padrão de
  gravação (`Error querying device -1`), `voz.py` escolhe um sozinho.
  `SOFOS_MIC_DEVICE` (trecho do nome) força um específico.
- `autostart\iniciar_widget.ps1` + `instalar_autostart.ps1 -Widget`: abre o
  widget ao fazer logon, sem janela de console, com variáveis por máquina.

**Só no notebook (não copiar às cegas):**
- Variáveis em `iniciar_widget.ps1`: `SOFOS_MIC_DEVICE=Redragon`,
  `VOZ_LIMIAR_SILENCIO=120` (o headset sai baixo; o padrão é 500),
  `PYTHONUTF8=1`, e o Arduino suspenso (`SOFOS_SERIAL_PORT` removida só do
  widget).
- `SOFOS_SERIAL_PORT=COM3` foi **removida** da variável de usuário do
  notebook (o sensor PIR está no PC principal). Pra religar lá:
  `setx SOFOS_SERIAL_PORT COM3` e reiniciar o servidor.
- `SOFOS_WEBCAM_REMOTO_URL` foi **removida** do notebook: a webcam USB agora
  está plugada nele. Valor antigo (câmera no PC principal):
  `https://desktop-skqgraa.tail370c7b.ts.net:8000`. Quando a câmera voltar
  pro PC principal, `setx SOFOS_WEBCAM_REMOTO_URL <esse valor>` no notebook
  e reiniciar o servidor.
- O widget roda de `C:\SofosData\app` (cópia fora do OneDrive), como o
  servidor; arquivo alterado no OneDrive precisa ser copiado pra lá.
- O Windows do notebook não tinha o **Visual C++ Redistributable**:
  `ctranslate2` (Whisper) e `onnxruntime` (voz Piper) não carregavam.
  Instalado com `winget install Microsoft.VCRedist.2015+.x64`. Numa máquina
  nova com esses erros de DLL, é isso.
- Sem Ollama no notebook: o modelo de conversa é o Groq (`GROQ_API_KEY`).
- **Visão e clique na tela via Groq** (`vision.py`, `clique.py`): com
  `GROQ_API_KEY`, "ver tela" e "clica em..." mandam a captura pro modelo
  `qwen/qwen3.8-27b` (o `moondream` local não aponta pixel). O clique passa
  pelo Permission Manager (`computer.mouse`, CONFIRMAR): só captura e clica
  depois do "sim". `VISAO_NUVEM=false` volta pro Ollama.
  Pra achar o que clicar, o `clique.py` tenta primeiro a **acessibilidade do
  Windows** (UI Automation, `ferramentas\uia_elementos.ps1`: nome e posição
  exata de botões/itens, ~2 s) e só então a visão, que antes de clicar
  confere o ponto num recorte (`vision.confirmar_elemento_em`) — o Qwen
  apontando pixel na tela inteira errou ~200 px em média (medido).

**Atualização (2026-12-09):** o PC principal voltou, mas o notebook
continua sendo o **servidor**; o widget volta a abrir só no PC principal.
No notebook a tarefa `SofosWidget` ficou **desativada** (reserva): pra usar
o widget lá numa emergência, `Enable-ScheduledTask SofosWidget` e
`Start-ScheduledTask SofosWidget`. O Steam saiu da inicialização do
notebook, o plano de energia ficou em Alto desempenho (sem suspender na
tomada) e `%TEMP%` foi limpo. Na inicialização restam OneDrive, Tailscale,
Sofos WhatsApp e o servidor.

## Estudar um assunto (base de conhecimento)

Peça algo como "estude sobre [assunto]" e o Sofos busca o artigo da
Wikipédia em português e guarda o conteúdo permanentemente (tabela
`knowledge`, busca de texto completo via SQLite FTS5). Depois, pergunte
sobre o assunto — ele consulta o que já estudou antes de responder, em vez
de inventar.
