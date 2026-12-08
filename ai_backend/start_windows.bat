@echo off
setlocal
cd /d "%~dp0\.."

if not exist "ai_backend\.venv\Scripts\python.exe" (
  echo [JARVIS AI] Creating Python virtual environment in ai_backend\.venv ...
  python -m venv ai_backend\.venv
  if errorlevel 1 (
    echo [JARVIS AI] Failed to create virtual environment. Ensure Python 3.10-3.12 is installed.
    exit /b 1
  )
)

"ai_backend\.venv\Scripts\python.exe" -c "import uvicorn, fastapi" 2>nul
if errorlevel 1 (
  echo [JARVIS AI] Missing Python dependencies in ai_backend\.venv.
  echo [JARVIS AI] Install manually with:
  echo   ai_backend\.venv\Scripts\pip.exe install -r ai_backend\requirements.txt
  exit /b 1
)

echo [JARVIS AI] Starting local FastAPI AI backend on http://127.0.0.1:8000 ...
"ai_backend\.venv\Scripts\python.exe" -m uvicorn ai_backend.app:app --host 127.0.0.1 --port 8000
