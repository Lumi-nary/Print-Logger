#Requires -RunAsAdministrator
[CmdletBinding(SupportsShouldProcess)]
param()

$ErrorActionPreference = 'Stop'
$product = 'Office Print Logger'
$install = Join-Path $env:ProgramFiles $product
$data = Join-Path $env:ProgramData $product
$permissions = Join-Path $data 'original-printer-permissions.json'
$taskName = 'Office Print Logger Broker'
$queuePrefix = 'Print Logger - '
$restricted = 'O:BAG:SYD:P(A;;LCSWSDRCWDWO;;;SY)(A;;LCSWSDRCWDWO;;;BA)(A;CIIO;GA;;;SY)(A;CIIO;GA;;;BA)'

function Assert-LocalDirectory([string]$Path) {
    if (!(Test-Path -LiteralPath $Path)) { return }
    $item = Get-Item -LiteralPath $Path -Force
    if (!$item.PSIsContainer -or $item.FullName -ine [IO.Path]::GetFullPath($Path) -or
        ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Refusing to use an unexpected directory at $Path."
    }
}

function Assert-NoPendingJobs($Queues, [string]$Spool) {
    if ((Test-Path -LiteralPath $Spool) -and
        @(Get-ChildItem -LiteralPath $Spool -File -Force | Where-Object Extension -In '.spl','.part').Count) {
        throw 'Print Logger has held or unfinished jobs. Print or cancel them before uninstalling.'
    }
    foreach ($queue in $Queues) {
        if (@(Get-PrintJob -PrinterName $queue | Where-Object { !($_.JobStatus -band 0x1080) }).Count) {
            throw "Print jobs are still pending in $queue. Finish or cancel them before uninstalling."
        }
    }
}

# The same name and loopback LPR route are created in Install.ps1.
function Get-ManagedPortName([string]$PhysicalName) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $hash = $sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($PhysicalName)) } finally { $sha.Dispose() }
    'PrintLogger_pl' + ([BitConverter]::ToString($hash,0,6) -replace '-','').ToLowerInvariant()
}

Assert-LocalDirectory $data
Assert-LocalDirectory $install
$spool = Join-Path $data 'spool'
Assert-LocalDirectory $spool
if (Test-Path -LiteralPath $install) {
    # Check descendants without traversing any junction or symbolic link before deleting.
    $dirs = [Collections.Generic.Stack[string]]::new()
    $dirs.Push((Resolve-Path -LiteralPath $install).Path)
    while ($dirs.Count) {
        foreach ($item in Get-ChildItem -LiteralPath ($dirs.Pop()) -Force) {
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Refusing to remove an installation containing a link at $($item.FullName)."
            }
            if ($item.PSIsContainer) { $dirs.Push($item.FullName) }
        }
    }
}
$task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($task -and !(@($task.Actions).Count -eq 1 -and $task.Actions[0].Execute -like "$install\*\PrintLogger.exe")) {
    throw 'The scheduled task does not point to an installed Print Logger executable.'
}

$original = @{}
if (Test-Path -LiteralPath $permissions -PathType Leaf) {
    $file = Get-Item -LiteralPath $permissions -Force
    if ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'The printer permissions backup is a link.' }
    (Get-Content -Raw -LiteralPath $permissions | ConvertFrom-Json).PSObject.Properties | ForEach-Object {
        $original[$_.Name] = [string]$_.Value
    }
}
$printers = @(Get-Printer -Full)
$ports = @(Get-PrinterPort | Where-Object {
    $_.Name -match '^PrintLogger_pl[0-9a-f]{12}$' -and
    $_.PrinterHostAddress -eq '127.0.0.1' -and $_.LprQueueName -ceq $_.Name.Substring(12)
})
$managed = @{}
foreach ($queue in $printers | Where-Object Name -like "$queuePrefix*") {
    $name = $queue.Name.Substring($queuePrefix.Length)
    $port = Get-ManagedPortName $name
    if ($queue.PortName -ceq $port -and $port -cin $ports.Name) {
        $managed[$queue.Name] = $name
    }
}
$restrictedDacl = [Security.AccessControl.RawSecurityDescriptor]::new($restricted).GetSddlForm('Access')
foreach ($physical in $printers | Where-Object { $_.Name -in $managed.Values }) {
    if ($original.ContainsKey($physical.Name)) { continue }
    if ($physical.PermissionSDDL -and
        [Security.AccessControl.RawSecurityDescriptor]::new($physical.PermissionSDDL).GetSddlForm('Access') -eq $restrictedDacl) {
        throw "The saved permissions for $($physical.Name) are missing. Restore that printer's access before uninstalling."
    }
}
Assert-NoPendingJobs $managed.Keys $spool
if (!$PSCmdlet.ShouldProcess($env:COMPUTERNAME, 'Remove Print Logger and restore the original printers')) { return }

$removedQueue = $false
$managedAccess = @{}
try {
    # Stop new ordinary-user submissions before stopping the receiver.
    foreach ($queue in $printers | Where-Object { $managed.ContainsKey($_.Name) }) {
        if (!$queue.PermissionSDDL) { throw "Could not read the permissions for $($queue.Name)." }
        $managedAccess[$queue.Name] = $queue.PermissionSDDL
        Set-Printer -InputObject $queue -PermissionSDDL $restricted
    }
    if ($task) { Stop-ScheduledTask -TaskName $taskName }
    Assert-NoPendingJobs $managed.Keys $spool
    foreach ($queue in $printers | Where-Object { $original.ContainsKey($_.Name) }) {
        if (!$original[$queue.Name]) { throw "The saved permissions for $($queue.Name) are empty." }
        Set-Printer -InputObject $queue -PermissionSDDL $original[$queue.Name]
    }
    foreach ($queue in $printers | Where-Object { $managed.ContainsKey($_.Name) }) {
        Assert-NoPendingJobs @($queue.Name) $spool
        Remove-Printer -InputObject $queue
        $managedAccess.Remove($queue.Name)
        $removedQueue = $true
    }
    if ($task) { Unregister-ScheduledTask -TaskName $taskName -Confirm:$false }
    $updateTask = Get-ScheduledTask -TaskName 'Office Print Logger Update' -ErrorAction SilentlyContinue
    if ($updateTask) {
        Stop-ScheduledTask -TaskName 'Office Print Logger Update'
        Unregister-ScheduledTask -TaskName 'Office Print Logger Update' -Confirm:$false
    }
} catch {
    foreach ($queue in $printers | Where-Object { $managedAccess.ContainsKey($_.Name) }) {
        Set-Printer -InputObject $queue -PermissionSDDL $managedAccess[$queue.Name] -ErrorAction SilentlyContinue
    }
    if ($task -and !$removedQueue -and $task.State -eq 'Running') {
        Start-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    }
    throw
}

$remainingPorts = @((Get-Printer).PortName | ForEach-Object { $_ -split ',' })
foreach ($port in $ports | Where-Object Name -notin $remainingPorts) {
    Remove-PrinterPort -InputObject $port
}
Remove-ItemProperty -LiteralPath 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Run' -Name OfficePrintLogger -ErrorAction SilentlyContinue
$commonPrograms = [Environment]::GetFolderPath('CommonPrograms')
foreach ($shortcut in 'Print Logger.lnk','Print Logger - Assign Employee.lnk') {
    $path = Join-Path $commonPrograms $shortcut
    if (Test-Path -LiteralPath $path -PathType Leaf) { [IO.File]::Delete($path) }
}
foreach ($process in Get-Process -Name 'PrintLogger','PrintLogger-Assign-Employee' -ErrorAction SilentlyContinue) {
    if ($process.Path -and $process.Path.StartsWith($install + '\', [StringComparison]::OrdinalIgnoreCase)) {
        Stop-Process -InputObject $process
        $null = $process.WaitForExit(5000)
    }
}
if (Test-Path -LiteralPath $install) {
    Assert-LocalDirectory $install
    $target = (Resolve-Path -LiteralPath $install).Path
    Remove-Item -LiteralPath $target -Recurse -Force
}
# Keep enrollment and logs for reinstall. The next install takes a fresh permissions backup.
if (Test-Path -LiteralPath $permissions -PathType Leaf) { [IO.File]::Delete($permissions) }
