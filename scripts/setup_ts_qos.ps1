param(
    [switch]$Remove
)

$ErrorActionPreference = "Stop"
$policyName = "TeamSpeak Voice EF"

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
$isAdmin = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    throw "This script must be run as Administrator. Use setup_ts_qos.bat and approve the UAC prompt."
}

$existing = Get-NetQosPolicy -Name $policyName -ErrorAction SilentlyContinue
if ($Remove) {
    if ($existing) {
        Remove-NetQosPolicy -Name $policyName -Confirm:$false
        Write-Host "Removed QoS policy: $policyName"
    } else {
        Write-Host "QoS policy is not installed: $policyName"
    }
    exit 0
}

if ($existing) {
    Remove-NetQosPolicy -Name $policyName -Confirm:$false
}

New-NetQosPolicy `
    -Name $policyName `
    -AppPathNameMatchCondition "tsserver.exe" `
    -IPProtocolMatchCondition UDP `
    -IPSrcPortMatchCondition 9987 `
    -DSCPAction 46 `
    -NetworkProfile All | Out-Null

Write-Host "Installed TeamSpeak voice QoS policy (UDP 9987, DSCP 46)."
Get-NetQosPolicy -Name $policyName |
    Select-Object Name, AppPathNameMatch, IPProtocolMatch, IPSrcPortMatch, DSCPAction, NetworkProfile |
    Format-List
