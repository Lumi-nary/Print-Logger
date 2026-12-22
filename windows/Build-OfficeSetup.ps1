[CmdletBinding()]
param([Parameter(Mandatory)][string]$ReleaseDirectory, [Parameter(Mandatory)][string]$OutputDirectory)

$ErrorActionPreference = 'Stop'
$bundle = Join-Path $ReleaseDirectory 'PrintLogger'
$employee = Join-Path $ReleaseDirectory 'PrintLogger-Employee-Setup.exe'
$output = Join-Path ([IO.Path]::GetFullPath($OutputDirectory)) 'PrintLogger-Office-Setup.exe'
$buildSource = Join-Path $PSScriptRoot 'OfficeSetup.cs'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$work = Join-Path ([IO.Path]::GetTempPath()) ('PrintLoggerOfficePackage-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work | Out-Null
try {
    $zip = Join-Path $work 'employee.zip'
    $stream = [IO.File]::OpenRead($employee)
    $pe = [System.Reflection.PortableExecutable.PEReader]::new($stream)
    try {
        $meta = [System.Reflection.Metadata.PEReaderExtensions]::GetMetadataReader($pe)
        $resources = @(foreach ($handle in $meta.ManifestResources) { $meta.GetManifestResource($handle) })
        if ($resources.Count -ne 1 -or $meta.GetString($resources[0].Name) -ne 'employee.zip') { throw 'Unexpected employee installer resources.' }
        $data = [byte[]]$pe.GetSectionData($pe.PEHeaders.CorHeader.ResourcesDirectory.RelativeVirtualAddress).GetContent()
        $offset = [int]$resources[0].Offset
        $size = [BitConverter]::ToInt32($data, $offset)
        $payload = [byte[]]::new($size)
        [Array]::Copy($data, $offset + 4, $payload, 0, $size)
        [IO.File]::WriteAllBytes($zip, $payload)
    } finally { $pe.Dispose(); $stream.Dispose() }

    $script = Join-Path $bundle 'New-EmployeeInstaller.ps1'
    $employeeSource = Join-Path $bundle 'EmployeeSetup.cs'
    & $compiler /nologo /target:winexe /platform:x64 /optimize+ "/out:$output" "/resource:$zip,employee.zip" "/resource:$script,New-EmployeeInstaller.ps1" "/resource:$employeeSource,EmployeeSetup.cs" /r:System.Drawing.dll /r:System.Windows.Forms.dll /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll $buildSource
    if ($LASTEXITCODE) { throw 'Office setup generator build failed.' }

    # Generate a disposable, fictitious office setup to verify that only the private
    # output receives the enrollment code. Neither the code nor private EXE leaves this directory.
    $private = Join-Path $work 'demo-private-installer.exe'
    $assembly = [Reflection.Assembly]::Load([IO.File]::ReadAllBytes($output))
    $method = $assembly.GetType('OfficeSetup').GetMethod('CreatePrivateInstaller',[Reflection.BindingFlags]'NonPublic,Static')
    $create = $method.CreateDelegate([Func[string,string,string]])
    $hash = $create.Invoke('https://script.google.com/macros/s/demo/exec',[string]$private)
    $test = [Reflection.Assembly]::Load([IO.File]::ReadAllBytes($private))
    $resource = $test.GetManifestResourceStream('office-setup.json')
    if (!$resource) { throw 'Private installer has no enrollment resource.' }
    $reader = [IO.StreamReader]::new($resource)
    try {$config = $reader.ReadToEnd() | ConvertFrom-Json} finally {$reader.Dispose()}
    $expected = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes([string]$config.setupCode))).ToLowerInvariant()
    if ($hash -cne $expected -or $config.sheetsUrl -cne 'https://script.google.com/macros/s/demo/exec' -or $config.setupCode -cnotmatch '^[a-f0-9]{64}$') {
        throw 'Private office installer enrollment test failed.'
    }
    Write-Output 'Verified the credential-free Office Setup generates a valid private installer and matching enrollment hash.'
} finally {
    $files = @((Join-Path $work 'employee.zip'),(Join-Path $work 'demo-private-installer.exe'))
    foreach ($file in $files) { if (Test-Path -LiteralPath $file -PathType Leaf) { [IO.File]::Delete($file) } }
    if (!(Get-ChildItem -LiteralPath $work -Force | Select-Object -First 1)) { [IO.Directory]::Delete($work) }
}
