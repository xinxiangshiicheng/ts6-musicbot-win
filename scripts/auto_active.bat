@echo off
setlocal

rem Compatibility entry point for the legacy disconnect task.
rem Session transitions are handled ONLY by MusicBot_AudioKeepAlive.
rem Restarting VB-CABLE here invalidates both the bot and TeamSpeak audio handles,
rem including on console-to-RDP reconnects. Never reset devices or call tscon here.
set "LOG=%~dp0audio_endpoint_recovery.log"
echo [%date% %time%] Legacy task ignored; MusicBot_AudioKeepAlive owns session recovery>>"%LOG%"

exit /b 0
