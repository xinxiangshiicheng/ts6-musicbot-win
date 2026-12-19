[CmdletBinding()]
param(
    [switch]$RequireAdmin,
    [switch]$Managed
)

$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
$isAdmin = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($RequireAdmin -and -not $isAdmin) {
    throw 'Administrator elevation was not obtained; refusing to install a limited task.'
}

$taskName = 'MusicBot_AudioKeepAlive'
$worker = (Resolve-Path (Join-Path $PSScriptRoot 'keep_session_alive.ps1')).Path
if ($Managed) {
    if (-not $isAdmin) { throw 'Administrator required' }
    $safeDir = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'TS6MusicBotKeepAlive'
    if (-not (Test-Path -LiteralPath $safeDir)) {
        New-Item -ItemType Directory -Path $safeDir -ErrorAction Stop | Out-Null
    }
    if ((Get-Item -LiteralPath $safeDir).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Unsafe worker directory'
    }
    $target = Join-Path $safeDir 'keep_session_alive.ps1'
    if (Test-Path -LiteralPath $target) {
        if ((Get-FileHash -LiteralPath $target).Hash -ne (Get-FileHash -LiteralPath $worker).Hash) {
            throw 'Existing worker differs'
        }
    } else {
        [IO.File]::Copy($worker, $target, $false)
    }
    $worker = $target
}
$escapedWorker = [Security.SecurityElement]::Escape($worker)
$escapedUser = [Security.SecurityElement]::Escape($identity.Name)
$taskUser = if ($isAdmin) { 'S-1-5-18' } else { $escapedUser }
$logonXml = if ($isAdmin) { '' } else { '<LogonType>InteractiveToken</LogonType>' }
$runLevel = if ($isAdmin) { 'HighestAvailable' } else { 'LeastPrivilege' }

# Event 24 contains the actual disconnected RDP SessionID.  ValueQueries makes
# that value available to ExecAction as $(SessionId).
$xmlTemplate = @'
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Move the TeamSpeak music session to console after RDP disconnect so VB-CABLE stays active.</Description>
  </RegistrationInfo>
  <Triggers>
    <EventTrigger>
      <Enabled>true</Enabled>
      <Subscription>&lt;QueryList&gt;&lt;Query Id="0" Path="Microsoft-Windows-TerminalServices-LocalSessionManager/Operational"&gt;&lt;Select Path="Microsoft-Windows-TerminalServices-LocalSessionManager/Operational"&gt;*[System[EventID=24]]&lt;/Select&gt;&lt;/Query&gt;&lt;/QueryList&gt;</Subscription>
      <ValueQueries>
        <Value name="SessionId">Event/UserData/EventXML/SessionID</Value>
      </ValueQueries>
    </EventTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>__TASK_USER__</UserId>
      __LOGON_XML__
      <RunLevel>__RUN_LEVEL__</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT2M</ExecutionTimeLimit>
    <Priority>4</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe</Command>
      <Arguments>-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "__WORKER__" -SessionId "$(SessionId)" -FromEvent</Arguments>
    </Exec>
  </Actions>
</Task>
'@

$xml = $xmlTemplate.Replace('__WORKER__', $escapedWorker)
$xml = $xml.Replace('__TASK_USER__', $taskUser)
$xml = $xml.Replace('__LOGON_XML__', $logonXml)
$xml = $xml.Replace('__RUN_LEVEL__', $runLevel)
if ($Managed) {
    $marker = [System.Security.SecurityElement]::Escape('TS6 agent v1 ' + (Split-Path $PSScriptRoot -Parent))
    $xml = $xml.Replace('Move the TeamSpeak music session to console after RDP disconnect so VB-CABLE stays active.', $marker)
    $xml = $xml.Replace('-FromEvent</Arguments>', '-FromEvent -OwnerSid ' + $identity.User.Value + '</Arguments>')
    Register-ScheduledTask -TaskName $taskName -Xml $xml -ErrorAction Stop | Out-Null
} else {
    Register-ScheduledTask -TaskName $taskName -Xml $xml -Force | Out-Null
}

$task = Get-ScheduledTask -TaskName $taskName
$info = Get-ScheduledTaskInfo -TaskName $taskName
if ($RequireAdmin -and (
        $task.Principal.UserId -notin @('SYSTEM', 'S-1-5-18') -or
        $task.Principal.LogonType -ne 'ServiceAccount' -or
        $task.Principal.RunLevel -ne 'Highest'
    )) {
    throw "Task verification failed: User=$($task.Principal.UserId), LogonType=$($task.Principal.LogonType), RunLevel=$($task.Principal.RunLevel)"
}
Write-Host "Installed $taskName"
Write-Host "State: $($task.State); last result: $($info.LastTaskResult)"
Write-Host "Principal: $($task.Principal.UserId) ($($task.Principal.LogonType), $($task.Principal.RunLevel), admin=$isAdmin)"
Write-Host "Trigger: TerminalServices-LocalSessionManager/Operational Event ID 24"
Write-Host "Worker: $worker"
