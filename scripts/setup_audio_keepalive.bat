@echo off
setlocal

fltmc.exe >nul 2>&1
if errorlevel 1 (
    echo Requesting administrator rights...
    powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    if errorlevel 1 (
        echo [ERROR] Could not request administrator rights.
        pause
        exit /b 1
    )
    exit /b 0
)

echo Installing MusicBot RDP audio keep-alive task...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_audio_keepalive.ps1" -RequireAdmin
if errorlevel 1 (
    echo.
    echo [ERROR] Installation or SYSTEM verification failed.
    pause
    exit /b 1
)
echo.
echo [OK] Installed as SYSTEM. Closing RDP normally will move the music session to console.
echo Log: %~dp0rdp_audio_keepalive.log
pause
