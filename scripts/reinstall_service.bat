@echo off
echo ========================================
echo   MusicBot Service Reinstall
echo ========================================
echo.
echo This will remove the old (broken) service
echo and install a working one.
echo.
echo Requires Administrator access.
echo.
pause

:: Remove old tasks
schtasks /delete /tn "MusicBot_Background" /f >nul 2>&1
schtasks /delete /tn "MusicBot_AudioKeepAlive" /f >nul 2>&1
echo [OK] Old tasks removed

:: Get current user
for /f "tokens=*" %%a in ('echo %USERNAME%') do set CURUSER=%%a

:: Create new task running as current user
schtasks /create /tn "MusicBot_Background" /tr "\"%~dp0..\start_silent.bat\"" /sc onlogon /rl highest /ru "%CURUSER%" /f

if errorlevel 1 (
    echo.
    echo [ERROR] Failed! Run this as Administrator!
    pause
    exit /b 1
)

echo.
echo [OK] Installed as user: %CURUSER%
echo.
echo Start now? (y/n)
set /p CHOICE=
if /i "%CHOICE%"=="y" (
    schtasks /run /tn "MusicBot_Background"
    echo [OK] Bot starting... check bot\runtime.log
)

echo.
pause
