#Requires -Version 5.1
# Read-only capacity and target-slot plan from an immutable private profile.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$ConfigRepo,
    [Parameter(Mandatory)][ValidatePattern('^[a-fA-F0-9]{40}$')][string]$Revision,
    [ValidateSet('hyperv')][string]$Environment='hyperv')
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
Import-Module (Join-Path $PSScriptRoot '..\src\Sentinel.Profile.psm1') -Force
Import-Module (Join-Path $PSScriptRoot '..\src\Sentinel.FreshCluster.psm1') -Force
Import-Module (Join-Path $PSScriptRoot '..\src\Sentinel.FreshClusterPlan.psm1') -Force
$profile=Read-SentinelHyperVProfile -ConfigRepo $ConfigRepo -Revision $Revision -Environment $Environment
Set-SentinelHyperVProfile $profile
Assert-SentinelFreshPath $profile.spec.host.vmRoot
$occupied=@()
foreach ($node in $profile.spec.nodes) {
    $path=Join-Path $profile.spec.host.vmRoot $node.name
    Assert-SentinelFreshPath $path
    if (Test-Path -LiteralPath $path) { $occupied += $path }
}
$drive=[IO.Path]::GetPathRoot($profile.spec.host.vmRoot).Substring(0,1)
$os=Get-CimInstance Win32_OperatingSystem -ErrorAction Stop
$volume=Get-Volume -DriveLetter $drive -ErrorAction Stop
$plan=Get-SentinelFreshClusterCapacity -Profile $profile -FreeMemoryBytes ([long]$os.FreePhysicalMemory*1KB) -FreeDiskBytes ([long]$volume.SizeRemaining) -VMs @(Get-VM -ErrorAction Stop) -OccupiedPaths $occupied
$plan | ConvertTo-Json -Depth 6
