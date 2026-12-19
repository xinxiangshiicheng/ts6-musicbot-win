@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "Remove-Item -Force -ErrorAction SilentlyContinue -LiteralPath '%~dp0rdp_audio_keepalive.disabled'"
echo MusicBot RDP audio keep-alive is ENABLED.
pause
