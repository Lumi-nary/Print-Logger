# Run the install engine against temporary files and simulated Windows printers/tasks.
$ErrorActionPreference='Stop'
$repo=Split-Path -Parent $PSScriptRoot
$tempRoot=[IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\')
$fixture=Join-Path $tempRoot ('printlogger-maintenance-'+[guid]::NewGuid())
$bundle=Join-Path $fixture 'package'
$appRoot=Join-Path $fixture 'apps'
$dataRoot=Join-Path $fixture 'data'
$programs=Join-Path $fixture 'shortcuts'
$configPath=Join-Path $dataRoot 'Office Print Logger\broker.json'
$clientFile=Join-Path $appRoot 'Office Print Logger\client.json'
$routeAcl='O:BAG:SYD:(A;;GA;;;SY)(A;;GA;;;BA)(A;;LCSW;;;WD)'
$physical=[pscustomobject]@{Name='EPSON One';DriverName='Epson';PermissionSDDL=$routeAcl;Type='Local';PortName='USB001'}
$second=[pscustomobject]@{Name='EPSON Two';DriverName='Epson';PermissionSDDL=$routeAcl;Type='Local';PortName='USB002'}
$fixtureState=@{printers=@{$physical.Name=$physical;$second.Name=$second};ports=@{};task=$null;online=$false;choice=@('EPSON One')}
function Get-Printer { param($Name,[switch]$Full,$ErrorAction) if ($Name) { $fixtureState.printers[$Name] } else { $fixtureState.printers.Values } }
function Get-PrinterPort { param($Name,$ErrorAction) if ($Name) { $fixtureState.ports[$Name] } else { $fixtureState.ports.Values } }
function Add-PrinterPort { param($Name,$LprHostAddress,$LprQueueName,[switch]$LprByteCounting) $fixtureState.ports[$Name]=[pscustomobject]@{Name=$Name;PrinterHostAddress=$LprHostAddress;LprQueueName=$LprQueueName} }
function Add-Printer { param($Name,$DriverName,$PortName) $fixtureState.printers[$Name]=[pscustomobject]@{Name=$Name;DriverName=$DriverName;PortName=$PortName;PermissionSDDL=$routeAcl} }
function Set-Printer { param($Name,$PermissionSDDL,$InputObject,$ErrorAction) if ($InputObject) { $Name=$InputObject.Name }; $fixtureState.printers[$Name].PermissionSDDL=$PermissionSDDL }
function Remove-Printer { param($InputObject) $fixtureState.printers.Remove($InputObject.Name) }
function Remove-PrinterPort { param($InputObject) $fixtureState.ports.Remove($InputObject.Name) }
function Get-PrintJob { param($PrinterName) }
function Get-ScheduledTask { param($TaskName,$ErrorAction) if ($TaskName -eq 'Office Print Logger Update') { $fixtureState.updater } else { $fixtureState.task } }
function Stop-ScheduledTask { param($TaskName) $fixtureState.online=$false }
function Start-ScheduledTask { param($TaskName) $fixtureState.online=$true }
function New-ScheduledTaskAction { param($Execute,$Argument) @{Execute=$Execute;Arguments=$Argument} }
function New-ScheduledTaskTrigger { param([switch]$AtStartup,[switch]$Once,$At,$RepetitionInterval) }
function New-ScheduledTaskSettingsSet { param([switch]$StartWhenAvailable,$RestartCount,$RestartInterval,$ExecutionTimeLimit,[switch]$AllowStartIfOnBatteries,[switch]$DontStopIfGoingOnBatteries) }
function Register-ScheduledTask {
    param($TaskName,$Action,$Trigger,$Settings,$User,$RunLevel,[switch]$Force)
    $key = if ($TaskName -eq 'Office Print Logger Update') { 'updater' } else { 'task' }
    $fixtureState[$key]=@{Actions=@($Action);State='Running'}
}
function Get-NetTCPConnection { param($LocalPort,$LocalAddress,$State,$ErrorAction) if ($fixtureState.online) { @{OwningProcess=123} } }
function Get-Process { param($Id,$ErrorAction) @{Path=$fixtureState.task.Actions[0].Execute} }
function New-ItemProperty { param($LiteralPath,$Name,$Value,$PropertyType,[switch]$Force) $fixtureState.startup=$Value }
function Get-ItemProperty { param($LiteralPath,$Name,$ErrorAction) @{OfficePrintLogger=$fixtureState.startup} }
function Start-Process { param($FilePath,$ArgumentList,[switch]$Wait,[switch]$PassThru,$WindowStyle) @{ExitCode=0} }
function Show-TestSetupWindow { param($Available,$SavedNames,$Installed) $fixtureState.wasInstalled=$Installed; $fixtureState.saved=@($SavedNames); @{Names=$fixtureState.choice} }
try {
    $null=New-Item -ItemType Directory -Path $bundle,$appRoot,(Split-Path -Parent $configPath),$programs,(Join-Path $bundle '_internal')
    foreach ($name in 'PrintLogger.exe','PrintLogger-Assign-Employee.exe','_internal\library') { 'intact' | Set-Content -LiteralPath (Join-Path $bundle $name) }
    '20261203-100000000' | Set-Content -LiteralPath (Join-Path $bundle 'release.txt')
    @{device=$env:COMPUTERNAME.ToUpperInvariant();secret='0'*64;sheetsUrl='https://script.google.com/macros/s/test/exec';routes=@{}} | ConvertTo-Json | Set-Content -LiteralPath $configPath
    $source=Get-Content -Raw -LiteralPath (Join-Path $repo 'windows\Install.ps1')
    $source=$source -replace '(?m)^#Requires[^\r\n]*',''
    $source=$source.Replace('$env:ProgramFiles','$appRoot').Replace('$env:ProgramData','$dataRoot').Replace("[Environment]::GetFolderPath('CommonPrograms')",'$programs')
    # Real shortcuts stay inside the fixture. ACL setup applies only to production directories.
    $source=$source.Remove($source.IndexOf('if (Test-Path -LiteralPath $data) {'),$source.IndexOf('$prior = if')-$source.IndexOf('if (Test-Path -LiteralPath $data) {'))
    $source=$source.Remove($source.IndexOf('$acl = Get-Acl'),$source.IndexOf('if (!$profile) {')-$source.IndexOf('$acl = Get-Acl'))
    $source=$source.Replace('= Show-SetupWindow','= Show-TestSetupWindow').Replace('.AddSeconds(60)', '.AddSeconds(3)')
    $scriptPath=Join-Path $bundle 'Install.ps1'
    $source | Set-Content -LiteralPath $scriptPath
    Copy-Item -LiteralPath (Join-Path $repo 'windows\SetupMaintenance.ps1') -Destination $bundle
    & $scriptPath -InteractiveSetup
    if ($fixtureState.wasInstalled -or $fixtureState.printers.ContainsKey('Print Logger - EPSON Two') -or !$fixtureState.printers.ContainsKey('Print Logger - EPSON One')) { throw 'Initial printer selection failed.' }
    $enrolled = Get-Content -Raw -LiteralPath $configPath | ConvertFrom-Json
    $enrolled.device += '-012345ABCDEF'
    $enrolled | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $configPath
    '20261203-110000000' | Set-Content -LiteralPath (Join-Path $bundle 'release.txt')
    & $scriptPath -InteractiveSetup
    $client=Get-Content -Raw -LiteralPath $clientFile | ConvertFrom-Json
    $afterUpgrade=Get-Content -Raw -LiteralPath $configPath | ConvertFrom-Json
    if ($afterUpgrade.device -cne $enrolled.device) { throw 'Upgrade changed the unique workstation ID.' }
    if (!$fixtureState.wasInstalled -or $fixtureState.saved.Count -ne 1 -or $client.release -ne '20261203-110000000' -or !(Test-Path -LiteralPath $fixtureState.task.Actions[0].Execute)) { throw 'Upgrade failed.' }
    $fixtureState.choice=@('EPSON Two')
    & $scriptPath -InteractiveSetup
    $prior=Get-Content -Raw -LiteralPath $configPath | ConvertFrom-Json
    if ($fixtureState.printers.ContainsKey('Print Logger - EPSON One') -or $physical.PermissionSDDL -ne $routeAcl -or !$fixtureState.printers.ContainsKey('Print Logger - EPSON Two') -or $prior.secret -ne ('0'*64) -or @($prior.routes.PSObject.Properties).Count -ne 1) { throw 'Reconfiguration failed.' }
    $damaged=Join-Path (Split-Path -Parent $fixtureState.task.Actions[0].Execute) '_internal\library'
    'corrupt' | Set-Content -LiteralPath $damaged
    $fixtureState.printers.Remove('Print Logger - EPSON Two')
    & $scriptPath -InteractiveSetup
    $repaired=Join-Path (Split-Path -Parent $fixtureState.task.Actions[0].Execute) '_internal\library'
    if ((Get-Content -LiteralPath $repaired) -ne 'intact' -or !$fixtureState.printers.ContainsKey('Print Logger - EPSON Two')) { throw 'Runtime/queue repair failed.' }
    . (Join-Path $bundle 'SetupMaintenance.ps1')
    function Assert-ProfileReachable($Path) { if (!(Test-Path -LiteralPath $Path)) { throw 'Missing profile' } }
    $brokerConfig=$configPath
    $taskName='Office Print Logger Broker'
    $savedNames=@($second.Name)
    $physicalAcl=$second.PermissionSDDL
    $installedLabel=$client.release
    $release=$client.release
    $report=(Get-SetupStatus) -join [Environment]::NewLine
    foreach ($expected in 'Print receiver: listening','Employee app at sign-in: configured','Google employee directory: connected','EPSON Two - capture configured') {
        if (!$report.Contains($expected)) { throw "Missing status check: $expected" }
    }
    $fixtureState.choice=@()
    & $scriptPath -InteractiveSetup
    $client=Get-Content -Raw -LiteralPath $clientFile | ConvertFrom-Json
    if ($fixtureState.ports.Count -or $second.PermissionSDDL -ne $routeAcl -or @($client.defaultMap.PSObject.Properties).Count) { throw 'Clearing final selection failed.' }
    Write-Host 'Verified install, in-place update, printer changes, damaged runtime repair, and an empty selection.'
} finally {
    if ((Test-Path -LiteralPath $fixture) -and [IO.Path]::GetDirectoryName((Resolve-Path -LiteralPath $fixture).Path) -eq $tempRoot) { Remove-Item -LiteralPath $fixture -Recurse -Force }
}
