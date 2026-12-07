@echo off
cd /d "%~dp0"
title Sofos - WhatsApp

rem Node portatil do notebook (autostart\instalar_notebook.ps1), se houver.
if exist "C:\SofosData\node\node.exe" set "PATH=C:\SofosData\node;%PATH%"
where node >nul 2>nul
if errorlevel 1 (
    echo  Node.js nao encontrado. Instale em https://nodejs.org e rode de novo.
    pause
    exit /b 1
)

rem Usa o Chrome/Edge ja instalado, sem baixar outro navegador.
set PUPPETEER_SKIP_DOWNLOAD=1
if not exist "node_modules\whatsapp-web.js" (
    call npm install
    if errorlevel 1 (
        echo  Falha ao instalar as dependencias.
        pause
        exit /b 1
    )
)

:de_novo
node index.js
echo  A ponte parou. Tentando de novo em 30 segundos (feche a janela pra desligar).
timeout /t 30 >nul
goto de_novo
