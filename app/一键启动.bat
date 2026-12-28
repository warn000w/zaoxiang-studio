@echo off
cd /d "%~dp0"
for %%f in ("%~dp0*.ps1") do (
  pwsh -NoProfile -ExecutionPolicy Bypass -File "%%f"
  if errorlevel 1 powershell -NoProfile -ExecutionPolicy Bypass -File "%%f"
)
if errorlevel 1 (
  echo.
  echo Panel failed to start. Press any key to close.
  pause
)
