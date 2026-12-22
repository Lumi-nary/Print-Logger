param([Parameter(Mandatory=$true)][string]$Installer,[string]$ExpectedDevice,[string]$ExpectedOfficeUrl)
$ErrorActionPreference = 'Stop'
$assembly = [Reflection.Assembly]::LoadFile((Resolve-Path -LiteralPath $Installer).Path)
$stream = $assembly.GetManifestResourceStream('workstation.json')
$office = $assembly.GetManifestResourceStream('office-setup.json')
if ($ExpectedOfficeUrl) {
    if (!$office -or $stream) { throw 'The office installer must work without a workstation-specific profile.' }
    $reader = [IO.StreamReader]::new($office)
    try { $setup = $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
    if ($setup.sheetsUrl -cne $ExpectedOfficeUrl -or $setup.setupCode -cnotmatch '^[0-9a-f]{64}$') {
        throw 'The office installer has invalid enrollment settings.'
    }
} elseif ($office) {
    $office.Dispose()
    throw 'Only the office setup EXE should include enrollment settings.'
}
if ($ExpectedDevice) {
    $reader = [IO.StreamReader]::new($stream)
    try { $profile = $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
    if ($profile.device -cne $ExpectedDevice -or $profile.secret -cnotmatch '^[0-9a-f]{64}$') {
        throw 'The installer must contain only the selected workstation profile.'
    }
} elseif ($stream) {
    $stream.Dispose()
    throw 'The upgrade installer must not include credentials.'
}
$tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
$folder = [IO.Path]::GetFullPath((Join-Path $tempRoot ('print-logger-employee-smoke-' + [guid]::NewGuid().ToString('N'))))
try {
    $method = $assembly.GetType('EmployeeSetup').GetMethod('ExtractPackage',[Reflection.BindingFlags]'NonPublic,Static')
    $null = $method.Invoke($null,[object[]]@($folder))
    foreach ($entry in @('PrintLogger.exe','Install.ps1','SetupMaintenance.ps1','release.txt','PrintLogger-Assign-Employee.exe','LICENSE','NOTICE','_internal\printlogger\web\index.html')) {
        if (!(Test-Path -LiteralPath (Join-Path $folder $entry))) { throw "Installer asset is missing: $entry" }
    }
    foreach ($name in 'Install.ps1','SetupMaintenance.ps1') {
        $source = Join-Path (Join-Path (Split-Path -Parent $PSScriptRoot) 'windows') $name
        if ((Get-FileHash -LiteralPath $source).Hash -ne (Get-FileHash -LiteralPath (Join-Path $folder $name)).Hash) {
            throw "The installer contains an outdated $name."
        }
    }
    foreach ($name in 'LICENSE','NOTICE') {
        $source = Join-Path (Split-Path -Parent $PSScriptRoot) $name
        if ((Get-FileHash -LiteralPath $source).Hash -ne (Get-FileHash -LiteralPath (Join-Path $folder $name)).Hash) {
            throw "The installer contains an outdated $name."
        }
    }
    if ((Get-Content -Raw -LiteralPath (Join-Path $folder 'release.txt')).Trim() -notmatch '^\d{8}-\d{9}$') {
        throw 'The installer is missing its release identifier.'
    }
    Write-Host 'Verified bootstrap extraction, Windows service installer, and employee form.'
} finally {
    if ([IO.Path]::GetDirectoryName($folder).TrimEnd('\') -eq $tempRoot.TrimEnd('\') -and (Test-Path -LiteralPath $folder)) {
        Remove-Item -LiteralPath $folder -Recurse -Force
    }
}
