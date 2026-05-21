@echo off
chcp 65001 > nul
title Nemo B2B - User Management
color 0F
cd /d "%~dp0.."

python create_user.py
pause
