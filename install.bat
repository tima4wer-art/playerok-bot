@echo off
chcp 65001 >nul 2>&1
cd /d "%~dp0"

echo.
echo ========================================
echo   PLRK Bot - ustanovka (Windows)
echo ========================================
echo.

set "PY=python"
where python >nul 2>&1
if errorlevel 1 set "PY=py -3"
where python >nul 2>&1
if errorlevel 1 where py >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python ne naiden. Ustanovite Python 3.11+ s python.org
    echo Otmette "Add python.exe to PATH" pri ustanovke.
    pause
    exit /b 1
)

%PY% --version

if not exist "venv\Scripts\activate.bat" (
    echo Sozdayu venv...
    if exist "venv\" rmdir /s /q "venv"
    %PY% -m venv venv
    if errorlevel 1 (
        echo [ERROR] Ne udalos sozdat venv.
        pause
        exit /b 1
    )
)

call venv\Scripts\activate.bat
python -m pip install --upgrade pip -q
pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Ne udalos ustanovit zavisimosti.
    pause
    exit /b 1
)

if not exist ".env" (
    if exist ".env.example" (
        copy /Y ".env.example" ".env" >nul
        echo Sozdan .env - zapolnite sekrety pered zapuskom.
    )
)

if not exist "config.json" (
    if exist "config.example.json" (
        copy /Y "config.example.json" "config.json" >nul
        echo Sozdan config.json iz primera.
    )
)

if not exist "data\" mkdir "data"
if not exist "data\users\" mkdir "data\users"

echo.
echo [OK] Ustanovka zavershena.
echo.
echo   1. Zapolnite .env: BOT_TOKEN, ADMIN_IDS, ENCRYPTION_KEY
echo   2. Zapusk: start.bat
echo   3. Diagnostika: diagnose.bat
echo.
pause
