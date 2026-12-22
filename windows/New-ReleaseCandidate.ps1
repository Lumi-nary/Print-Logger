[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Installer,
    [Parameter(Mandatory)][uri]$PackageUrl
)
$ErrorActionPreference = 'Stop'
if (!$PackageUrl.IsAbsoluteUri -or $PackageUrl.Scheme -ne 'https' -or $PackageUrl.UserInfo) {
    throw 'Specify the HTTPS download URL for this version of the employee installer.'
}
$file = Get-Item -LiteralPath $Installer
if ($file.Length -gt 256MB) { throw 'The update package exceeds the workstation download limit.' }
Add-Type -AssemblyName System.IO.Compression
$bytes = [IO.File]::ReadAllBytes($file.FullName)
$assembly = [Reflection.Assembly]::Load($bytes)
$resources = $assembly.GetManifestResourceNames()
$type = $assembly.GetType('EmployeeSetup',$true)
$protocol = $type.GetField('OnlineUpdateProtocol',[Reflection.BindingFlags]'Static,NonPublic')
if (!$protocol -or $protocol.GetRawConstantValue() -ne 1) { throw 'This installer predates unattended updates.' }
if ($resources -contains 'office-setup.json' -or $resources -contains 'workstation.json' -or $resources -notcontains 'employee.zip') {
    throw 'Choose the credential-free PrintLogger-Employee-Setup.exe from the tested release.'
}
$stream = $assembly.GetManifestResourceStream('employee.zip')
try {
    $zip = [IO.Compression.ZipArchive]::new($stream)
    try {
        $reader = [IO.StreamReader]::new($zip.GetEntry('release.txt').Open())
        try { $version = $reader.ReadToEnd().Trim() } finally { $reader.Dispose() }
        $entry = $zip.GetEntry('release-notes.json')
        if ($entry) {
            $reader = [IO.StreamReader]::new($entry.Open())
            try { $notes = $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
        }
    } finally { $zip.Dispose() }
} finally { $stream.Dispose() }
if ($version -notmatch '^[0-9]{8}-[0-9]{9}$') { throw 'The installer has an invalid release identifier.' }
$hash = [Security.Cryptography.SHA256]::Create()
try { $digest = [BitConverter]::ToString($hash.ComputeHash($bytes)).Replace('-','').ToLowerInvariant() }
finally { $hash.Dispose() }
$manifest = [ordered]@{version=$version;url=$PackageUrl.AbsoluteUri;size=$bytes.Length;sha256=$digest}
if ($notes) {
    $manifest.requireConsent = $true
    $manifest.displayVersion = $notes.displayVersion
    $manifest.changelog = @($notes.changelog)
}
$manifest | ConvertTo-Json -Compress
