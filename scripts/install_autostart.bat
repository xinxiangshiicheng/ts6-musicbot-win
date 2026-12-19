@echo off
echo ========================================
echo   MusicBot Autostart Setup
echo ========================================
echo.
echo This creates a shortcut in the Windows Startup folder
echo so the bot starts automatically when you log in.
echo Audio works even when RDP is disconnected.
echo.
echo Requires Administrator access.
echo.

:: Create VBS script to make shortcut
set "BOTDIR=%~dp0.."
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "VBS=%TEMP%\create_bot_shortcut.vbs"

(
echo Set oWS = WScript.CreateObject("WScript.Shell"^)
echo Set oLink = oWS.CreateShortcut("%STARTUP%\MusicBot.lnk"^)
echo oLink.TargetPath = "%BOTDIR%\start_silent.bat"
echo oLink.WorkingDirectory = "%BOTDIR%"
echo oLink.WindowStyle = 7
echo oLink.Description = "TS6 Music Bot"
echo oLink.Save
) > "%VBS%"
cscript //nologo "%VBS%"
del "%VBS%"

if exist "%STARTUP%\MusicBot.lnk" (
    echo [OK] Shortcut created in Startup folder!
    echo.
    echo The bot will start automatically on next login.
    echo.
    echo To start NOW:
    echo   Double-click start_silent.bat
    echo.
    echo To stop:
    echo   Stop only the bot process in Task Manager
    echo.
    echo To uninstall:
    echo   del "%STARTUP%\MusicBot.lnk"
) else (
    echo [ERROR] Failed to create shortcut.
    echo Run this as Administrator!
)
echo.
pause
