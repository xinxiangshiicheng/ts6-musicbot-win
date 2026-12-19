[CmdletBinding()]
param(
    [ValidateSet('status','install','remove','start','stop')]
    [string]$Action = 'status',
    [switch]$Background,
    [switch]$Watchdog,
    [switch]$KeepAlive,
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$marker = "TS6 agent v1 $root"
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$admin = ([Security.Principal.WindowsPrincipal]::new($identity)).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
$names = @('MusicBot_Background','MusicBot_Watchdog','MusicBot_AudioKeepAlive')
$selected = @()
if ($Background) { $selected += $names[0] }
if ($Watchdog) { $selected += $names[1] }
if ($KeepAlive) { $selected += $names[2] }
$report = [ordered]@{schema=1; ok=$false; action=$Action; dry_run=[bool]$DryRun; admin=$admin; changed=@()}
function Get-BotTasks {
    $result = @{}
    foreach ($task in (Get-ScheduledTask -TaskPath '\' -ErrorAction Stop)) {
        if ($task.TaskName -in $names) { $result[$task.TaskName] = $task }
    }
    return $result
}
function Get-Summary($tasks) {
    foreach ($name in $names) {
        $task = $tasks[$name]
        $state = if ($task) { [string]$task.State } else { 'Absent' }
        [ordered]@{name=$name; state=$state; managed=[bool]($task -and $task.Description -eq $marker)}
    }
}
function Add-BotTask($name) {
    if ($name -eq $names[2]) {
        & "$PSScriptRoot\setup_audio_keepalive.ps1" -Managed -RequireAdmin *> $null
        return
    }
    $principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    if ($name -eq $names[0]) {
        $exec = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\wscript.exe" -Argument ('//B //Nologo "' + $PSScriptRoot + '\run_hidden_wait.vbs" bot') -WorkingDirectory $root
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
    } else {
        $exec = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Argument ('-NoProfile -NonInteractive -WindowStyle Hidden -File "' + $PSScriptRoot + '\musicbot_watchdog.ps1" -BotOnly') -WorkingDirectory $root
        $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 2)
    }
    Register-ScheduledTask -TaskName $name -Action $exec -Principal $principal -Trigger $trigger -Settings $settings -Description $marker -ErrorAction Stop | Out-Null
}
try {
    $failure = 'task_inventory_failed'
    $existing = Get-BotTasks
    $report.tasks = @(Get-Summary $existing)
    if ($Action -ne 'status') {
        $failure = 'select_tasks'
        if (!$selected.Count) { throw $failure }
        $failure = 'ownership_conflict'
        foreach ($name in $selected) {
            if ($existing[$name] -and $existing[$name].Description -ne $marker) { throw $failure }
        }
        $failure = 'background_required'
        if ($Watchdog -and $Action -in @('install','start') -and !$Background -and
            $existing[$names[0]].Description -ne $marker) { throw $failure }
        if ($Background -and $Action -in @('remove','stop') -and !$Watchdog -and $existing[$names[1]]) { throw $failure }
        $failure = 'keepalive_event_only'
        if ($KeepAlive -and $Action -in @('start','stop')) { throw $failure }
        $failure = 'admin_required'
        if ($KeepAlive -and !$admin -and !$DryRun) { throw $failure }
        $failure = 'missing_runtime'
        if ($Action -in @('install','start') -and ($Background -or $Watchdog) -and !$DryRun) {
            if (!(Test-Path -LiteralPath "$root\.venv\Scripts\python.exe") -or !(Test-Path -LiteralPath "$root\.env")) { throw $failure }
        }
        if ($Action -in @('remove','stop')) { [array]::Reverse($selected) }
        $report.selected = $selected
        if (!$DryRun) {
            foreach ($name in $selected) {
                $failure = "task_action_failed_$name"
                $task = $existing[$name]
                if ($Action -eq 'install') {
                    if ($task) { continue }
                    Add-BotTask $name
                } elseif ($Action -eq 'remove') {
                    if (!$task) { continue }
                    if ($task.State -eq 'Running') { Stop-ScheduledTask -InputObject $task }
                    Unregister-ScheduledTask -InputObject $task -Confirm:$false
                } elseif ($Action -eq 'start') {
                    if (!$task) { throw $failure }
                    if ($task.State -eq 'Running') { continue }
                    if ($task.State -eq 'Disabled') { Enable-ScheduledTask -InputObject $task | Out-Null }
                    Start-ScheduledTask -InputObject $task
                } else {
                    if (!$task -or $task.State -eq 'Disabled') { continue }
                    Disable-ScheduledTask -InputObject $task | Out-Null
                    Stop-ScheduledTask -InputObject $task
                }
                $report.changed += $name
            }
            $after = Get-BotTasks
            $report.tasks = @(Get-Summary $after)
            foreach ($name in $selected) {
                $failure = "verification_failed_$name"
                if ($Action -eq 'remove' -and $after[$name]) { throw $failure }
                if ($Action -in @('install','start') -and $after[$name].Description -ne $marker) { throw $failure }
            }
        }
    }
    $report.ok = $true
} catch {
    $report.error = $failure
}
$report | ConvertTo-Json -Depth 5 -Compress
if (!$report.ok) { exit 2 }
