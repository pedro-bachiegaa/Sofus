# Grava arduino/sensor_presenca no Arduino ligado NESTA máquina (o
# notebook, desde 2026-10-04). Instala o arduino-cli e o suporte ao Uno em
# C:\SofosData\arduino-cli na primeira vez. Para o servidor durante a
# gravação (ele segura a porta serial) e sobe de novo no fim, dando certo
# ou não. Log em C:\SofosData\gravar-arduino.log.
#
#   powershell -ExecutionPolicy Bypass -File ferramentas\gravar_arduino.ps1

$ErrorActionPreference = 'Stop'
$projeto = Split-Path -Parent $PSScriptRoot
$base = 'C:\SofosData\arduino-cli'
$cli = Join-Path $base 'arduino-cli.exe'
$build = 'C:\SofosData\arduino-build'
$sketch = Join-Path $projeto 'arduino\sensor_presenca'
Start-Transcript -Path 'C:\SofosData\gravar-arduino.log' -Force | Out-Null

function Rodar($descricao, [string[]]$argumentos) {
    # Write-Host (não Write-Output): o que a função "escreve" viraria parte
    # do retorno e a comparação com o código de saída quebraria.
    Write-Host "== $descricao"
    $ErrorActionPreference = 'Continue'  # stderr do arduino-cli não é erro fatal
    & $cli @argumentos 2>&1 | ForEach-Object { Write-Host "   $_" }
    return $LASTEXITCODE
}

$servidorParado = $false
try {
    $porta = [Environment]::GetEnvironmentVariable('SOFOS_SERIAL_PORT', 'User')
    if (-not $porta) { $porta = 'COM3' }
    Write-Host "porta do Arduino: $porta"

    if (-not (Test-Path $cli)) {
        New-Item -ItemType Directory -Force $base | Out-Null
        $zip = Join-Path $base 'arduino-cli.zip'
        Write-Host '== baixando arduino-cli (downloads.arduino.cc)'
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest 'https://downloads.arduino.cc/arduino-cli/arduino-cli_latest_Windows_64bit.zip' -OutFile $zip -UseBasicParsing
        Expand-Archive $zip -DestinationPath $base -Force
        Remove-Item $zip
    }
    Rodar 'versão' @('version') | Out-Null

    if ((Rodar 'atualizando índice' @('core', 'update-index')) -ne 0) { throw 'core update-index falhou' }
    if ((Rodar 'instalando arduino:avr' @('core', 'install', 'arduino:avr')) -ne 0) { throw 'core install falhou' }

    $placas = @('arduino:avr:uno', 'arduino:avr:nano:cpu=atmega328old', 'arduino:avr:nano')
    if ((Rodar 'compilando' @('compile', '--fqbn', $placas[0], '--output-dir', $build, $sketch)) -ne 0) { throw 'compilação falhou' }

    Write-Host '== parando o servidor (libera a porta serial)'
    Stop-ScheduledTask SofosServidor -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object CommandLine -like '*uvicorn*' |
        ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force } catch {} }
    $servidorParado = $true
    Start-Sleep -Seconds 3

    # Uno (optiboot, 115200) primeiro; clones com bootloader antigo de Nano
    # respondem a 57600 — tenta na ordem até um sincronizar.
    $gravou = $false
    foreach ($placa in $placas) {
        if ($placa -ne $placas[0]) {
            if ((Rodar "compilando pra $placa" @('compile', '--fqbn', $placa, '--output-dir', $build, $sketch)) -ne 0) { continue }
        }
        if ((Rodar "gravando como $placa" @('upload', '-p', $porta, '--fqbn', $placa, '--input-dir', $build)) -eq 0) {
            Write-Host "GRAVADO com $placa"
            $gravou = $true
            break
        }
    }
    if (-not $gravou) { throw 'nenhuma placa sincronizou — o programa antigo continua no Arduino' }
}
catch {
    Write-Host "ERRO: $_"
}
finally {
    if ($servidorParado) {
        Write-Host '== subindo o servidor de novo'
        Start-ScheduledTask SofosServidor
        $ok = $false
        foreach ($i in 1..40) {
            if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) { $ok = $true; break }
            Start-Sleep 2
        }
        Write-Host "servidor no ar: $ok"
    }
    Write-Host "FIM $(Get-Date -Format s)"
    Stop-Transcript | Out-Null
}
