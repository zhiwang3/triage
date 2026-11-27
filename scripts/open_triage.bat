@echo off
cd /d "%~dp0.."

netstat -ano | findstr /R ":8765 .*LISTENING" >nul 2>nul
if errorlevel 1 (
    start /min "TriageServer" "%~dp0..\.venv\Scripts\python.exe" -m triage serve
    timeout /t 2 /nobreak >nul
)

start "" "http://127.0.0.1:8765/?window=all"
