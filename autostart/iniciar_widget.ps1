# Abre o widget do Sofos (janela desktop). É o que a tarefa agendada
# "SofosWidget" roda ao fazer logon (ver instalar_autostart.ps1 -Widget).
# Log em %LOCALAPPDATA%\Sofos\widget.log.

$projeto = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $env:LOCALAPPDATA 'Sofos'
New-Item -ItemType Directory -Force $logDir | Out-Null

# Mesmo esquema do servidor_loop.ps1: variáveis por máquina vêm do registro.
foreach ($nome in 'SOFOS_DB_PATH', 'SOFOS_WEBCAM_REMOTO_URL', 'SOFOS_WEBCAM_PROXY_TOKEN', 'SOFOS_SERVIDOR_PRINCIPAL') {
    $valor = [Environment]::GetEnvironmentVariable($nome, 'User')
    if ($valor) { Set-Item "env:$nome" $valor }
}
# Arduino/PIR suspenso por enquanto (o sensor está no PC principal): sem
# porta serial o widget nem tenta conectar. Pra religar, apague esta linha.
Remove-Item env:SOFOS_SERIAL_PORT -ErrorAction SilentlyContinue
$env:PYTHONUNBUFFERED = '1'
# Saída redirecionada pro log sairia em cp1252 e emoji nos prints
# derrubava a captura de tela ("'charmap' codec can't encode ...").
$env:PYTHONUTF8 = '1'
# Microfone do headset (voz.py escolhe por trecho do nome; sem ele plugado,
# cai no microfone padrão/qualquer um).
$env:SOFOS_MIC_DEVICE = 'Redragon'
# O microfone do headset sai baixo (pico ~600 falando normal; o padrão 500 é
# de RMS e não disparava). Silêncio dele é zero, então um limiar baixo é seguro.
$env:VOZ_LIMIAR_SILENCIO = '120'

$python = if (Test-Path 'C:\SofosVenv\Scripts\python.exe') { 'C:\SofosVenv\Scripts\python.exe' }
          else { Join-Path $projeto 'venv\Scripts\python.exe' }

# -NoNewWindow + -Wait: usa o console sem janela (conhost --headless) da
# tarefa em vez de abrir uma janela preta do python.exe.
Start-Process -FilePath $python -WorkingDirectory $projeto -ArgumentList 'widget.py' -NoNewWindow -Wait `
    -RedirectStandardOutput (Join-Path $logDir 'widget.log') -RedirectStandardError (Join-Path $logDir 'widget-err.log')
