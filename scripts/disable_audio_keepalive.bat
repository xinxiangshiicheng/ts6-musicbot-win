@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "New-Item -ItemType File -Force -Path '%~dp0rdp_audio_keepalive.disabled' | Out-Null"
echo MusicBot RDP audio keep-alive is DISABLED.
echo This emergency switch does not require administrator rights.
pause
