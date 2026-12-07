#Requires -Version 5.1
<# Read-only host inspection. A profile is data, never permission to provision. #>
[CmdletBinding()]
param([Parameter(Mandatory)][string]$ConfigRepo,
    [Parameter(Mandatory)][ValidatePattern('^[a-fA-F0-9]{40}$')][string]$Revision,
    [ValidateSet('hyperv')][string]$Environment='hyperv')
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot '..\src\Sentinel.Profile.psm1') -Force
$profile=Read-SentinelHyperVProfile -ConfigRepo $ConfigRepo -Revision $Revision -Environment $Environment
$existingVMs = @(Get-VM -ErrorAction Stop)
$switches = @(Get-VMSwitch -ErrorAction Stop)
$observations = foreach ($node in $profile.spec.nodes) {
    $matching = @($existingVMs | Where-Object { $_.Name -ceq $node.name })
    [pscustomobject]@{
        Node = $node.name
        Exists = ($matching.Count -eq 1)
        Status = if ($matching.Count -eq 1) { [string]$matching[0].State } else { 'AbsentOrAmbiguous' }
        OwnershipVerified = $false
    }
}
[pscustomobject]@{
    Cluster = 'hyperv'
    Operation = 'READ_ONLY_INSPECTION'
    ManagementSwitchExists = @($switches | Where-Object Name -CEQ $profile.spec.host.managementSwitch).Count -eq 1
    PrivateSwitchExists = @($switches | Where-Object Name -CEQ $profile.spec.host.privateSwitch).Count -eq 1
    Nodes = @($observations)
    CreationAuthorized = $false
    Note = 'Presence is not ownership proof. Existing UUID/manifest/SSH checks remain required for provisioning workflows.'
} | ConvertTo-Json -Depth 5
