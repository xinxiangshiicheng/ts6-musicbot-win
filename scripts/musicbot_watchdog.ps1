param([switch]$BotOnly)
$ErrorActionPreference = 'Stop'

$taskName = 'MusicBot_Background'
$logPath = Join-Path $PSScriptRoot 'musicbot_watchdog.log'
$serverRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$serverExe = Join-Path $serverRoot 'tsserver.exe'

try {
    $server = Get-Process -Name 'tsserver' -ErrorAction SilentlyContinue
    if (-not $BotOnly -and -not $server) {
        $serverArgs = @(
            '--query-ssh-enable', '--query-ssh-port', '10012',
            '--query-http-enable', '--query-http-port', '10081'
        )
        $started = Start-Process -FilePath $serverExe -ArgumentList $serverArgs `
            -WorkingDirectory $serverRoot -WindowStyle Hidden -PassThru
        Add-Content -LiteralPath $logPath -Encoding UTF8 -Value (
            '{0:yyyy-MM-dd HH:mm:ss} restarted tsserver (pid: {1})' -f `
                (Get-Date), $started.Id
        )
        Start-Sleep -Seconds 5
    }

    $task = Get-ScheduledTask -TaskName $taskName -ErrorAction Stop
    if ($BotOnly -and ($task.Description -ne ('TS6 agent v1 ' + (Split-Path $PSScriptRoot -Parent)))) {
        throw 'Background task belongs to another deployment'
    }
    if ($task.State -eq 'Ready') {
        Start-ScheduledTask -TaskName $taskName
        Add-Content -LiteralPath $logPath -Encoding UTF8 -Value (
            '{0:yyyy-MM-dd HH:mm:ss} restarted {1} (previous state: {2})' -f `
                (Get-Date), $taskName, $task.State
        )
    }
} catch {
    Add-Content -LiteralPath $logPath -Encoding UTF8 -Value (
        '{0:yyyy-MM-dd HH:mm:ss} ERROR {1}' -f (Get-Date), $_.Exception.Message
    )
    exit 1
}
