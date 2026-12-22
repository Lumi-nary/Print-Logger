param([Parameter(Mandatory=$true)][string]$Installer)
$ErrorActionPreference = 'Stop'
$assembly = [Reflection.Assembly]::LoadFile((Resolve-Path -LiteralPath $Installer).Path)
$reader = [IO.StreamReader]::new($assembly.GetManifestResourceStream('Uninstall.ps1'))
try { $source = $reader.ReadToEnd() } finally { $reader.Dispose() }
$reference = Get-Content -Raw -LiteralPath (Join-Path (Split-Path -Parent $PSScriptRoot) 'windows\Uninstall.ps1')
if ($source.Replace("`r`n","`n").Trim() -cne $reference.Replace("`r`n","`n").Trim()) {
    throw 'The uninstaller does not contain the current removal script.'
}

$tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\')
$fixture = Join-Path $tempRoot ('print-logger-uninstall-test-' + [guid]::NewGuid().ToString('N'))
$programs = Join-Path $fixture 'CommonPrograms'
$install = Join-Path $fixture 'Office Print Logger'
$dataRoot = Join-Path $fixture 'Data'
$data = Join-Path $dataRoot 'Office Print Logger'
$spool = Join-Path $data 'spool'
$backup = Join-Path $data 'original-printer-permissions.json'
$isolated = $source -replace '(?im)^#Requires[^\r\n]*',''
$isolated = $isolated.Replace('$env:ProgramFiles','$fixture').Replace('$env:ProgramData','$dataRoot')
$isolated = $isolated.Replace("[Environment]::GetFolderPath('CommonPrograms')",'$programs')
$script = [ScriptBlock]::Create($isolated)
$original = 'D:(A;;GA;;;SY)(A;;GA;;;BA)(A;;LCSW;;;WD)'
$port = 'PrintLogger_pl9b7f1d07d537'
$physical = [pscustomobject]@{Name='EPSON L1250 Series';PortName='USB001';PermissionSDDL='D:(A;;GA;;;SY)'}
$managed = [pscustomobject]@{Name='Print Logger - EPSON L1250 Series';PortName=$port;PermissionSDDL=$original}
$other = [pscustomobject]@{Name='Other printer';PortName='USB002';PermissionSDDL=$original}
$capture = [pscustomobject]@{Name=$port;PrinterHostAddress='127.0.0.1';LprQueueName='pl9b7f1d07d537'}
$state = @{ printers=@($physical,$managed,$other); port=$capture; task=$true; running=$true; changes=0 }

function Get-Printer { param([switch]$Full) $state.printers }
function Get-PrinterPort { $state.port }
function Get-PrintJob { param($PrinterName) }
function Set-Printer { param($InputObject,$PermissionSDDL,$ErrorAction) $InputObject.PermissionSDDL = $PermissionSDDL; $state.changes++ }
function Remove-Printer { param($InputObject) $state.printers = @($state.printers | Where-Object Name -ne $InputObject.Name); $state.changes++ }
function Remove-PrinterPort { param($InputObject) $state.port = $null; $state.changes++ }
function Get-ScheduledTask {
    param($TaskName,$ErrorAction)
    if ($state.task) {
        [pscustomobject]@{State='Running';Actions=@([pscustomobject]@{Execute=(Join-Path $install 'app-123\PrintLogger.exe')})}
    }
}
function Stop-ScheduledTask { param($TaskName) $state.running = $false; $state.changes++ }
function Unregister-ScheduledTask { param($TaskName,[switch]$Confirm) $state.task = $false; $state.changes++ }
function Get-Process { param($Name,$ErrorAction) }
function Remove-ItemProperty { param($LiteralPath,$Name,$ErrorAction) $state.changes++ }

try {
    $null = New-Item -ItemType Directory -Path $install,$spool,$programs
    @{ 'EPSON L1250 Series' = $original } | ConvertTo-Json | Set-Content -LiteralPath $backup
    'keep' | Set-Content -LiteralPath (Join-Path $data 'workstation-enrollment.json')
    'remove' | Set-Content -LiteralPath (Join-Path $programs 'Print Logger.lnk')
    $job = Join-Path $spool 'test.spl'
    'held' | Set-Content -LiteralPath $job
    $blocked = $false
    try { & $script } catch {
        if ($_.Exception.Message -notlike '*unfinished jobs*') { throw }
        $blocked = $true
    }
    if (!$blocked -or $state.changes) { throw 'Uninstall should leave a held job and printer settings intact.' }
    [IO.File]::Delete($job)

    & $script -WhatIf
    if ($state.changes) { throw 'The read-only check changed the installation.' }
    & $script
    if ($physical.PermissionSDDL -cne $original -or $managed.Name -in $state.printers.Name -or $other.Name -notin $state.printers.Name) {
        throw 'Uninstall did not restore the physical queue and remove only the managed queue.'
    }
    if ($state.task -or $state.running -or $state.port -or (Test-Path -LiteralPath $install) -or
        (Test-Path -LiteralPath $backup) -or (Test-Path -LiteralPath (Join-Path $programs 'Print Logger.lnk')) -or
        !(Test-Path -LiteralPath (Join-Path $data 'workstation-enrollment.json'))) {
        throw 'Uninstall did not remove all runtime files or preserve enrollment.'
    }
    Write-Host 'Verified packaged rollback, held-job protection, and enrollment preservation.'
} finally {
    if ((Test-Path -LiteralPath $fixture) -and
        [IO.Path]::GetDirectoryName((Resolve-Path -LiteralPath $fixture).Path) -eq $tempRoot) {
        Remove-Item -LiteralPath $fixture -Recurse -Force
    }
}
