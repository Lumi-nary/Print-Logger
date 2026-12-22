param(
    [string]$Executable = (Join-Path (Split-Path -Parent $PSScriptRoot) 'dist\Sharp-Tally-Daily.exe')
)
$ErrorActionPreference = 'Stop'
$taskName = 'Print Logger - Sharp daily sync'
$path = (Resolve-Path -LiteralPath $Executable).Path
$folder = Join-Path $env:LOCALAPPDATA 'Office Print Logger\Sharp Tally'
foreach ($file in 'office.bin','printer.bin') {
    if (-not (Test-Path -LiteralPath (Join-Path $folder $file) -PathType Leaf)) {
        throw 'Run Sharp Tally Sync interactively on this PC first.'
    }
}
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$action = New-ScheduledTaskAction -Execute $path -Argument '--daily'
$trigger = New-ScheduledTaskTrigger -Daily -At '18:00'
# An explicit offset keeps the reading at 6 PM Manila time.
$trigger.StartBoundary = (Get-Date -Format 'yyyy-MM-dd') + 'T18:00:00+08:00'
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 8) -MultipleInstances IgnoreNew `
    -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 10)
Register-ScheduledTask -TaskName $taskName -Principal $principal -Trigger $trigger -Action $action `
    -Settings $settings -Description 'Read Sharp print, copy and scan meters at 6 PM Manila time using the signed-in office account.' |
    Select-Object TaskName, State
Get-ScheduledTaskInfo -TaskName $taskName | Select-Object NextRunTime
