import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent

OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
# Smaller/faster model used only for the isolated file-tool planning step
# (llm_client.py's _resolve_file_request) — that step is pure tool-call
# selection from a tight, isolated prompt, not open-ended reasoning, so it
# doesn't need the main conversational model's weight.
OLLAMA_FILE_PLANNING_MODEL = os.getenv("OLLAMA_FILE_PLANNING_MODEL", "llama3.2:3b")
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")

# Groq (groq_client.py) — modelo em nuvem OPCIONAL pro chat livre (a
# resposta final quando nenhum regex de widget.py/llm_client.py bateu).
# Sem essa chave, tudo continua exatamente como antes: só o Ollama local,
# sem tools= (removido de propósito por latência — ver comentário em
# llm_client.py). Com a chave, esse passo final passa a rodar com
# ferramentas ativas de novo, só que num modelo grande o bastante e rápido
# o bastante (Groq roda em LPU, não CPU local) pra reconhecer a intenção
# certa mesmo com erro de fala/digitação, sem penalizar um "bom dia"
# comum. Chave gratuita em console.groq.com/keys.
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
# Chaves reserva (separadas por vírgula): só entram quando a principal bate
# no limite de uso ou é recusada — ver groq_chaves.py.
GROQ_API_KEYS_EXTRA = os.getenv("GROQ_API_KEYS_EXTRA", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
DB_PATH = os.getenv("SOFOS_DB_PATH", str(BASE_DIR / "sofos.db"))
TTS_VOICE = os.getenv("SOFOS_TTS_VOICE", "pt-BR-AntonioNeural")

# TTS provider: "edge" (free, edge-tts, default) or "elevenlabs" (paid, more
# natural — requires SOFOS_ELEVENLABS_API_KEY).
TTS_PROVIDER = os.getenv("SOFOS_TTS_PROVIDER", "edge")
ELEVENLABS_API_KEY = os.getenv("SOFOS_ELEVENLABS_API_KEY", "")
# Default is "Adam", one of ElevenLabs' premade voices available on every
# account — override with a voice ID from your own ElevenLabs dashboard.
ELEVENLABS_VOICE_ID = os.getenv("SOFOS_ELEVENLABS_VOICE_ID", "pNInz6obpgDQGcFmaJgB")

# Acesso remoto (celular fora da rede local, via Tailscale).
SOFOS_MOBILE_PIN = os.getenv("SOFOS_MOBILE_PIN", "")
SOFOS_SESSION_TTL_DAYS = int(os.getenv("SOFOS_SESSION_TTL_DAYS", "30"))
_default_folders = [str(Path.home() / name) for name in ("Documents", "Downloads", "Desktop")]
SOFOS_ALLOWED_FOLDERS = [
    p.strip() for p in os.getenv("SOFOS_ALLOWED_FOLDERS", ",".join(_default_folders)).split(",") if p.strip()
]
SOFOS_SERIAL_PORT = os.getenv("SOFOS_SERIAL_PORT", "")
SOFOS_SERIAL_BAUD_RATE = int(os.getenv("SOFOS_SERIAL_BAUD_RATE", "9600"))

# Root folder the LLM's file tools (files.py) are allowed to read/open/run
# scripts from — defaults to the OneDrive folder (two levels up from IA),
# since on this machine OneDrive is what actually holds Documentos, Área de
# Trabalho (Desktop), etc — Windows' real folders (Path.home() / "Desktop")
# are empty shells here because OneDrive has them redirected. Using the
# OneDrive root avoids hardcoding OS/language-specific folder names.
SOFOS_FILES_ROOT = Path(os.getenv("SOFOS_FILES_ROOT", str(BASE_DIR.parent.parent)))

# Downloads is the one exception — OneDrive does NOT redirect it here, so it
# stays at its real Windows location outside SOFOS_FILES_ROOT. files.py
# exposes it as an extra root under the alias "Downloads" so buscar_arquivo
# and friends can still reach files saved there (e.g. browser/Drive
# downloads) without widening the sandbox to the whole user profile.
SOFOS_DOWNLOADS_ROOT = Path(os.getenv("SOFOS_DOWNLOADS_ROOT", str(Path.home() / "Downloads")))

# A pasta "Vídeos"/"Imagens" que o Explorer abre pode estar redirecionada pro
# OneDrive (é o caso do PC): quem sabe o caminho real é o registro, não
# Path.home() / "Videos", que existe mas ninguém abre.
def _pasta_do_windows(chave: str, padrao: str) -> str:
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as pastas:
            return os.path.expandvars(winreg.QueryValueEx(pastas, chave)[0])
    except (ImportError, OSError):
        return str(Path.home() / padrao)


# Pasta base pra downloads.py (baixar vídeo por URL via yt-dlp) — cada site
# ganha uma subpasta dentro dela (ex: Videos/Instagram, Videos/YouTube).
SOFOS_VIDEOS_ROOT = Path(os.getenv("SOFOS_VIDEOS_ROOT") or _pasta_do_windows("My Video", "Videos"))

# Mesma ideia, mas pra galeria.py (baixar fotos/galeria via gallery-dl) —
# ex: Pictures/Instagram, Pictures/X.
SOFOS_IMAGES_ROOT = Path(os.getenv("SOFOS_IMAGES_ROOT") or _pasta_do_windows("My Pictures", "Pictures"))

# Navegador de onde galeria.py pega os cookies pra sites que exigem login
# (Instagram exige desde 2023, até em perfil público) — precisa estar
# logado nesse navegador. "chrome" por ser o mais comum; troca no .env se
# usar outro.
SOFOS_GALLERY_DL_BROWSER = os.getenv("SOFOS_GALLERY_DL_BROWSER", "chrome")

# Alternativa a ler cookies do navegador ao vivo (frágil — Chrome moderno
# costuma falhar em descriptografar, aberto ou fechado): caminho pra um
# cookies.txt exportado manualmente (ex: extensão "Get cookies.txt
# LOCALLY"). Vazio por padrão — só é usado se o arquivo existir de verdade.
SOFOS_GALLERY_DL_COOKIES_FILE = os.getenv("SOFOS_GALLERY_DL_COOKIES_FILE", "")

# Envio de arquivo por e-mail (correio.py) — usa uma conta Gmail (ou outro
# SMTP) com Senha de app: a senha normal da conta NÃO funciona aqui, o
# Gmail exige 2FA ativado + gerar uma senha de app específica em
# myaccount.google.com/apppasswords. Sem SOFOS_EMAIL_USER/APP_PASSWORD
# configurados, enviar_arquivo_email avisa e nem tenta conectar.
SOFOS_EMAIL_SMTP_HOST = os.getenv("SOFOS_EMAIL_SMTP_HOST", "smtp.gmail.com")
SOFOS_EMAIL_SMTP_PORT = int(os.getenv("SOFOS_EMAIL_SMTP_PORT", "587"))
SOFOS_EMAIL_USER = os.getenv("SOFOS_EMAIL_USER", "")
SOFOS_EMAIL_APP_PASSWORD = os.getenv("SOFOS_EMAIL_APP_PASSWORD", "")
# Destinatário padrão (o próprio Pedro) — sem configurar, cai pro mesmo
# endereço remetente (a conta manda pra si mesma).
SOFOS_EMAIL_DESTINO = os.getenv("SOFOS_EMAIL_DESTINO", "") or SOFOS_EMAIL_USER

# Web Push pros lembretes (push.py) — chaves VAPID geradas uma vez só, ver
# comentário no .env sobre nunca regenerar com inscrições já ativas (invalida
# todo celular já inscrito).
VAPID_PRIVATE_KEY = os.getenv("VAPID_PRIVATE_KEY", "")
VAPID_PUBLIC_KEY = os.getenv("VAPID_PUBLIC_KEY", "")
VAPID_CLAIMS_EMAIL = os.getenv("VAPID_CLAIMS_EMAIL", "")

# Quanto antes do horário marcado o Sofos manda o Web Push. 0 = na hora.
# Era 60 quando quem avisava na hora era o toast do PC e o push era só um
# aviso prévio; hoje o celular é o aviso principal, e com 60 o lembrete
# das 6:30 chegou às 5:30 (dormindo) e o das 9h às 8h (05/10).
LEMBRETE_ANTECEDENCIA_PUSH_MINUTOS = int(os.getenv("SOFOS_LEMBRETE_ANTECEDENCIA_PUSH_MINUTOS", "0"))

# Máquina que roda o relógio de fundo (relogio.py): push dos lembretes,
# contas fixas, agenda, tarefas agendadas e rotina. True só no servidor
# sempre ligado (notebook), via setx — NÃO no .env, que é sincronizado
# entre as máquinas e faria as duas rodarem tudo em dobro.
SERVIDOR_PRINCIPAL = os.getenv("SOFOS_SERVIDOR_PRINCIPAL", "false").lower() == "true"

# Quantas vezes por dia o Sofos manda no chat + push o resumo das tarefas
# mais urgentes, em horários sorteados (tarefas_avisos.py). 0 = desliga.
TAREFAS_AVISOS_POR_DIA = int(os.getenv("SOFOS_TAREFAS_AVISOS_POR_DIA", "3"))

# Integração com o Nexo (app de finanças pessoais, financas.py) — conta
# Google usada pra logar lá, usada só pra achar o UID no Firestore via
# Firebase Admin (a chave de serviço em si fica em secrets/, fora do git).
NEXO_GOOGLE_EMAIL = os.getenv("NEXO_GOOGLE_EMAIL", "")

# Agenda (agenda.py) — dois calendários Google, ambos compartilhados
# (só leitura) com a mesma conta de serviço do Nexo. A pessoal reaproveita
# NEXO_GOOGLE_EMAIL (mesma conta); a do trabalho é separada.
AGENDA_TRABALHO_EMAIL = os.getenv("AGENDA_TRABALHO_EMAIL", "")

# Quanto antes de cada compromisso da agenda o Sofos cria um lembrete
# automático (toast + push, ver agenda.py's sincronizar_lembretes_agenda).
AGENDA_ANTECEDENCIA_MINUTOS = int(os.getenv("SOFOS_AGENDA_ANTECEDENCIA_MINUTOS", "15"))

# Cidade usada pra previsão do tempo (clima.py) — Open-Meteo, sem chave.
SOFOS_CLIMA_CIDADE = os.getenv("SOFOS_CLIMA_CIDADE", "São Paulo, SP")

# Integração com o Spotify (spotify.py) — mesmo app/Client ID do Personal
# IA do IronTrack (developer.spotify.com/dashboard), reaproveitado aqui via
# OAuth Authorization Code + PKCE (não precisa de client secret, só o
# Client ID, que não é sensível).
#
# Redirect URI de LOOPBACK (http://127.0.0.1:PORTA/callback), NÃO o domínio
# HTTPS via Tailscale que o resto do Sofos usa — aquele nunca funcionou de
# verdade pro Pedro (ver histórico em memória do projeto) e nem precisa
# aqui: o login do Spotify só roda interativo, no navegador do próprio PC
# (spotify.iniciar_login), então um servidor local temporário só em
# 127.0.0.1 (nunca exposto à rede/Tailscale) resolve sem precisar de
# certificado nenhum — é a mesma abordagem que apps desktop oficiais do
# Spotify (ex: Spotipy) recomendam. Esse redirect URI precisa estar
# cadastrado no mesmo app do Spotify, além do que o IronTrack já usa.
SPOTIFY_CLIENT_ID = os.getenv("SPOTIFY_CLIENT_ID", "80dffc3659984eb29a82193618068bc7")
SPOTIFY_CALLBACK_PORT = int(os.getenv("SOFOS_SPOTIFY_CALLBACK_PORT", "8765"))
SPOTIFY_REDIRECT_URI = os.getenv(
    "SPOTIFY_REDIRECT_URI", f"http://127.0.0.1:{SPOTIFY_CALLBACK_PORT}/callback"
)
# Testado ao vivo: com PKCE (sem client secret), toda ação de LER (busca,
# música atual, dispositivos) e de TOCAR funcionava, mas escrever em
# playlist (adicionar/remover música) sempre voltava 403 Forbidden — mesmo
# com escopo certo, dono certo, token novo. O IronTrack (mesmo app, mesma
# conta) usa Authorization Code padrão (com secret) e nunca teve esse
# problema. Client secret só em .env (nunca no git) — sem ele, o login
# volta pro PKCE sozinho (SPOTIFY_USA_CLIENT_SECRET fica False).
SPOTIFY_CLIENT_SECRET = os.getenv("SPOTIFY_CLIENT_SECRET", "")

# Gravações automáticas de 15s que o alarme de movimento (alarme.py) tira
# da webcam do quarto (webcam.py) quando o PIR detecta movimento com o
# alarme armado. DENTRO de SOFOS_FILES_ROOT de propósito (diferente de
# SOFOS_VIDEOS_ROOT/SOFOS_IMAGES_ROOT, que ficam fora) — assim aparece
# direto na aba Arquivos do celular sem precisar de nenhum alias especial
# em files.py, e buscar_arquivo/enviar_arquivo_email já alcançam sozinhos.
SOFOS_GRAVACOES_ROOT = Path(os.getenv("SOFOS_GRAVACOES_ROOT", str(SOFOS_FILES_ROOT / "Sofos-Alarme")))
