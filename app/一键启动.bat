@echo off
cd /d "%~dp0"
where pwsh >nul 2>nul
if errorlevel 1 goto run_ps5
pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0启动与清理.ps1"
goto after_run
:run_ps5
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0启动与清理.ps1"
:after_run
if errorlevel 1 (
  echo Panel failed to start. Press any key to close.
  pause
)
