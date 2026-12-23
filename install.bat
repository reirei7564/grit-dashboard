@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    rem Prefer the Python launcher (py) which is not affected by the Microsoft Store alias.
    where py >nul 2>&1 && (py -3 -m venv .venv) || (python -m venv .venv)
)
if not exist ".venv\Scripts\python.exe" (
    echo Python virtual environment could not be created. Install Python 3.11+ from python.org.
    if not "%~1"=="nopause" pause
    exit /b 1
)
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo Dependency installation failed.
    if not "%~1"=="nopause" pause
    exit /b 1
)
if not exist ".env" copy ".env.example" ".env"
echo.
echo Installation finished. Edit .env and set RCON_PASSWORD before running run_dashboard.bat.
if not "%~1"=="nopause" pause
