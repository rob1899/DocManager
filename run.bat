@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment...
    py -3.14 -m venv .venv || python -m venv .venv
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)

set "URL=http://127.0.0.1:8765"

rem Background helper: poll the server until it answers (max 60 s), then open the browser.
start "" /b powershell -NoProfile -WindowStyle Hidden -Command "for ($i = 0; $i -lt 60; $i++) { try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 '%URL%/api/settings' | Out-Null; Start-Process '%URL%'; exit } catch { Start-Sleep -Seconds 1 } }"

".venv\Scripts\python.exe" -m docmanager
pause
