@echo off
chcp 65001 >nul 2>&1
cd /d "%~dp0"
title PLRK Bot - diagnostika

if not exist "venv\Scripts\activate.bat" (
    echo Snachala zapustite install.bat
    pause
    exit /b 1
)

call venv\Scripts\activate.bat
python diagnose.py
echo.
pause
