# Renova o certificado do Tailscale desta máquina (certs\<nome>.tail370c7b.ts.net.crt)
# e, se ele mudou, reinicia a tarefa SofosServidor pra o uvicorn carregar o novo.
#
# Roda toda semana pela tarefa agendada SofosCertificado (ver
# instalar_autostart.ps1 -Certificado). O `tailscale cert` só pede um novo
# quando falta pouco pro atual vencer (dura ~90 dias) — no resto das vezes
# devolve o mesmo, e aí nada é reiniciado.
#
# Sem isso, quando o do PC principal vence, o notebook para de conseguir
# buscar a câmera (aba Câmera do celular, "resolve essa conta" pelo
# celular) e os painéis de dominó/cartas do widget param — sem aviso.
#
# O servidor do notebook usa o certificado da Sofos CA (certs\<maquina>-local.crt,
# gerar_certificado_local.py), que não passa por aqui.

$ErrorActionPreference = 'Continue'
$projeto = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $env:LOCALAPPDATA 'Sofos'
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir 'certificado.log'

function Log($msg) {
    Add-Content $log ("[{0:yyyy-MM-dd HH:mm}] {1}" -f (Get-Date), $msg) -Encoding UTF8
}

function Validade($arquivo) {
    if (-not (Test-Path $arquivo)) { return $null }
    $cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 $arquivo
    return $cert.NotAfter
}

$dns = "$($env:COMPUTERNAME.ToLower()).tail370c7b.ts.net"
$crt = Join-Path $projeto "certs\$dns.crt"
$key = Join-Path $projeto "certs\$dns.key"

$antes = Validade $crt
$saida = & tailscale cert --cert-file $crt --key-file $key $dns 2>&1 | Out-String
if ($LASTEXITCODE -ne 0) {
    Log "FALHOU: $($saida.Trim())"
    exit 1
}
$depois = Validade $crt

if ($antes -ne $depois) {
    Log "renovado: vencia em $antes, agora vence em $depois — reiniciando SofosServidor"
    Stop-ScheduledTask SofosServidor -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object CommandLine -like '*uvicorn*' |
        ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop } catch {} }
    Start-ScheduledTask SofosServidor
} else {
    Log "ok: ainda vale até $depois"
}
