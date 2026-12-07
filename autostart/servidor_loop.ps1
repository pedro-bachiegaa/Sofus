# Sobe o app.py (uvicorn, HTTPS via certificado Tailscale) e sobe de novo
# sozinho se ele cair. É o que a tarefa agendada "SofosServidor" roda nas
# duas máquinas (ver instalar_autostart.ps1):
#   - notebook: servidor público do /mobile
#   - PC principal: agente de hardware (câmera) que o notebook consulta
# Log em %LOCALAPPDATA%\Sofos\servidor.log.

$ErrorActionPreference = 'Continue'
$projeto = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $env:LOCALAPPDATA 'Sofos'
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir 'servidor.log'
$saidaUvicorn = Join-Path $logDir 'uvicorn-ultima-execucao.log'

function Log($msg) {
    if ((Test-Path $log) -and (Get-Item $log).Length -gt 2MB) {
        Move-Item $log "$log.old" -Force
    }
    Add-Content $log ("[{0:yyyy-MM-dd HH:mm:ss}] {1}" -f (Get-Date), $msg) -Encoding UTF8
}

# Variáveis específicas de cada máquina ficam no ambiente do usuário do
# Windows (setx), não no .env (que o OneDrive sincroniza entre as duas).
# Lê direto do registro: processo iniciado antes de um setx herda o
# ambiente antigo, e foi isso que fez o widget criar um sofos.db vazio
# local em 2026-10-03.
foreach ($nome in 'SOFOS_DB_PATH', 'SOFOS_WEBCAM_REMOTO_URL', 'SOFOS_WEBCAM_PROXY_TOKEN', 'SOFOS_SERVIDOR_PRINCIPAL', 'SOFOS_SERIAL_PORT', 'SOFOS_ICLOUD_EMAIL', 'SOFOS_ICLOUD_APARELHO') {
    $valor = [Environment]::GetEnvironmentVariable($nome, 'User')
    if ($valor) { Set-Item "env:$nome" $valor }
}

# Sem isso os print() do app (ex: "[push] falha ao enviar") ficam presos no
# buffer do stdout redirecionado e só aparecem no log quando o processo sai.
$env:PYTHONUNBUFFERED = '1'

# Notebook usa um venv fora do OneDrive (venv não é portátil entre máquinas).
$python = if (Test-Path 'C:\SofosVenv\Scripts\python.exe') { 'C:\SofosVenv\Scripts\python.exe' }
          else { Join-Path $projeto 'venv\Scripts\python.exe' }

# Nome MagicDNS do Tailscale = nome do computador em minúsculas.
$maquina = $env:COMPUTERNAME.ToLower()
$dns = "$maquina.tail370c7b.ts.net"
$cert = "certs\$dns.crt"
$chave = "certs\$dns.key"
# Certificado da "Sofos CA" (gerar_certificado_local.py) vale também pelo
# IP do Tailscale — o iPhone não resolve *.ts.net, então tem prioridade.
if (Test-Path (Join-Path $projeto "certs\$maquina-local.crt")) {
    $cert = "certs\$maquina-local.crt"
    $chave = "certs\$maquina-local.key"
}
if (-not (Test-Path (Join-Path $projeto $cert))) {
    Log "ERRO: certificado $cert não encontrado em $projeto. Gere com: tailscale cert $dns"
    exit 1
}

Log "Iniciando loop do servidor ($dns, python=$python, db=$env:SOFOS_DB_PATH)"

while ($true) {
    # Banco compartilhado via SMB: sem ele o app.py cairia num sofos.db
    # local vazio (ou falharia ao validar o token do proxy de câmera).
    if ($env:SOFOS_DB_PATH -and -not (Test-Path $env:SOFOS_DB_PATH)) {
        Log "Aguardando banco em $env:SOFOS_DB_PATH..."
        while (-not (Test-Path $env:SOFOS_DB_PATH)) { Start-Sleep -Seconds 15 }
        Log "Banco acessível."
    }

    # Já tem algo escutando na 8000 (ex.: servidor aberto na mão ou pelo
    # "abre o servidor" do widget) — não briga pela porta, só espera.
    if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) {
        Start-Sleep -Seconds 30
        continue
    }

    Log "Subindo uvicorn..."
    $p = Start-Process -FilePath $python -WorkingDirectory $projeto -NoNewWindow -PassThru -Wait `
        -RedirectStandardOutput "$saidaUvicorn.out" -RedirectStandardError $saidaUvicorn `
        -ArgumentList '-m', 'uvicorn', 'app:app', '--host', '0.0.0.0', '--port', '8000',
                      '--ssl-certfile', $cert, '--ssl-keyfile', $chave
    Log "uvicorn saiu (código $($p.ExitCode)). Últimas linhas:"
    Get-Content $saidaUvicorn -Tail 20 -ErrorAction SilentlyContinue | ForEach-Object { Log "    $_" }
    Start-Sleep -Seconds 15
}
