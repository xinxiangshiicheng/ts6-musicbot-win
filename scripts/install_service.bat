@echo off
echo ========================================
echo   MusicBot Background Service Setup
echo ========================================
echo.
echo This installs the bot to run at login,
echo independent of RDP sessions.
echo Audio will NOT die when you disconnect RDP.
echo.
echo Requires Administrator access.
echo.
pause

:: Get current username
for /f "tokens=*" %%a in ('echo %USERNAME%') do set CURUSER=%%a

:: Delete old task if exists
schtasks /delete /tn "MusicBot_Background" /f >nul 2>&1

:: Create task to run at user logon (not as SYSTEM)
schtasks /create /tn "MusicBot_Background" /tr "\"%~dp0..\start_silent.bat\"" /sc onlogon /rl highest /ru "%CURUSER%" /f

if errorlevel 1 (
    echo.
    echo [ERROR] Failed. Run this as Administrator!
    pause
    exit /b 1
)

echo.
echo [OK] Installed! Bot starts when you log in.
echo.
echo To start NOW:  schtasks /run /tn "MusicBot_Background"
echo To stop:       Stop only the bot process in Task Manager
echo To uninstall:  schtasks /delete /tn "MusicBot_Background" /f
echo Log file:      bot\runtime.log
echo.
pause
