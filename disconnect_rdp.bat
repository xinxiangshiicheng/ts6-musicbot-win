@echo off
echo ========================================
echo   Safe RDP Disconnect
echo   (keeps audio devices alive)
echo ========================================
echo.
echo This disconnects RDP WITHOUT locking desktop.
echo The bot and audio will keep running.
echo.
echo To reconnect: just open RDP again as usual.
echo.
pause
for /f "tokens=3" %%a in ('query session %USERNAME% 2^>nul ^| findstr /i "rdp-tcp"') do (
    tscon %%a /dest:console
)
echo Done. You can close this window.
