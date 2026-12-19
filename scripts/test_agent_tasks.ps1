# Run in a new Windows PowerShell process. Scheduler writes are simulated in memory.
$ErrorActionPreference = 'Stop'
$entry = Join-Path $PSScriptRoot 'agent_tasks.ps1'
Import-Module ScheduledTasks -ErrorAction Stop
$inventory = @{}
function Get-ScheduledTask { $inventory.Values }
function Test-Path {
    param($LiteralPath)
    if ($LiteralPath -match '(python[.]exe|[.]env)$') { return $true }
    Microsoft.PowerShell.Management\Test-Path -LiteralPath $LiteralPath
}
function Register-ScheduledTask {
    param($TaskName,$Action,$Principal,$Trigger,$Settings,$Description)
    if ($inventory.ContainsKey($TaskName)) { throw 'duplicate' }
    $inventory[$TaskName] = [pscustomobject]@{TaskName=$TaskName;Description=$Description;State='Ready';Exec=$Action}
}
function Start-ScheduledTask { param($InputObject) $InputObject.State = 'Running' }
function Disable-ScheduledTask { param($InputObject) $InputObject.State = 'Disabled' }
function Enable-ScheduledTask { param($InputObject) $InputObject.State = 'Ready' }
function Stop-ScheduledTask { param($InputObject) }
function Unregister-ScheduledTask { param($InputObject,$Confirm) $inventory.Remove($InputObject.TaskName) }
function Invoke-Simulation($verb, $count) {
    foreach ($cmd in 'Get','Register','Unregister','Stop','Start','Disable','Enable') {
        if ((Get-Command "$cmd-ScheduledTask").ScriptBlock.File -ne $PSCommandPath) { throw "Missing mock $cmd" }
    }
    $r = & $entry $verb -Background -Watchdog | ConvertFrom-Json
    if (!$r.ok -or $r.changed.Count -ne $count) { throw ($r | ConvertTo-Json -Depth 5) }
}
$r = & $entry install -Background -Watchdog -KeepAlive -DryRun | ConvertFrom-Json
if (!$r.ok -or $inventory.Count) { throw 'dry run' }
Invoke-Simulation install 2
Invoke-Simulation install 0
if ($inventory['MusicBot_Watchdog'].Exec.Arguments -notmatch '-BotOnly') { throw 'server guard' }
Invoke-Simulation start 2
Invoke-Simulation stop 2
Invoke-Simulation start 2
Invoke-Simulation remove 2
Invoke-Simulation remove 0
if ($inventory.Count) { throw 'cleanup' }
$inventory['MusicBot_Background'] = [pscustomobject]@{TaskName='MusicBot_Background';Description='external';State='Ready'}
$r = & $entry remove -Background | ConvertFrom-Json
if ($r.error -ne 'ownership_conflict' -or $inventory.Count -ne 1) { throw 'ownership' }
Write-Output 'Scheduler simulation passed'
exit 0
