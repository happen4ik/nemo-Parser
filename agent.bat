@echo off
chcp 65001 > nul
title Nemo B2B - Agent
color 0B
cd /d "%~dp0.."

:loop
echo [Nemo B2B] Starting universal agent...
python auto_agent_universal.py
echo.
echo [Nemo B2B] Agent stopped. Restarting in 30 sec...
timeout /t 30 /nobreak > nul
goto loop
