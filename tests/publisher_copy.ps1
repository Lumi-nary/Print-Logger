param([string]$Publisher = "$PSScriptRoot\..\dist\PrintLogger-Update-Publisher-v1.2.8.exe")
$ErrorActionPreference = 'Stop'
$type = [Reflection.Assembly]::LoadFile((Resolve-Path -LiteralPath $Publisher).Path).GetType('Publisher')
$copy = $type.GetMethod('CopyVerified',[Reflection.BindingFlags]'NonPublic, Static')
$inbox = $type.GetMethod('Inbox',[Reflection.BindingFlags]'NonPublic, Static')
if ($inbox.Invoke($null,@('PC-A')) -ne '\\PC-A\PrintLoggerInbox') { throw 'Wrong inbox path.' }
$root = Join-Path (Join-Path $PSScriptRoot "..\build") ([guid]::NewGuid().ToString('N'))
$folder = Join-Path $root 'inbox'
$null = New-Item -ItemType Directory -Path $folder
$source = Join-Path $root 'test.txt'
$target = Join-Path $folder 'test.txt'
$marker = Join-Path $folder 'workstation.txt'
Set-Content -LiteralPath $source -Value 'Office guide'
Set-Content -LiteralPath $marker -Value 'PC-A'
$hash = (Get-FileHash -LiteralPath $source).Hash.ToLowerInvariant()
function Assert-CopyRejected($device,$digest,$message) {
    try { $copy.Invoke($null,[string[]]@($source,$folder,$device,$digest)) }
    catch { if ($_.Exception.GetBaseException().Message -like $message) { return }; throw }
    throw "Unexpected copy success for $device"
}
Assert-CopyRejected 'PC-B' $hash '*does not match*'
Assert-CopyRejected 'PC-A' ('0'*64) '*verification failed*'
if ((Get-ChildItem -LiteralPath $folder | Measure-Object).Count -ne 1) { throw 'Bad transfer left a file.' }
$copy.Invoke($null,[string[]]@($source,$folder,'PC-A',$hash))
Assert-CopyRejected 'PC-A' $hash '*already exists*'
if ((Get-FileHash -LiteralPath $target).Hash -ne $hash) { throw 'Wrong bytes.' }
Write-Output 'Verified direct copy, workstation mismatch, digest failure, cleanup and overwrite protection.'
