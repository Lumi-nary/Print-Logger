[CmdletBinding()]
param(
    [string]$PackageFolder = $(if (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'PrintLogger.exe')) { $PSScriptRoot } else { Split-Path -Parent $PSScriptRoot }),
    [string]$ProfilePath,
    [ValidatePattern('^https://script\.google\.com/macros/s/[A-Za-z0-9_-]+/exec$')][string]$OfficeUrl,
    [string]$ReuseOfficeSetupFrom,
    [string]$OutFile = (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'PrintLogger-Employee-Setup.exe')
)
$ErrorActionPreference = 'Stop'
if (!(Test-Path -LiteralPath (Join-Path $PackageFolder 'PrintLogger.exe'))) {
    $dist = Join-Path $PackageFolder 'dist'
    $PackageFolder = Join-Path $dist ((Get-Content -Raw -LiteralPath (Join-Path $dist 'current.txt')).Trim())
}
$folder = (Resolve-Path -LiteralPath $PackageFolder).Path
if ($ProfilePath -and $OfficeUrl) { throw 'Choose a workstation repair profile or an office web app URL.' }
if ($ReuseOfficeSetupFrom -and !$OfficeUrl) { throw 'Specify the new office web app URL when reusing an existing setup code.' }
$profile = $null
$office = $null
if ($OfficeUrl) {
    if ($ReuseOfficeSetupFrom) {
        $existingPath = (Resolve-Path -LiteralPath $ReuseOfficeSetupFrom).Path
        $assembly = [Reflection.Assembly]::Load([IO.File]::ReadAllBytes($existingPath))
        $resource = $assembly.GetManifestResourceStream('office-setup.json')
        if (!$resource) { throw 'Choose an existing office setup EXE.' }
        $reader = [IO.StreamReader]::new($resource)
        try { $previousSetup = $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
        $code = $previousSetup.setupCode
        if ($code -cnotmatch '^[0-9a-f]{64}$') { throw 'The previous office setup code is invalid.' }
    } else {
        $bytes = [byte[]]::new(32)
        $random = [Security.Cryptography.RandomNumberGenerator]::Create()
        try { $random.GetBytes($bytes) } finally { $random.Dispose() }
        $code = [BitConverter]::ToString($bytes).Replace('-','').ToLowerInvariant()
    }
    $office = @{ sheetsUrl = $OfficeUrl; setupCode = $code }
}
if ($ProfilePath) {
    $profile = Get-Content -Raw -LiteralPath $ProfilePath | ConvertFrom-Json
    if ($profile.device -cnotmatch '^[A-Z0-9][A-Z0-9-]{0,62}$' -or
        $profile.secret -cnotmatch '^[0-9a-f]{64}$' -or
        $profile.sheetsUrl -notmatch '^https://script\.google\.com/macros/s/[A-Za-z0-9_-]+/exec$') {
        throw 'Choose a valid .printlogger.json profile issued by IT.'
    }
}
$work = Join-Path ([IO.Path]::GetTempPath()) ('OfficePrintSetup-' + [guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $work
$zip = Join-Path $work 'employee.zip'
$settings = Join-Path $work 'workstation.json'
$deviceFile = Join-Path $work 'workstation-name.txt'
$compiled = Join-Path $work 'Setup.exe'
try {
    $resources = @("/resource:$zip,employee.zip")
    if ($profile -or $office) {
        $acl = [Security.AccessControl.DirectorySecurity]::new()
        $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        $acl.SetSecurityDescriptorSddlForm("D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;$sid)")
        Set-Acl -LiteralPath $work -AclObject $acl
    }
    if ($profile) {
        [IO.File]::WriteAllText($settings,($profile | Select-Object device,sheetsUrl,secret | ConvertTo-Json),[Text.UTF8Encoding]::new($false))
        [IO.File]::WriteAllText($deviceFile,$profile.device,[Text.UTF8Encoding]::new($false))
        $resources += "/resource:$settings,workstation.json","/resource:$deviceFile,workstation-name.txt"
    } elseif ($office) {
        [IO.File]::WriteAllText($settings,($office | ConvertTo-Json),[Text.UTF8Encoding]::new($false))
        $resources += "/resource:$settings,office-setup.json"
    }
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::Open($zip, [IO.Compression.ZipArchiveMode]::Create)
    try {
        $files = @(Get-Item -LiteralPath (Join-Path $folder 'PrintLogger.exe'),(Join-Path $folder 'Install.ps1'),(Join-Path $folder 'SetupMaintenance.ps1'),(Join-Path $folder 'release.txt'),(Join-Path $folder 'PrintLogger-Assign-Employee.exe'))
        foreach ($name in 'release-notes.json','LICENSE','NOTICE') {
            $metadataFile = Join-Path $folder $name
            if (Test-Path -LiteralPath $metadataFile -PathType Leaf) { $files += Get-Item -LiteralPath $metadataFile }
        }
        $files += @(Get-ChildItem -LiteralPath (Join-Path $folder '_internal') -File -Recurse -Force)
        foreach ($file in $files) {
            $entry = $file.FullName.Substring($folder.Length + 1).Replace('\','/')
            $null = [IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive,$file.FullName,$entry)
        }
    } finally { $archive.Dispose() }
    $csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    & $csc /nologo /target:winexe /platform:x64 /optimize+ "/out:$compiled" @resources /r:System.Windows.Forms.dll /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll (Join-Path $PSScriptRoot 'EmployeeSetup.cs')
    if ($LASTEXITCODE) { throw 'Could not build the employee installer.' }
    $destination = [IO.Path]::GetFullPath($OutFile)
    [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($destination)) | Out-Null
    if ($profile -or $office) {
        $fileAcl = [Security.AccessControl.FileSecurity]::new()
        $fileAcl.SetSecurityDescriptorSddlForm("D:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;$sid)")
        $stagedExe = Join-Path ([IO.Path]::GetDirectoryName($destination)) ('.printlogger-' + [guid]::NewGuid().ToString('N') + '.tmp')
        try {
            $null = New-Item -ItemType File -Path $stagedExe
            Set-Acl -LiteralPath $stagedExe -AclObject $fileAcl
            [IO.File]::Copy($compiled,$stagedExe,$true)
            if (Test-Path -LiteralPath $destination) {
                Set-Acl -LiteralPath $destination -AclObject $fileAcl
                [IO.File]::Replace($stagedExe,$destination,[System.Management.Automation.Language.NullString]::Value)
            } else { [IO.File]::Move($stagedExe,$destination) }
        } finally {
            if (Test-Path -LiteralPath $stagedExe) { Remove-Item -LiteralPath $stagedExe -Force }
        }
    } else {
        [IO.File]::Copy($compiled,$destination,$true)
    }
    Write-Host "Employee installer ready: $destination"
    if ($office) {
        $sha = [Security.Cryptography.SHA256]::Create()
        try { $digest = $sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($office.setupCode)) } finally { $sha.Dispose() }
        $fingerprint = [BitConverter]::ToString($digest).Replace('-','').ToLowerInvariant()
        Write-Host "Apps Script property PRINT_LOG_SETUP_CODE_HASH = $fingerprint"
    }
} finally {
    foreach ($file in @($zip,$settings,$deviceFile,$compiled)) { if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file -Force } }
    if ((Get-ChildItem -Force -LiteralPath $work | Measure-Object).Count -eq 0) { [IO.Directory]::Delete($work) }
}
