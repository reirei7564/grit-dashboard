@echo off
title GRIT Dashboard
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [GRIT] Virtual environment not found. Running first-time install...
    call "%~dp0install.bat" nopause
    if not exist ".venv\Scripts\python.exe" (
        echo [GRIT] Install failed. See messages above.
        pause
        exit /b 1
    )
)

rem Reinstall packages automatically if any are missing (e.g. venv recreated).
".venv\Scripts\python.exe" -c "import fastapi, uvicorn, dotenv, psutil" >nul 2>&1
if errorlevel 1 (
    echo [GRIT] Installing missing Python packages...
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [GRIT] Package installation failed.
        pause
        exit /b 1
    )
)

if not exist ".env" (
    echo [GRIT] .env not found. Copy .env.example to .env and set RCON_PASSWORD.
    pause
    exit /b 1
)

rem Host/port are read from .env (DASHBOARD_HOST / DASHBOARD_PORT).
".venv\Scripts\python.exe" main.py
echo.
echo [GRIT] Dashboard stopped.
pause
