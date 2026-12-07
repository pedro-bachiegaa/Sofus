# Instala no notebook o que os lembretes de lugar e o aviso do WhatsApp
# precisam, e reinicia o servidor. Pode rodar de novo sem problema.
# Log em C:\SofosData\instalar.log.

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$app = 'C:\SofosData\app'
$log = 'C:\SofosData\instalar.log'
$versaoNode = 'v24.18.0'

function Log($msg) {
    $linha = "[{0:HH:mm:ss}] {1}" -f (Get-Date), $msg
    Write-Host $linha
    Add-Content $log $linha -Encoding UTF8
}

try {
    Log 'Instalando pyicloud...'
    $ErrorActionPreference = 'Continue'
    & 'C:\SofosVenv\Scripts\python.exe' -m pip install pyicloud 2>&1 | Select-Object -Last 2 | ForEach-Object { Log "  $_" }
    if ($LASTEXITCODE) { throw 'pip falhou' }
    $ErrorActionPreference = 'Stop'

    if (-not (Test-Path 'C:\SofosData\node\node.exe') -and -not (Get-Command node -ErrorAction SilentlyContinue)) {
        $nome = "node-$versaoNode-win-x64"
        $zip = Join-Path $env:TEMP "$nome.zip"
        Log "Baixando Node $versaoNode de nodejs.org..."
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest "https://nodejs.org/dist/$versaoNode/$nome.zip" -OutFile $zip -UseBasicParsing
        $somas = (Invoke-WebRequest "https://nodejs.org/dist/$versaoNode/SHASUMS256.txt" -UseBasicParsing).Content
        $esperado = (($somas -split "`n") -match "$nome.zip")[0].Split(' ')[0]
        if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $esperado) { throw 'download do Node corrompido' }
        Expand-Archive $zip 'C:\SofosData' -Force
        Rename-Item "C:\SofosData\$nome" 'node'
        Remove-Item $zip
    }
    if (Test-Path 'C:\SofosData\node\node.exe') { $env:Path = "C:\SofosData\node;$env:Path" }
    Log "Node: $(node --version)"

    Log 'Instalando a ponte do WhatsApp (npm)...'
    $env:PUPPETEER_SKIP_DOWNLOAD = '1'
    Set-Location "$app\whatsapp"
    $ErrorActionPreference = 'Continue'
    & npm.cmd install 2>&1 | Select-Object -Last 3 | ForEach-Object { Log "  $_" }
    if ($LASTEXITCODE) { throw 'npm falhou' }
    $ErrorActionPreference = 'Stop'

    Log 'Colocando a ponte na inicializacao do Windows...'
    $atalho = (New-Object -ComObject WScript.Shell).CreateShortcut(
        (Join-Path ([Environment]::GetFolderPath('Startup')) 'Sofos WhatsApp.lnk'))
    $atalho.TargetPath = "$app\whatsapp\INICIAR.bat"
    $atalho.WorkingDirectory = "$app\whatsapp"
    $atalho.WindowStyle = 7  # minimizada
    $atalho.Save()

    Log 'Reiniciando o servidor...'
    & "$app\reiniciar.ps1"
    Log (Get-Content C:\SofosData\reiniciar.log -Raw).Trim()
    Log 'PRONTO'
} catch {
    Log "ERRO: $_"
}
