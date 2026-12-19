# audio_keepalive.ps1 - Runs at RDP disconnect to keep session alive
# Redirects the disconnected session to console (keeps audio devices online)
$sessionId = (Get-Process -Id $PID).SessionId
tscon $sessionId /dest:console 2>$null
