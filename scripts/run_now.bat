@echo off
cd /d "%~dp0.."

set WIN=%1
if "%WIN%"=="" (
    for /f %%i in ('powershell -NoProfile -Command "$h=(Get-Date).Hour; if($h -lt 12){'morning'}elseif($h -lt 18){'noon'}else{'evening'}"') do set WIN=%%i
)

echo Running triage for window: %WIN% %2 %3
".\.venv\Scripts\python.exe" -m triage run --window %WIN% %2 %3
echo.
pause
