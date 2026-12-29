@echo off
cd /d "%~dp0"
where pwsh >nul 2>nul
if errorlevel 1 goto use_ps5
pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_stack.ps1"
goto finish
:use_ps5
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_stack.ps1"
:finish
start "" "http://127.0.0.1:8000"
echo.
echo ZaoXiang Studio is running in the background.
echo You can close this window now - services will keep running.
echo To stop services, use app GUI launcher and click Stop.
pause
