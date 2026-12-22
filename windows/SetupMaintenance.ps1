function Test-OfficePrinter($Printer) {
    "$($Printer.Name) $($Printer.DriverName)" -match 'Epson|Sharp|\bHP(?=\b|LaserJet|OfficeJet|DeskJet|Smart)|Hewlett[ -]?Packard|\b(LaserJet|OfficeJet|DeskJet|DesignJet)\b'
}

function Test-VerifiedPrinter($Printer) {
    "$($Printer.Name) $($Printer.DriverName)" -match 'Epson|Sharp'
}

function Get-SetupPrinters($Inventory, $SavedNames) {
    foreach ($printer in $Inventory) {
        if ($printer.Type -ne 'Local' -or $printer.Name -like 'Print Logger - *' -or
            $printer.Name.StartsWith('\\') -or $printer.PortName -like '\\*' -or
            $printer.PortName -match '^(FILE:|PORTPROMPT:|NUL:|PrintLogger_|Microsoft\.Office\.OneNote|SHRFAX:|XPSPort:)' ) { continue }
        if ($printer.Name -in $SavedNames -or $printer.PortName -match '^(USB\d+|WSD-|IP_|DOT4_|LPT\d+:|COM\d+:)' -or
            (Test-OfficePrinter $printer) -or $printer.PortName -in $script:tcpPrinterPorts) {
            $printer
        }
    }
}

function Get-DriverTrays([string]$Name) {
    Add-Type -AssemblyName System.Drawing
    $driver = [Drawing.Printing.PrinterSettings]::new()
    $driver.PrinterName = $Name
    if (!$driver.IsValid) { throw "Windows could not read paper sources for $Name." }
    $driver.PaperSources | ForEach-Object SourceName
}

function Register-OnlineUpdateTask {
    $name = 'Office Print Logger Update'
    $launcher = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    # Resolve the active release at run time so an update never replaces its own task.
    $argsText = '-NoProfile -NonInteractive -WindowStyle Hidden -Command "$exe=(Get-ScheduledTask -TaskName ''Office Print Logger Broker'').Actions[0].Execute; exit (Start-Process -FilePath $exe -ArgumentList ''--update'' -WindowStyle Hidden -Wait -PassThru).ExitCode"'
    $priorTask = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if ($priorTask -and $priorTask.Actions[0].Execute -eq $launcher -and $priorTask.Actions[0].Arguments -ceq $argsText) { return }
    $action = New-ScheduledTaskAction -Execute $launcher -Argument $argsText
    $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Hours 1)
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -User 'SYSTEM' -RunLevel Highest -Force | Out-Null
}

function Get-PrinterConnectionStatus($Printer) {
    $port = Get-PrinterPort -Name $Printer.PortName -ErrorAction SilentlyContinue
    $address = $null
    if (!$port.PrinterHostAddress -or ![Net.IPAddress]::TryParse($port.PrinterHostAddress, [ref]$address) -or
        [Net.IPAddress]::IsLoopback($address) -or $port.PortNumber -lt 1 -or $port.PortNumber -gt 65535) {
        return "  Windows port: $($Printer.PortName)"
    }
    $endpoint = [Net.IPEndPoint]::new($address, $port.PortNumber)
    $client = [Net.Sockets.TcpClient]::new($address.AddressFamily)
    try {
        $connected = $client.ConnectAsync($address, $port.PortNumber).Wait(2000)
    } catch { $connected = $false }
    finally { $client.Dispose() }
    if ($connected) { return "  Printer port $endpoint reachable" }
    $route = Find-NetRoute -RemoteIPAddress $address.IPAddressToString -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($route) { return "  Printer port $endpoint unreachable via $($route.InterfaceAlias)" }
    "  Printer port $endpoint unreachable"
}

function Get-SetupStatus {
    $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    $listener = Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort 515 -State Listen -ErrorAction SilentlyContinue
    $process = if ($listener) { Get-Process -Id $listener.OwningProcess -ErrorAction SilentlyContinue }
    $startup = (Get-ItemProperty -LiteralPath 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Run' -Name OfficePrintLogger -ErrorAction SilentlyContinue).OfficePrintLogger
    "Computer: $env:COMPUTERNAME"
    if ($prior.device) { "Print Logger workstation: $($prior.device)" }
    "Installed release: $installedLabel"
    "Setup release: $release"
    $updater = Get-ScheduledTask -TaskName 'Office Print Logger Update' -ErrorAction SilentlyContinue
    if ($updater) { "Online update task: $($updater.State)" } else { 'Online update task: missing' }
    if ($task) { "Broker task: $($task.State)" } else { 'Broker task: missing' }
    if ($task -and $process -and $process.Path -eq $task.Actions[0].Execute) { 'Print receiver: listening' }
    else { 'Print receiver: unavailable' }
    if ($task -and $startup -eq ('"' + $task.Actions[0].Execute + '" --background')) { 'Employee app at sign-in: configured' }
    else { 'Employee app at sign-in: needs repair' }
    if ($prior.device) {
        try { Assert-ProfileReachable $brokerConfig; 'Google employee directory: connected' } catch { "Google employee directory: $($_.Exception.Message)" }
    } else { 'Google employee directory: missing workstation configuration' }
    ''
    'Printers selected for logging'
    $inventory = @(Get-Printer -Full)
    if (!$savedNames.Count) { '(none)' }
    foreach ($entry in $prior.routes.PSObject.Properties) {
        $routeInfo = $entry.Value
        $physical = $inventory | Where-Object Name -eq $routeInfo.printer
        $managed = $inventory | Where-Object Name -eq $routeInfo.queue
        $port = Get-PrinterPort -Name ('PrintLogger_' + $entry.Name) -ErrorAction SilentlyContinue
        if (!$physical) { $state = 'physical queue missing' }
        elseif (!$managed -or $managed.DriverName -ne $physical.DriverName -or $managed.PortName -ne $port.Name -or
            $port.PrinterHostAddress -ne '127.0.0.1' -or $port.LprQueueName -ne $entry.Name) { $state = 'capture queue needs repair' }
        elseif (([Security.AccessControl.RawSecurityDescriptor]::new($physical.PermissionSDDL)).GetSddlForm('Access') -ne
            ([Security.AccessControl.RawSecurityDescriptor]::new($physicalAcl)).GetSddlForm('Access')) { $state = 'physical printer permissions need repair' }
        else { $state = "capture configured, Windows printer status $($physical.PrinterStatus)" }
        "$($routeInfo.printer) - $state"
        if ($physical) { Get-PrinterConnectionStatus $physical }
        if ($managed -and $physical.DriverName -match 'Sharp') {
            "  Managed paper sources: $((Get-DriverTrays $routeInfo.queue) -join ', ')"
        }
    }
}

function Show-SetupWindow($Available, $SavedNames, [bool]$Installed) {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    [Windows.Forms.Application]::EnableVisualStyles()
    $form = [Windows.Forms.Form]::new()
    $form.Text = "Office Print Logger - $env:COMPUTERNAME"
    $form.ClientSize = [Drawing.Size]::new(550,360)
    $form.FormBorderStyle = 'FixedDialog'
    $form.MaximizeBox = $false
    $form.StartPosition = 'CenterScreen'
    $form.AutoScaleMode = 'Font'
    $label = [Windows.Forms.Label]::new()
    $label.SetBounds(16,15,518,25)
    $label.Text = if ($Installed) { "Installed: $installedLabel     Setup: $release" } else { "Install Print Logger     Release $release" }
    $form.Controls.Add($label)
    $hint = [Windows.Forms.Label]::new()
    $hint.SetBounds(16,48,518,40)
    $hint.Text = 'Check the printers to log on this PC. Unchecked printers use direct printing.'
    $form.Controls.Add($hint)
    $list = [Windows.Forms.CheckedListBox]::new()
    $list.CheckOnClick = $true
    $list.HorizontalScrollbar = $true
    $list.SetBounds(16,89,518,174)
    $form.Controls.Add($list)
    $names = @(@($Available | ForEach-Object Name) + @($SavedNames) | Where-Object { $_ } | Sort-Object -Unique)
    foreach ($name in $names) {
        $item = $Available | Where-Object Name -eq $name
        $title = if ($item) { "$name  ($($item.PortName))" } else { "$name  (physical queue missing)" }
        $checked = if ($Installed) { $name -in $SavedNames } else { Test-VerifiedPrinter $item }
        $null = $list.Items.Add($title, [bool]$checked)
    }
    function Add-SetupButton($title,$x,$y,$width,$handler) {
        $button = [Windows.Forms.Button]::new()
        $button.Text = $title
        $button.SetBounds($x,$y,$width,31)
        $button.Add_Click($handler)
        $form.Controls.Add($button)
        $button
    }
    $applyTitle = if ($Installed) { 'Apply printer selection' } else { 'Install' }
    $apply = Add-SetupButton $applyTitle 16 272 160 {
        $form.Tag = [pscustomobject]@{Action='Apply';Names=@(foreach ($i in $list.CheckedIndices) { $names[$i] })}
        $form.Close()
    }
    if ($Installed) {
        $repairTitle = if ($release -eq $client.release) { 'Repair' } else { 'Update / repair' }
        $repair = Add-SetupButton $repairTitle 185 272 140 {
            $form.Tag = [pscustomobject]@{Action='Repair';Names=@($SavedNames)}
            $form.Close()
        }
        $null = Add-SetupButton 'Check status' 335 272 120 {
            $form.UseWaitCursor = $true
            try { $report = (Get-SetupStatus) -join [Environment]::NewLine }
            catch { $report = $_.Exception.Message }
            finally { $form.UseWaitCursor = $false }
            $null = [Windows.Forms.MessageBox]::Show($form,$report,'Print Logger status')
        }
        $list.Add_ItemCheck({ $repair.Enabled = $false })
        if ($client.release -gt $release) {
            $apply.Enabled = $false
            $repair.Enabled = $false
            $list.Enabled = $false
            $hint.Text = 'This PC has a newer release. Open its setup EXE to change or repair the installation.'
        }
    }
    $cancel = Add-SetupButton 'Close' 434 316 100 { $form.Close() }
    $form.CancelButton = $cancel
    try { $null = $form.ShowDialog(); $form.Tag } finally { $form.Dispose() }
}

function Remove-LoggedPrinter($Entry, $Original) {
    $name = $Entry.Value.printer
    $queueName = $Entry.Value.queue
    $portName = 'PrintLogger_' + $Entry.Name
    if ($queueName -ne ('Print Logger - ' + $name) -or $Entry.Name -notmatch '^pl[0-9a-f]{12}$') { throw "Invalid capture route for $name." }
    $printers = @(Get-Printer -Full)
    $physical = $printers | Where-Object Name -eq $name
    $queue = $printers | Where-Object Name -eq $queueName
    $port = Get-PrinterPort -Name $portName -ErrorAction SilentlyContinue
    if (($queue -and $queue.PortName -ne $portName) -or
        ($port -and ($port.PrinterHostAddress -ne '127.0.0.1' -or $port.LprQueueName -ne $Entry.Name))) {
        throw "Another printer uses the capture queue or port for $name."
    }
    if ($physical -and !$Original[$name]) { throw "Missing original printer permissions for $name." }
    try {
        if ($queue) {
            if (!$queue.PermissionSDDL) { throw "Cannot read access permissions for $queueName." }
            Set-Printer -InputObject $queue -PermissionSDDL $physicalAcl
            if (@(Get-PrintJob -PrinterName $queueName | Where-Object { !($_.JobStatus -band 0x1080) }).Count) {
                throw "Finish the pending jobs in $queueName before unchecking it."
            }
        }
        if ($physical) { Set-Printer -InputObject $physical -PermissionSDDL $Original[$name] }
        if ($queue) { Remove-Printer -InputObject $queue }
    } catch {
        if ($physical) { Set-Printer -InputObject $physical -PermissionSDDL $physical.PermissionSDDL -ErrorAction SilentlyContinue }
        if ($queue -and $queue.PermissionSDDL) { Set-Printer -InputObject $queue -PermissionSDDL $queue.PermissionSDDL -ErrorAction SilentlyContinue }
        throw
    }
    if ($port -and $portName -notin @((Get-Printer).PortName)) { Remove-PrinterPort -InputObject $port }
}
