@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "Start-Process powershell.exe -Verb RunAs -Wait -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File ""%SCRIPT_DIR%setup_ts_qos.ps1""'"
if errorlevel 1 (
  echo Failed or cancelled. Please approve the UAC prompt and try again.
  pause
  exit /b 1
)
echo QoS setup finished.
pause
