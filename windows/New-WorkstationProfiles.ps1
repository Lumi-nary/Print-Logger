[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string[]]$ComputerName,
    [Parameter(Mandatory=$true)][ValidatePattern('^https://script\.google\.com/macros/s/[A-Za-z0-9_-]+/exec$')][string]$SheetsUrl,
    [Security.SecureString]$SigningSecret,
    [string]$OutputDirectory = (Join-Path $env:LOCALAPPDATA 'Office Print Logger Provisioning')
)
$ErrorActionPreference = 'Stop'
foreach ($name in $ComputerName) {
    if ($name -notmatch '^[a-z0-9][a-z0-9-]{0,62}$') { throw "Invalid Windows computer name: $name" }
}
if (!$SigningSecret) { $SigningSecret = Read-Host 'Office Apps Script PRINT_LOG_SECRET' -AsSecureString }
$master = [Net.NetworkCredential]::new('', $SigningSecret).Password
if ($master.Length -lt 32) { throw 'Use the office signing secret from Apps Script properties.' }
$mac = [Security.Cryptography.HMACSHA256]::new([Text.Encoding]::UTF8.GetBytes($master))
$encoding = [Text.UTF8Encoding]::new($false)
function Protect-ProfileFile([string]$Path) {
    $item = Get-Item -LiteralPath $Path
    $acl = [Security.AccessControl.FileSecurity]::new()
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $acl.SetSecurityDescriptorSddlForm("D:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;$sid)",[Security.AccessControl.AccessControlSections]::Access)
    if ($item.PSObject.Methods['SetAccessControl']) { $item.SetAccessControl($acl) }
    else { [IO.FileSystemAclExtensions]::SetAccessControl($item,$acl) }
}
$null = [IO.Directory]::CreateDirectory($OutputDirectory)
try {
    foreach ($name in $ComputerName) {
        $device = $name.ToUpperInvariant()
        $key = [BitConverter]::ToString($mac.ComputeHash($encoding.GetBytes("printlogger/workstation/v1/$device"))).Replace('-','').ToLowerInvariant()
        $json = @{device=$device;sheetsUrl=$SheetsUrl;secret=$key} | ConvertTo-Json
        $file = Join-Path $OutputDirectory ($device + '.printlogger.json')
        $stage = Join-Path $OutputDirectory ([guid]::NewGuid().ToString('N') + '.tmp')
        try {
            $null = New-Item -ItemType File -Path $stage
            Protect-ProfileFile $stage
            [IO.File]::WriteAllText($stage,$json,$encoding)
            if (Test-Path -LiteralPath $file) {
                Protect-ProfileFile $file
                [IO.File]::Replace($stage,$file,[System.Management.Automation.Language.NullString]::Value)
            } else { [IO.File]::Move($stage,$file) }
        } finally {
            if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage }
        }
        Write-Host "Prepared private IT profile for $device."
    }
} finally { $mac.Dispose() }
