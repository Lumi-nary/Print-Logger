param()
$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path -Parent $PSScriptRoot) 'windows\SetupMaintenance.ps1')
function Assert($Value,$Message) { if (!$Value) { throw $Message } }
$printer = [pscustomobject]@{ Name='EPSON USB'; DriverName='EPSON'; Type='Local'; PortName='USB001'; PermissionSDDL='original' }
$sharp = [pscustomobject]@{ Name='Office Sharp'; DriverName='SHARP'; Type='Local'; PortName='192.0.2.1' }
$other = [pscustomobject]@{ Name='Office Color'; DriverName='Generic'; Type='Local'; PortName='OfficeTCP' }
$queue = [pscustomobject]@{ Name='Print Logger - EPSON USB'; PortName='PrintLogger_pl012345abcdef'; PermissionSDDL='capture' }
$pdf = [pscustomobject]@{ Name='Print to PDF'; Type='Local'; PortName='PORTPROMPT:' }
$script:tcpPrinterPorts = @('OfficeTCP','192.0.2.1')
$available = @(Get-SetupPrinters @($printer,$sharp,$other,$queue,$pdf) @())
Assert ($available.Count -eq 3) 'Discovery must include physical USB and TCP printers only.'
$hp = [pscustomobject]@{Name='HP Smart Tank 210-220 series [000000]';DriverName='Microsoft IPP Class Driver';Type='Local';PortName='VendorPort'}
Assert ((Test-OfficePrinter $hp) -and @(Get-SetupPrinters @($hp) @()).Count -eq 1) 'Discover the HP Smart Tank on its vendor port.'
Assert (!(Test-VerifiedPrinter $hp)) 'Unverified HP printers must not be selected by default.'

# Drive the same WinForms dialog as the packaged installer using an isolated inventory.
Add-Type -AssemblyName System.Windows.Forms
$release = '20261203-100000000'
$client = @{release=$release}
$installedLabel = $release
function Invoke-TestWindow($isInstalled,$buttonName,$toggle) {
    $timer = [Windows.Forms.Timer]::new()
    $timer.Interval = 80
    $timer.Add_Tick({
        $dialog = [Windows.Forms.Application]::OpenForms | Select-Object -First 1
        if (!$dialog) { return }
        $timer.Stop()
        $list = $dialog.Controls | Where-Object { $_ -is [Windows.Forms.CheckedListBox] }
        if ($toggle) { $list.SetItemChecked(0,!$list.GetItemChecked(0)) }
        $button = $dialog.Controls | Where-Object Text -eq $buttonName
        if (!$button -or !$button.Enabled) { $dialog.Close(); return }
        $button.PerformClick()
    })
    $timer.Start()
    try { Show-SetupWindow $available @($sharp.Name) $isInstalled } finally { $timer.Dispose() }
}
$new = Invoke-TestWindow $false 'Install' $true
Assert ($new.Action -eq 'Apply' -and $new.Names.Count -eq 1 -and $sharp.Name -in $new.Names) 'New install must honor the edited checkboxes.'
$choice = Invoke-TestWindow $true 'Apply printer selection' $true
Assert ($choice.Names.Count -eq 2 -and $printer.Name -in $choice.Names -and $sharp.Name -in $choice.Names) 'Configure must preselect the existing printer.'
$client.release = '20261202-100000000'
$update = Invoke-TestWindow $true 'Update / repair' $false
Assert ($update.Action -eq 'Repair' -and $update.Names.Count -eq 1 -and $sharp.Name -in $update.Names) 'Update must retain the saved printer selection.'
$client.release = $release
$repair = Invoke-TestWindow $true 'Repair' $false
Assert ($repair.Action -eq 'Repair') 'Same-release setup must offer repair.'
Assert (!(Invoke-TestWindow $true 'Close' $false)) 'Closing setup must have no apply action.'

$entry = [pscustomobject]@{Name='pl012345abcdef'; Value=@{printer=$printer.Name;queue=$queue.Name}}
$physicalAcl = 'restricted'
$printer.PermissionSDDL = $physicalAcl
$port = [pscustomobject]@{Name=$queue.PortName;PrinterHostAddress='127.0.0.1';LprQueueName=$entry.Name}
$state = @{printers=@($printer,$queue,$other);port=$port;pending=$true;permissions=@{}}
function Get-Printer { param([switch]$Full) $state.printers }
function Get-PrinterPort { param($Name,$ErrorAction) $state.port }
function Get-PrintJob { param($PrinterName) if ($state.pending) { [pscustomobject]@{JobStatus=1} } }
function Set-Printer { param($InputObject,$PermissionSDDL,$ErrorAction) $state.permissions[$InputObject.Name]=$PermissionSDDL }
function Remove-Printer { param($InputObject) $state.printers=@($state.printers | Where-Object Name -ne $InputObject.Name) }
function Remove-PrinterPort { param($InputObject) $state.port=$null }
$original = @{$printer.Name='saved ACL'}
try { Remove-LoggedPrinter $entry $original; throw 'Missed queued job' }
catch { if ($_.Exception.Message -notlike '*pending jobs*') { throw } }
Assert ($queue.Name -in $state.printers.Name -and $state.permissions[$queue.Name] -eq 'capture') 'A pending job must retain its queue and permissions.'
$state.pending=$false
Remove-LoggedPrinter $entry $original
Assert ($queue.Name -notin $state.printers.Name -and !$state.port -and $state.permissions[$printer.Name] -eq 'saved ACL' -and $other.Name -in $state.printers.Name) 'Unchecking must restore just the selected physical queue.'
Write-Host 'Verified actual setup dialog selections, update, repair, close, removal and pending-job protection.'
