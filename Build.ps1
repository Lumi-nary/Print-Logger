[CmdletBinding()]
param([switch]$SkipDependencyInstall, [switch]$LocalReleaseOnly)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) { py -3 -m venv .venv; if ($LASTEXITCODE) { throw 'Python environment creation failed.' } }
if (!$SkipDependencyInstall) {
    & $python -m pip install -r requirements.txt 'pyinstaller==6.22.3'
    if ($LASTEXITCODE) { throw 'Dependency installation failed.' }
}
$version = Get-Date -Format 'yyyyMMdd-HHmmssfff'
$release = Join-Path $PSScriptRoot ('dist\releases\' + $version)
& $python -m PyInstaller --noconfirm --clean --windowed --onedir --name PrintLogger --distpath $release --add-data 'printlogger/web;printlogger/web' print_logger.py
if ($LASTEXITCODE) { throw 'Packaging failed.' }
$bundle = Join-Path $release 'PrintLogger'
$assignment = Join-Path $bundle 'PrintLogger-Assign-Employee.exe'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
& $compiler /nologo /target:winexe /platform:x64 /optimize+ "/out:$assignment" /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Web.Extensions.dll (Join-Path $PSScriptRoot 'windows\AssignEmployee.cs')
if ($LASTEXITCODE) { throw 'Could not build the Assign Employee utility.' }
$uninstall = Join-Path $bundle 'Uninstall.exe'
$uninstallScript = Join-Path $PSScriptRoot 'windows\Uninstall.ps1'
& $compiler /nologo /target:winexe /platform:x64 /optimize+ "/out:$uninstall" "/resource:$uninstallScript,Uninstall.ps1" /r:System.Windows.Forms.dll /r:System.Drawing.dll (Join-Path $PSScriptRoot 'windows\Uninstall.cs')
if ($LASTEXITCODE) { throw 'Could not build the Print Logger uninstaller.' }
Set-Content -LiteralPath (Join-Path $bundle 'release.txt') -Value $version -Encoding ASCII
$notes = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'release-notes.json') | ConvertFrom-Json
@{build=$version;version=$notes.displayVersion.TrimStart('v')} | ConvertTo-Json -Compress |
    Set-Content -LiteralPath (Join-Path $bundle '_internal\build-info.json') -Encoding ASCII
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'release-notes.json') -Destination $bundle
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'windows\Install.ps1'),(Join-Path $PSScriptRoot 'windows\SetupMaintenance.ps1') -Destination $bundle -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'windows\New-WorkstationProfiles.ps1') -Destination $bundle -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'windows\New-EmployeeInstaller.ps1'),(Join-Path $PSScriptRoot 'windows\EmployeeSetup.cs') -Destination $bundle -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'README.md'),(Join-Path $PSScriptRoot 'LICENSE'),(Join-Path $PSScriptRoot 'NOTICE') -Destination $bundle -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'assets') -Destination $bundle -Recurse -Force
New-Item -ItemType Directory -Path (Join-Path $bundle 'docs') -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'docs\installation.md') -Destination (Join-Path $bundle 'docs') -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'windows\Setup-PrintLoggerInbox.ps1') -Destination $bundle -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'windows\New-ReleaseCandidate.ps1') -Destination $bundle -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'google-sheets\Code.gs') -Destination $bundle -Force
$pending = Join-Path $release 'PrintLogger-Windows-x64.zip'
$archive = Join-Path $PSScriptRoot 'dist\PrintLogger-Windows-x64.zip'
& (Join-Path $bundle 'New-EmployeeInstaller.ps1') -PackageFolder $bundle -OutFile (Join-Path $release 'PrintLogger-Employee-Setup.exe')
Compress-Archive -LiteralPath $bundle -DestinationPath $pending
if ($LocalReleaseOnly) { Write-Output $release; return }
if (Test-Path -LiteralPath $archive) { [IO.File]::Replace($pending,$archive,[System.Management.Automation.Language.NullString]::Value) }
else { [IO.File]::Move($pending,$archive) }
Copy-Item -LiteralPath (Join-Path $release 'PrintLogger-Employee-Setup.exe') -Destination (Join-Path $PSScriptRoot 'dist\PrintLogger-Employee-Setup.exe') -Force
Copy-Item -LiteralPath $assignment -Destination (Join-Path $PSScriptRoot 'dist\PrintLogger-Assign-Employee.exe') -Force
Copy-Item -LiteralPath $uninstall -Destination (Join-Path $PSScriptRoot 'dist\Uninstall.exe') -Force
Set-Content -LiteralPath (Join-Path $PSScriptRoot 'dist\current.txt') -Value ("releases\$version\PrintLogger") -Encoding UTF8
