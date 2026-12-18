# Registra a tarefa agendada "SofosServidor", que roda servidor_loop.ps1.
#
#   Notebook (PowerShell como Administrador):
#       .\autostart\instalar_autostart.ps1 -Notebook
#     Sobe na inicialização do Windows, mesmo sem ninguém logado (pede a
#     senha da conta numa janela, pra tarefa poder rodar sem login), e
#     impede o notebook de dormir na tomada / com a tampa fechada.
#
#   PC principal (PowerShell comum):
#       .\autostart\instalar_autostart.ps1
#     Sobe ao fazer logon (sessão interativa — a webcam precisa disso).
#
#   PC principal, renovação do certificado do Tailscale (PowerShell comum):
#       .\autostart\instalar_autostart.ps1 -Certificado
#     Tarefa SofosCertificado: roda renovar_certificado.ps1 todo domingo
#     (ou assim que o PC ligar, se estava desligado na hora).

param([switch]$Notebook, [switch]$Certificado, [switch]$Widget)

$ErrorActionPreference = 'Stop'

if ($Widget) {
    # Tarefa SofosWidget: abre o widget (janela desktop) ao fazer logon, sem
    # janela de console. Sessão interativa — precisa de tela e microfone.
    $script = Join-Path $PSScriptRoot 'iniciar_widget.ps1'
    $acaoW = New-ScheduledTaskAction -Execute 'conhost.exe' `
        -Argument "--headless powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""
    $usuarioW = "$env:USERDOMAIN\$env:USERNAME"
    $quemW = New-ScheduledTaskPrincipal -UserId $usuarioW -LogonType Interactive -RunLevel Limited
    $cfgW = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName 'SofosWidget' -Action $acaoW -Principal $quemW -Settings $cfgW `
        -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $usuarioW) -Force | Out-Null
    Write-Host "Tarefa SofosWidget registrada (abre ao fazer logon). Log: $env:LOCALAPPDATA\Sofos\widget.log"
    return
}

if ($Certificado) {
    $script = Join-Path $PSScriptRoot 'renovar_certificado.ps1'
    $acaoCert = New-ScheduledTaskAction -Execute 'conhost.exe' `
        -Argument "--headless powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""
    $quem = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
    $cfgCert = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
    Register-ScheduledTask -TaskName 'SofosCertificado' -Action $acaoCert -Principal $quem -Settings $cfgCert `
        -Trigger (New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At 12:00) -Force | Out-Null
    Start-ScheduledTask -TaskName 'SofosCertificado'
    Write-Host "Tarefa SofosCertificado registrada e rodada. Log: $env:LOCALAPPDATA\Sofos\certificado.log"
    return
}
$loop = Join-Path $PSScriptRoot 'servidor_loop.ps1'
# conhost --headless: com o Windows Terminal como console padrão (Windows
# 11), -WindowStyle Hidden é ignorado e fica uma janela preta vazia; fechar
# ela derruba o servidor e o vigia abre de novo em 1 min (09/10).
$acao = New-ScheduledTaskAction -Execute 'conhost.exe' `
    -Argument "--headless powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$loop`""
$config = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -MultipleInstances IgnoreNew
$usuario = "$env:USERDOMAIN\$env:USERNAME"
# Vigia: se o loop morrer do nada (aconteceu várias vezes em 04/10, sem
# linha no log), a cada 1 min a tarefa tenta subir de novo — IgnoreNew faz
# isso não fazer nada enquanto o loop estiver vivo. StopAtDurationEnd vem
# ligado por padrão ("parar as tarefas em execução no fim da repetição") e
# não pode: a tarefa é o próprio servidor.
$vigia = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
$vigia.Repetition.StopAtDurationEnd = $false

if ($Notebook) {
    $admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
             ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $admin) { throw 'No notebook, rode este script num PowerShell como Administrador.' }

    # Servidor não pode dormir. Só na tomada (AC): na bateria continua
    # economizando normal.
    powercfg /change standby-timeout-ac 0
    powercfg /change hibernate-timeout-ac 0
    powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0
    powercfg /setactive SCHEME_CURRENT

    $cred = Get-Credential -UserName $usuario -Message 'Senha desta conta do Windows (pra tarefa rodar sem login)'
    if (-not $cred) { throw 'Cancelado.' }
    Register-ScheduledTask -TaskName 'SofosServidor' -Action $acao -Settings $config `
        -Trigger @((New-ScheduledTaskTrigger -AtStartup), $vigia) `
        -User $usuario -Password $cred.GetNetworkCredential().Password -RunLevel Limited -Force | Out-Null
} else {
    $principal = New-ScheduledTaskPrincipal -UserId $usuario -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName 'SofosServidor' -Action $acao -Settings $config `
        -Trigger @((New-ScheduledTaskTrigger -AtLogOn -User $usuario), $vigia) `
        -Principal $principal -Force | Out-Null
}

Start-ScheduledTask -TaskName 'SofosServidor'
Write-Host "Tarefa SofosServidor registrada e iniciada. Log: $env:LOCALAPPDATA\Sofos\servidor.log"
