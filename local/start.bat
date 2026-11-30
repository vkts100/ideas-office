@echo off
REM Ideas Office - double-click to start (Windows)
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [setup] Creating Python environment...
  python -m venv .venv || (echo Python not found. Install Python 3.11 from python.org and tick "Add to PATH". & pause & exit /b 1)
  echo [setup] Installing packages, first time only, please wait...
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install flask pillow faster-whisper playwright
  ".venv\Scripts\python.exe" -m playwright install chromium
)

echo Starting Ideas Office at http://127.0.0.1:5050 ...
".venv\Scripts\python.exe" app.py
pause
