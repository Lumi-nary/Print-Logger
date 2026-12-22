# Read-only support report. Run on the affected PC with Windows PowerShell.
# No document titles, account names, broker configuration or raw log lines.
param([switch]$NoPause)

function Get-EpsonReport {
    $ErrorActionPreference = 'Stop'
    "L6390 on $env:COMPUTERNAME   $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
    $spooler = Get-Service -Name Spooler
    "Windows spooler: $($spooler.Status)"
    if ($spooler.Status -ne 'Running') { return }
    try {
        $task = Get-ScheduledTask -TaskName 'Office Print Logger Broker' -ErrorAction Stop
        if (!$task) { throw 'No visible broker task' }
        "Broker task: $($task.State)"
    } catch { 'Broker task: missing or inaccessible' }
    try {
        $listeners = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
        $listening = @($listeners | Where-Object { $_.Port -eq 515 -and $_.Address.ToString() -eq '127.0.0.1' }).Count -gt 0
        "Local receiver address 127.0.0.1:515 listening: $listening"
        if (!$listening) { 'Run Check status in Print Logger setup to check the receiver.' }
    } catch { 'Local receiver status inaccessible.' }

    $queues = @(Get-Printer -ErrorAction Stop | Where-Object { $_.Name -match 'L6390|EPSON124A01' } | Sort-Object Name)
    if (!$queues.Count) { 'No L6390 queues visible to this account.'; return }
    try { $ports = @(Get-CimInstance -ClassName Win32_TCPIPPrinterPort -Property Name,HostAddress,Protocol,Queue,ByteCount -ErrorAction Stop) }
    catch { $ports = @(); 'TCP/IP port details inaccessible.' }
    foreach ($q in $queues) {
        $capture = $q.Name -like 'Print Logger - *'
        $port = $ports | Where-Object Name -eq $q.PortName
        ''
        "$($q.Name)  [$($q.PrinterStatus)]"
        "  $($q.DriverName)  /  $($q.PortName)"
        if ($capture) {
            $physical = $q.Name.Substring('Print Logger - '.Length)
            $target = $queues | Where-Object Name -eq $physical
            if (!$target) { '  Physical queue missing or inaccessible.' }
            elseif ($target.DriverName -ne $q.DriverName) { '  WARNING: paired drivers differ.' }
            $hash = [Security.Cryptography.SHA256]::Create()
            try { $digest = $hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($physical)) }
            finally { $hash.Dispose() }
            $route = 'pl' + ([BitConverter]::ToString($digest,0,6) -replace '-','').ToLowerInvariant()
            if ($q.PortName -ne "PrintLogger_$route") { '  WARNING: unexpected capture port.' }
            if (!$port) { '  Capture port missing or inaccessible.' }
            elseif ($port.HostAddress -ne '127.0.0.1' -or $port.Protocol -ne 2 -or $port.Queue -cne $route) {
                '  WARNING: local LPR route does not match setup.'
            } elseif (!$port.ByteCount) { '  WARNING: LPR byte counting off or unavailable.' }
            else { '  Local LPR route and byte counting OK.' }
            if ($target -and "$($target.PrinterStatus)" -match 'Error|Offline|Paused') {
                "  WARNING: destination status is $($target.PrinterStatus). Check existing jobs before retrying."
            }
        } elseif ($q.Name -notmatch '\bFax\b' -and $q.DriverName -notmatch '\bFax\b' -and
                  "Print Logger - $($q.Name)" -notin $queues.Name) {
            '  No matching Print Logger queue visible. Check printer selection in setup if logging is needed.'
        }
        try {
            $jobs = @(Get-PrintJob -PrinterName $q.Name -ErrorAction Stop)
            "  Visible jobs: $($jobs.Count)"
            foreach ($job in $jobs) {
                $kind = if ($capture) { 'capture' }
                    elseif ($job.DocumentName -match '^Print Logger ([0-9a-f]{8})-[0-9a-f-]{27}$') { "released $($Matches[1])" }
                    else { 'unidentified' }
                "  #$($job.ID) $kind  $($job.JobStatus)  $($job.Size) bytes  $($job.SubmittedTime)"
            }
        } catch { '  Job details inaccessible.' }
    }

    $log = Join-Path $env:ProgramData 'Office Print Logger\broker.log'
    try {
        $errors = @(Get-Content -LiteralPath $log -Tail 500 | Where-Object {
            $_ -match '^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ ERROR Capture declined or interrupted$'
        })
        if ($errors.Count) { "Last capture error (any printer): $($errors[-1].Substring(0,19))" }
    } catch { 'Broker log inaccessible to this account.' }
}

try { Get-EpsonReport }
catch { 'Could not complete the check. Run Windows PowerShell as administrator on the affected PC.' }
if (!$NoPause) { [void](Read-Host 'Press Enter to close') }
