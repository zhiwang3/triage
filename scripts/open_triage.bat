@echo off
setlocal
cd /d "%~dp0.."

set "PORT=8765"
if exist "data\server.port" set /p PORT=<"data\server.port"

netstat -ano | findstr /R ":%PORT% .*LISTENING" >nul 2>nul
if errorlevel 1 (
    if exist "data\server.port" del /q "data\server.port" >nul 2>nul
    start /min "TriageServer" "%~dp0..\.venv\Scripts\python.exe" -m triage serve
    for /l %%i in (1,1,8) do (
        if exist "data\server.port" goto :got_port
        timeout /t 1 /nobreak >nul
    )
)

:got_port
if exist "data\server.port" set /p PORT=<"data\server.port"
start "" "http://127.0.0.1:%PORT%/?window=all"
