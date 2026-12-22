#Requires -RunAsAdministrator
[CmdletBinding()]
param(
    [string]$ProfileDirectory,
    [string]$OfficeSetupFile,
    [switch]$InteractiveSetup,
    [string[]]$PrinterNames,
    [string[]]$MonochromePrinters = @()
)
$ErrorActionPreference = 'Stop'
$source = $PSScriptRoot
if (!(Test-Path -LiteralPath (Join-Path $source 'PrintLogger.exe'))) {
    $dist = Join-Path $source 'dist'
    $source = Join-Path $dist ((Get-Content -Raw -LiteralPath (Join-Path $dist 'current.txt')).Trim())
}
if (!(Test-Path -LiteralPath (Join-Path $source 'PrintLogger.exe'))) { throw 'Extract the full Windows package or run Build.ps1 first.' }
$install = Join-Path $env:ProgramFiles 'Office Print Logger'
$data = Join-Path $env:ProgramData 'Office Print Logger'
$taskName = 'Office Print Logger Broker'
$brokerConfig = Join-Path $data 'broker.json'
$physicalAcl = 'O:BAG:SYD:P(A;;LCSWSDRCWDWO;;;SY)(A;;LCSWSDRCWDWO;;;BA)(A;CIIO;GA;;;SY)(A;CIIO;GA;;;BA)'
$defaultMap = @{}
function Write-JsonFile($Object, $Path) {
    $tempPath = $Path + '.tmp'
    $Object | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $tempPath -Encoding UTF8
    if (Test-Path -LiteralPath $Path) { [IO.File]::Replace($tempPath, $Path, [System.Management.Automation.Language.NullString]::Value) }
    else { [IO.File]::Move($tempPath, $Path) }
}

function Assert-ProfileReachable([string]$Path) {
    $report = $Path + '.' + [guid]::NewGuid().ToString('N') + '.error'
    try {
        $probe = Start-Process -FilePath (Join-Path $source 'PrintLogger.exe') -ArgumentList @(
            '--check-profile', ('"' + $Path + '"'), '--setup-error-file', ('"' + $report + '"')) -PassThru -Wait -WindowStyle Hidden
        if ($probe.ExitCode -ne 0) {
            if (Test-Path -LiteralPath $report) { throw (Get-Content -Raw -LiteralPath $report -Encoding UTF8) }
            throw 'Setup could not complete the office Apps Script check.'
        }
    } finally {
        [IO.File]::Delete($report)
    }
}
if (Test-Path -LiteralPath $data) {
    $dir = Get-Item -LiteralPath $data -Force
    $owner = (Get-Acl -LiteralPath $data).GetOwner([Security.Principal.SecurityIdentifier]).Value
    $trusted = @('S-1-5-18','S-1-5-32-544',[Security.Principal.WindowsIdentity]::GetCurrent().User.Value)
    if (($dir.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $owner -notin $trusted) {
        throw 'The existing broker data folder must be a local directory owned by the administrator or SYSTEM.'
    }
}
$prior = if (Test-Path -LiteralPath $brokerConfig) { Get-Content -Raw -LiteralPath $brokerConfig | ConvertFrom-Json }
$deviceName = $env:COMPUTERNAME.ToUpperInvariant()
$profile = $null
if ($ProfileDirectory) {
    $profilePath = Join-Path $ProfileDirectory ($deviceName + '.printlogger.json')
    if (!(Test-Path -LiteralPath $profilePath -PathType Leaf)) { throw "This setup is missing the office profile for $deviceName." }
    $profile = Get-Content -Raw -LiteralPath $profilePath | ConvertFrom-Json
} elseif ($prior -and $prior.device) {
    $profile = $prior
} elseif (!$OfficeSetupFile) {
    throw 'Use the office setup EXE from IT for a new installation.'
}
$sameComputer = !$profile -or $profile.device -ceq $deviceName -or
    (!$ProfileDirectory -and $profile.computerName -ceq $deviceName -and $profile.device -cmatch '^[A-Z0-9][A-Z0-9-]{0,62}$')
if ($profile -and (!$sameComputer -or $profile.secret -cnotmatch '^[0-9a-f]{64}$' -or
    $profile.sheetsUrl -notmatch '^https://script\.google\.com/macros/s/[A-Za-z0-9_-]+/exec$')) {
    throw 'The Google configuration must be issued for this computer.'
}
if ($prior -and !$prior.device -and @(Get-ChildItem -LiteralPath (Join-Path $data 'spool') -Filter '*.spl' -ErrorAction SilentlyContinue).Count) {
    throw 'Finish or cancel retained jobs on the old shared print host before migrating this PC.'
}
. (Join-Path $PSScriptRoot 'SetupMaintenance.ps1')
$release = (Get-Content -Raw -LiteralPath (Join-Path $source 'release.txt')).Trim()
if ($release -notmatch '^\d{8}-\d{9}$') { throw 'Invalid setup release.' }
$existingTask = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
$clientPath = Join-Path $install 'client.json'
$client = if (Test-Path -LiteralPath $clientPath) { Get-Content -Raw -LiteralPath $clientPath | ConvertFrom-Json }
$backup = Join-Path $data 'original-printer-permissions.json'
$installed = [bool]($client -or $existingTask -or (Test-Path -LiteralPath $backup))
$installedLabel = if ($client.release) { $client.release } else { 'Earlier release' }
$savedNames = @(if ($installed -and $prior.routes) { foreach ($prop in $prior.routes.PSObject.Properties) { $prop.Value.printer } })
$inventory = @(Get-Printer -Full)
$script:tcpPrinterPorts = @(Get-PrinterPort | Where-Object PrinterHostAddress | ForEach-Object Name)
$available = @(Get-SetupPrinters $inventory $savedNames)
if ($InteractiveSetup) {
    $decision = Show-SetupWindow $available $savedNames $installed
    if (!$decision) { exit 20 }
    $PrinterNames = @($decision.Names)
} elseif (!$PSBoundParameters.ContainsKey('PrinterNames')) {
    $PrinterNames = if ($installed) { $savedNames } else { @($available | Where-Object { Test-VerifiedPrinter $_ } | ForEach-Object Name) }
}
if ($client.release -and [string]::CompareOrdinal($client.release,$release) -gt 0) { throw 'This PC has a newer release. Use its setup EXE.' }
if ($ProfileDirectory) { Assert-ProfileReachable $profilePath }
$devices = foreach ($name in $PrinterNames) {
    $device = $inventory | Where-Object Name -eq $name
    if (!$device -and $name -in $savedNames) { continue }
    if (!$device -or $device.Type -ne 'Local' -or $device.PortName.StartsWith('\\') -or $name.StartsWith('Print Logger - ')) { throw "Use an exact local physical queue name: $name" }
    $device
}
$portUse = Get-NetTCPConnection -LocalPort 515 -State Listen -ErrorAction SilentlyContinue
if ($portUse -and !$existingTask) { throw 'TCP port 515 is in use by another service.' }
New-Item -ItemType Directory -Path $data -Force | Out-Null
$acl = Get-Acl -LiteralPath $data
# Private spool and credentials inherit only SYSTEM and Administrators rights.
$acl.SetSecurityDescriptorSddlForm('O:BAG:SYD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)')
Set-Acl -LiteralPath $data -AclObject $acl
if (!$profile) {
    $probe = Start-Process -FilePath (Join-Path $source 'PrintLogger.exe') -ArgumentList @('--provision-profile', ('"' + $OfficeSetupFile + '"')) -PassThru -Wait -WindowStyle Hidden
    if ($probe.ExitCode -ne 0) {
        $note = Join-Path (Split-Path -Parent $OfficeSetupFile) 'enrollment-error.txt'
        if (Test-Path -LiteralPath $note) { throw (Get-Content -Raw -LiteralPath $note -Encoding UTF8) }
        throw 'The office could not enroll this workstation.'
    }
    $profile = Get-Content -Raw -LiteralPath (Join-Path $data "workstation-enrollment-$deviceName.json") | ConvertFrom-Json
} elseif ($OfficeSetupFile -and !$ProfileDirectory) {
    $office = Get-Content -Raw -LiteralPath $OfficeSetupFile | ConvertFrom-Json
    if ($office.sheetsUrl -notmatch '^https://script\.google\.com/macros/s/[A-Za-z0-9_-]+/exec$') {
        throw 'The office installer has an invalid web app URL.'
    }
    if ($profile.sheetsUrl -cne $office.sheetsUrl) {
        $updatedProfile = @{device=$profile.device;computerName=$deviceName;secret=$profile.secret;sheetsUrl=$office.sheetsUrl}
        $candidate = Join-Path $data ('profile-check-' + [guid]::NewGuid().ToString('N') + '.json')
        try {
            Write-JsonFile $updatedProfile $candidate
            Assert-ProfileReachable $candidate
            $profile = $updatedProfile
        } finally {
            foreach ($file in $candidate,($candidate + '.tmp')) {
                if (Test-Path -LiteralPath $file) { [IO.File]::Delete($file) }
            }
        }
    }
}
New-Item -ItemType Directory -Path $install -Force | Out-Null
# Stage a complete version first. Existing logged-in employees can finish using
# the previous executable until Windows starts the new one at their next logon.
$appFolder = Join-Path $install ('app-' + $release)
# Compare all bundled runtime files so same-release repair can replace damaged dependencies.
$runtimeFiles = @(Get-Item -LiteralPath (Join-Path $source 'PrintLogger.exe'),(Join-Path $source 'PrintLogger-Assign-Employee.exe'))
$licenseFiles = @(Get-Item -LiteralPath (Join-Path $source 'LICENSE'),(Join-Path $source 'NOTICE') -ErrorAction SilentlyContinue)
$runtimeFiles += $licenseFiles
$runtimeFiles += @(Get-ChildItem -LiteralPath (Join-Path $source '_internal') -Recurse -File)
if ($client.release -eq $release -and $existingTask) {
    $candidateFolder = Split-Path -Parent $existingTask.Actions[0].Execute
    if ((Split-Path -Parent $candidateFolder) -eq $install -and (Split-Path -Leaf $candidateFolder) -like "app-$release*") {
        $appFolder = $candidateFolder
    }
}
$intact = Test-Path -LiteralPath $appFolder
if ($intact) {
    foreach ($file in $runtimeFiles) {
        $target = Join-Path $appFolder ($file.FullName.Substring($source.Length + 1))
        if (!(Test-Path -LiteralPath $target -PathType Leaf) -or
            (Get-FileHash -LiteralPath $target).Hash -ne (Get-FileHash -LiteralPath $file.FullName).Hash) { $intact = $false; break }
    }
}
if (!$intact) {
    if (Test-Path -LiteralPath $appFolder) { $appFolder = Join-Path $install ('app-' + $release + '-' + [guid]::NewGuid().ToString('N')) }
    $stage = Join-Path $install ('staging-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $stage | Out-Null
    Copy-Item -LiteralPath (Join-Path $source 'PrintLogger.exe'),(Join-Path $source 'PrintLogger-Assign-Employee.exe') -Destination $stage
    foreach ($file in $licenseFiles) { Copy-Item -LiteralPath $file.FullName -Destination $stage }
    Copy-Item -LiteralPath (Join-Path $source '_internal') -Destination $stage -Recurse
    Rename-Item -LiteralPath $stage -NewName (Split-Path -Leaf $appFolder)
}
$exe = Join-Path $appFolder 'PrintLogger.exe'
$routes = [ordered]@{}
$removed = @(if ($installed -and $prior.routes) {
    foreach ($prop in $prior.routes.PSObject.Properties) {
        if ($InteractiveSetup -and $prop.Value.printer -notin $PrinterNames) { $prop }
        else { $routes[$prop.Name] = $prop.Value }
    }
})
$original = @{}
if (Test-Path -LiteralPath $backup) {
    (Get-Content -Raw -LiteralPath $backup | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $original[$_.Name] = $_.Value }
}
foreach ($device in $devices) {
    $name = $device.Name
    if (!$original.ContainsKey($name)) {
        if (!$device.PermissionSDDL -or ([Security.AccessControl.RawSecurityDescriptor]::new($device.PermissionSDDL)).GetSddlForm('Access') -eq
            ([Security.AccessControl.RawSecurityDescriptor]::new($physicalAcl)).GetSddlForm('Access')) {
            throw "Original printer permissions are unavailable for $name."
        }
        $original[$name] = $device.PermissionSDDL
        Write-JsonFile $original $backup
    }
    $hash = [Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($name))
    $route = 'pl' + ([BitConverter]::ToString($hash,0,6) -replace '-','').ToLowerInvariant()
    $port = 'PrintLogger_' + $route
    $queue = 'Print Logger - ' + $name
    $existingPort = Get-PrinterPort -Name $port -ErrorAction SilentlyContinue
    if (!$existingPort) { Add-PrinterPort -Name $port -LprHostAddress '127.0.0.1' -LprQueueName $route -LprByteCounting }
    elseif ($existingPort.PrinterHostAddress -ne '127.0.0.1' -or $existingPort.LprQueueName -ne $route) { throw "Capture port conflict: $port" }
    $existingQueue = $inventory | Where-Object Name -eq $queue
    if (!$existingQueue) { Add-Printer -Name $queue -DriverName $device.DriverName -PortName $port }
    elseif ($existingQueue.PortName -ne $port -or $existingQueue.DriverName -ne $device.DriverName) { throw "Capture queue conflict: $queue" }
    if ($device.DriverName -match 'Sharp') {
        # Tray accessories are machine driver data. User printing preferences alone
        # do not replicate the physical queue's installed paper drawers.
        $settingsFile = Join-Path $data ('sharp-' + [guid]::NewGuid() + '.dat')
        $printUI = Join-Path $env:SystemRoot 'System32\rundll32.exe'
        try {
            $save = Start-Process $printUI -ArgumentList ('printui.dll,PrintUIEntry /Ss /q /n "' + $name + '" /a "' + $settingsFile + '" d g') -WindowStyle Hidden -Wait -PassThru
            if ($save.ExitCode -ne 0 -or !(Test-Path -LiteralPath $settingsFile -PathType Leaf)) { throw "Could not read installed trays from $name." }
            $load = Start-Process $printUI -ArgumentList ('printui.dll,PrintUIEntry /Sr /q /n "' + $queue + '" /a "' + $settingsFile + '" d g r p i') -WindowStyle Hidden -Wait -PassThru
            if ($load.ExitCode -ne 0) { throw "Could not restore driver options to $queue." }
            $managedTrays = @(Get-DriverTrays $queue)
            $missing = @(Get-DriverTrays $name | Where-Object { $_ -notin $managedTrays })
            if ($missing.Count) { throw "The managed Sharp queue is missing physical paper sources: $($missing -join ', ')." }
        } finally { [IO.File]::Delete($settingsFile) }
    }
    $mono = ($routes[$route].monochrome -eq $true) -or ($name -in $MonochromePrinters) -or ("$name $($device.DriverName)" -match 'SHARP.*MX[ -]*M(?![X])')
    if ($mono -and (Get-PrintConfiguration -PrinterName $queue).Color) { Set-PrintConfiguration -PrinterName $queue -Color $false }
    $routes[$route] = @{queue=$queue;printer=$name;monochrome=$mono}
}
foreach ($routeInfo in $routes.Values) {
    $managed = Get-Printer -Full | Where-Object Name -eq $routeInfo.queue
    if ($managed -and $managed.Shared) { Set-Printer -InputObject $managed -Shared $false }
    if ($managed) { $defaultMap[$routeInfo.printer] = $routeInfo.queue }
}
# Keep old capture routes live until Windows confirms each unchecked queue was removed.
foreach ($entry in $removed) { $routes[$entry.Name] = $entry.Value }
Write-JsonFile $original $backup
$config = @{sheetsUrl=$profile.sheetsUrl;secret=$profile.secret;device=$profile.device;computerName=$deviceName;routes=$routes;release=$release}
Write-JsonFile $config $brokerConfig
$action = New-ScheduledTaskAction -Execute $exe -Argument '--broker'
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RestartCount 50 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
try {
    if ($existingTask) { Stop-ScheduledTask -TaskName $taskName }
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger (New-ScheduledTaskTrigger -AtStartup) -Settings $settings -User 'SYSTEM' -RunLevel Highest -Force | Out-Null
    Start-ScheduledTask -TaskName $taskName
    $online = $false
    $deadline = (Get-Date).AddSeconds(60)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 500
        $listener = Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort 515 -State Listen -ErrorAction SilentlyContinue
        if ($listener -and (Get-Process -Id $listener.OwningProcess -ErrorAction SilentlyContinue).Path -eq $exe) { $online=$true;break }
    }
    if (!$online) { throw "Broker did not start. Check $data\broker.log." }
} catch {
    if ($existingTask -and $prior) {
        try {
            Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
            Write-JsonFile $prior $brokerConfig
            Set-ScheduledTask -TaskName $taskName -Action $existingTask.Actions | Out-Null
            Start-ScheduledTask -TaskName $taskName
        } catch {
            Write-Warning "Could not restart the previous print service. Check $data\broker.log."
        }
    }
    throw
}
foreach ($device in $devices) { Set-Printer -InputObject $device -PermissionSDDL $physicalAcl }
foreach ($entry in $removed) {
    Remove-LoggedPrinter $entry $original
    $routes.Remove($entry.Name)
    Write-JsonFile $config $brokerConfig
    $original.Remove($entry.Value.printer)
}
Write-JsonFile $original $backup
# Machine-wide logon launch, running with the signed-in employee's identity.
New-ItemProperty -LiteralPath 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Run' -Name OfficePrintLogger -Value ('"' + $exe + '" --background') -PropertyType String -Force | Out-Null
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('CommonPrograms')) 'Print Logger.lnk'))
$link.TargetPath = $exe
$link.WorkingDirectory = $appFolder
$link.Save()
$link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('CommonPrograms')) 'Print Logger - Assign Employee.lnk'))
$link.TargetPath = Join-Path $appFolder 'PrintLogger-Assign-Employee.exe'
$link.WorkingDirectory = $appFolder
$link.Save()
Register-OnlineUpdateTask
Write-JsonFile @{mode='local-cloud';defaultMap=$defaultMap;release=$release;agentPath=$exe} $clientPath
Write-Host 'Print Logger is installed. Open Print Logger from Start or sign in again.'
