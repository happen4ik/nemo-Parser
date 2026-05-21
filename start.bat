@echo off
title Nemo B2B - Start
color 0F
cd /d "%~dp0"

echo.
echo  Nemo B2B - Starting all components
echo  =====================================
echo  1. Server  ^(web + NBK currency^)
echo  2. Agent   ^(all suppliers^)
echo  =====================================
echo.

start "Nemo B2B - Server"    cmd /k "server.bat"
timeout /t 3 /nobreak > nul
start "Nemo B2B - Agent"     cmd /k "agent.bat"

echo  Done! All windows opened.
echo.
timeout /t 3 /nobreak > nul
exit
