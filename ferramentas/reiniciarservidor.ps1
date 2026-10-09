# Reinicia o uvicorn do app.py (pra pegar mudanças de código no /mobile).
# Só derruba o processo: o loop da tarefa agendada "SofosServidor"
# (autostart/servidor_loop.ps1) sobe de novo sozinho em ~15s.
# Nome só com letras de propósito — dá pra chamar pelo Remote Desktop
# mesmo com o layout de teclado trocado (ABNT2 x US):
#   cd ferramentas
#   powershell -ExecutionPolicy Bypass -File reiniciarservidor.ps1

# O servidor roda da cópia em C:\SofosData\app (fora do OneDrive), não
# desta pasta: antes de reiniciar, copiar o código novo pra lá a partir
# do PC principal (robocopy ... \desktop-4e7td12...\SofosData\app /E).

# Pela porta, não pela linha de comando: se o servidor roda como outro
# usuário/elevado, o CommandLine vem vazio e o filtro não acha nada.
$pids = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue |
    Select-Object -ExpandProperty OwningProcess -Unique
if (-not $pids) { Write-Host 'Nada escutando na 8000.' }
foreach ($id in $pids) {
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$id"
    Write-Host "Parando PID $id ($($proc.Name)) $($proc.CommandLine)"
    try { Stop-Process -Id $id -Force -ErrorAction Stop }
    catch {
        # No notebook o uvicorn vem da tarefa "SofosServidor" rodando em
        # outra sessão de logon (Acesso negado no Stop-Process direto).
        # Parar/iniciar a própria tarefa derruba a árvore toda junto.
        Write-Host "Stop-Process negado no PID ${id} - reiniciando a tarefa SofosServidor"
        try {
            Stop-ScheduledTask -TaskName 'SofosServidor' -ErrorAction Stop
            Start-Sleep -Seconds 3
            Start-ScheduledTask -TaskName 'SofosServidor' -ErrorAction Stop
        } catch { Write-Host "FALHOU reiniciar a tarefa: $($_.Exception.Message)"; exit 1 }
    }
}
Start-Sleep -Seconds 3
if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) {
    Write-Host 'Porta 8000 ainda ocupada logo depois de parar - algo mais esta segurando.'
}

Write-Host 'Esperando o loop subir de novo...'
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 2
    if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) {
        Write-Host 'SERVIDOR OK na porta 8000'
        exit 0
    }
}
Write-Host 'SERVIDOR NAO VOLTOU em 60s - ver %LOCALAPPDATA%\Sofos\servidor.log'
exit 1
