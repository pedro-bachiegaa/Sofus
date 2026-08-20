@echo off
setlocal
cd /d "%~dp0"
title Sofos - Servidor Remoto

echo.
echo  Iniciando o servidor do Sofos, acessivel pela rede (Tailscale)...
echo  Acesse pelo celular em: http://100.68.70.18:8000/mobile
echo  (Para ENCERRAR, feche esta janela)
echo.

"venv\Scripts\python.exe" -m uvicorn app:app --host 0.0.0.0 --port 8000

pause
