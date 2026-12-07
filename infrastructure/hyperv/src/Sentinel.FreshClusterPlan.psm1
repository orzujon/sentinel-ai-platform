#Requires -Version 5.1
Set-StrictMode -Version Latest
function Get-SentinelFreshClusterCapacity {
    [CmdletBinding()]
    param([Parameter(Mandatory)]$Profile,
        [Parameter(Mandatory)][long]$FreeMemoryBytes,
        [Parameter(Mandatory)][long]$FreeDiskBytes,
        [Parameter(Mandatory)][AllowEmptyCollection()][object[]]$VMs,
        [Parameter(Mandatory)][AllowEmptyCollection()][string[]]$OccupiedPaths)
    $s = $Profile.spec
    $names = @($s.nodes.name)
    $blockers = @()
    foreach ($name in $names) {
        if (@($VMs | Where-Object { $_.Name -ieq $name }).Count) { $blockers += "Configured VM name is occupied: $name" }
    }
    if ($OccupiedPaths.Count) { $blockers += 'Configured VM folders are occupied; no adoption or overwrite' }
    $memoryGB = ($names.Count * $s.host.memoryGB) + $s.provisioning.hostMemoryReserveGB
    $diskGB = ($names.Count * $s.host.diskGB) + $s.provisioning.hostDiskReserveGB
    if ($FreeMemoryBytes -lt ($memoryGB*1GB)) { $blockers += 'Insufficient free memory for nodes plus configured reserve' }
    if ($FreeDiskBytes -lt ($diskGB*1GB)) { $blockers += 'Insufficient free disk for nodes plus configured reserve' }
    [pscustomobject]@{
        Result='PLAN_ONLY'; ConfigRevision=$Profile._resolved.configRevision
        ProfileSHA256=$Profile._resolved.profileSHA256; ExecutionAuthorized=$false
        ProposedVMNames=$names; ProposedStorageRoot=$s.host.vmRoot
        ProtectedVMNames=@($VMs | Where-Object { $_.Name -notin $names } | ForEach-Object { $_.Name })
        RequiredFreeMemoryGiB=$memoryGB; RequiredFreeDiskGiB=$diskGB
        CapacityAndNamesPassNow=($blockers.Count -eq 0); Blockers=@($blockers)
    }
}
Export-ModuleMember -Function Get-SentinelFreshClusterCapacity
