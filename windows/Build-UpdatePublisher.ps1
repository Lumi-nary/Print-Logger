[CmdletBinding()]
param([string]$OutFile = (Join-Path (Split-Path -Parent $PSScriptRoot) 'dist\PrintLogger-Update-Publisher.exe'))

$ErrorActionPreference = 'Stop'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$automation = Join-Path $env:WINDIR 'Microsoft.NET\assembly\GAC_MSIL\System.Management.Automation\v4.0_3.0.0.0__31bf3856ad364e35\System.Management.Automation.dll'
$output = [IO.Path]::GetFullPath($OutFile)
$null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($output))
$manifest = Join-Path $PSScriptRoot 'New-ReleaseCandidate.ps1'
& $compiler /nologo /target:winexe /platform:x64 /optimize+ "/out:$output" "/resource:$manifest,New-ReleaseCandidate.ps1" "/r:$automation" /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Web.Extensions.dll (Join-Path $PSScriptRoot 'UpdatePublisher.cs')
if ($LASTEXITCODE) { throw 'Could not build the update publisher.' }
Write-Output $output
