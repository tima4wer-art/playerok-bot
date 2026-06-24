@echo off
chcp 65001 >nul 2>&1
cd /d "%~dp0"
title PLRK Bot

if not exist ".env" (
    echo.
    echo [ERROR] Fail .env ne naiden.
    echo Zapustite install.bat ili skopiruyte .env.example v .env
    echo.
    pause
    exit /b 1
)

if not exist "venv\Scripts\activate.bat" (
    echo.
    echo [ERROR] venv ne naiden. Snachala zapustite install.bat
    echo.
    pause
    exit /b 1
)

call venv\Scripts\activate.bat

if not exist "config.json" (
    if exist "config.example.json" (
        copy /Y "config.example.json" "config.json" >nul
    )
)

python setup_cli.py --check-only >nul 2>&1
if errorlevel 1 (
    echo.
    echo Pervichnaya nastrojka: cookies, proksi/VPN, Vexboost...
    echo.
    python setup_cli.py
    if errorlevel 1 (
        pause
        exit /b 1
    )
)

echo.
echo Zapusk bota... Ostanovka: Ctrl+C
echo.
python main.py
echo.
if errorlevel 1 (
    echo Bot zaversilsya s oshibkoj.
    pause
)
