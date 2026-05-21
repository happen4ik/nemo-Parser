@echo off
chcp 65001 > nul
title Nemo B2B - Server
color 0A
cd /d "%~dp0.."

:loop
echo [Nemo B2B] Starting server...
python -m uvicorn main:app --host 0.0.0.0 --port 8000
echo.
echo [Nemo B2B] Server stopped. Restarting in 5 sec...
timeout /t 5 /nobreak > nul
goto loop
