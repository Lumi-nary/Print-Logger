#Requires -RunAsAdministrator
[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)][string]$Sender,
    [Parameter(Mandatory)][string]$Recipient
)
$ErrorActionPreference = 'Stop'
$name = 'PrintLoggerInbox'
$folder = Join-Path $env:ProgramData $name
$device = (Get-Content -LiteralPath (Join-Path $env:ProgramData 'Office Print Logger\broker.json') -Raw | ConvertFrom-Json).device
if ($device -cnotmatch '^[A-Z0-9][A-Z0-9-]{0,62}$') { throw 'Enroll this workstation first.' }
if ((Test-Path -LiteralPath $folder) -or (Get-SmbShare -Name $name -ErrorAction SilentlyContinue)) {
    throw "An inbox folder or share already exists. Check $folder before making changes."
}
function Resolve-InboxUser([string]$Account) {
    $sid = [System.Security.Principal.NTAccount]::new($Account).Translate([System.Security.Principal.SecurityIdentifier])
    if (!$sid.IsAccountSid()) { throw 'Choose a specific Windows account or domain group.' }
    return $sid
}
$it = Resolve-InboxUser $Sender
$employee = Resolve-InboxUser $Recipient
if (!$PSCmdlet.ShouldProcess($folder, "Create encrypted SMB inbox for $device with write access for $Sender")) { return }
$acl = [System.Security.AccessControl.DirectorySecurity]::new()
$acl.SetAccessRuleProtection($true,$false)
function Add-InboxPermission($Identity,$Rights) {
    $acl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new(
        $Identity,$Rights,'ContainerInherit, ObjectInherit','None','Allow'))
}
Add-InboxPermission ([System.Security.Principal.SecurityIdentifier]::new('S-1-5-18')) 'FullControl'
Add-InboxPermission ([System.Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')) 'FullControl'
Add-InboxPermission $it 'Modify'
Add-InboxPermission $employee 'ReadAndExecute'
$null = New-Item -Path $folder -ItemType Directory
Set-Acl -LiteralPath $folder -AclObject $acl
Set-Content -LiteralPath (Join-Path $folder 'workstation.txt') -Value $device -Encoding ASCII
New-SmbShare -Name $name -Path $folder -ChangeAccess $Sender -EncryptData $true -CachingMode None
Write-Output "Inbox for $device is ready at $folder"
