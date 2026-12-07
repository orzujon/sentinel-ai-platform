#Requires -Version 5.1
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$script:Profile = $null
function Set-SentinelHyperVProfile {
    param([Parameter(Mandatory)]$Profile)
    if ($Profile.metadata.name -cne 'hyperv' -or $Profile.spec.provider -cne 'hyperv' -or
        $Profile._resolved.configRevision -cnotmatch '^[a-f0-9]{40}$' -or
        $Profile._resolved.profileSHA256 -cnotmatch '^[a-f0-9]{64}$') { throw 'BLOCKED: validated pinned Hyper-V profile required' }
    $script:Profile = $Profile
}
function Get-SentinelFreshNode {
    [CmdletBinding()]
    param([Parameter(Mandatory)][ValidateSet('control-plane','worker')][string]$Node)
    if ($null -eq $script:Profile) { throw 'BLOCKED: private profile has not been loaded' }
    $entry = @($script:Profile.spec.nodes | Where-Object { $_.role -ceq $Node })
    if ($entry.Count -ne 1) { throw 'BLOCKED: expected exactly one node for the role' }
    $s = $script:Profile.spec
    [pscustomobject]@{
        Name=$entry[0].name; Role=$Node; IP=$entry[0].ip
        ManagementMAC=$entry[0].managementMAC; PrivateMAC=$entry[0].privateMAC
        Folder=[IO.Path]::GetFullPath((Join-Path $s.host.vmRoot $entry[0].name))
        PodCIDR=$s.network.podCIDR; ServiceCIDR=$s.network.serviceCIDR
        MemoryGB=$s.host.memoryGB; VCPUs=$s.host.vcpus; DiskGB=$s.host.diskGB
    }
}
function Assert-SentinelFreshPath {
    [CmdletBinding()]
    param([Parameter(Mandatory)][string]$Path)
    if ($null -eq $script:Profile) { throw 'BLOCKED: private profile has not been loaded' }
    $root = [IO.Path]::GetFullPath($script:Profile.spec.host.vmRoot).TrimEnd('\')
    $full = [IO.Path]::GetFullPath($Path)
    if ($full -ine $root -and -not $full.StartsWith($root+'\',[StringComparison]::OrdinalIgnoreCase)) { throw 'BLOCKED: path outside configured VM root' }
    $current = $full
    while ($current) {
        if (Test-Path -LiteralPath $current) {
            $item = Get-Item -LiteralPath $current -Force -ErrorAction Stop
            if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw 'BLOCKED: reparse point in VM path ancestry' }
        }
        $current = Split-Path $current -Parent
    }
}
function Assert-SentinelFreshVM {
    [CmdletBinding()]
    param([Parameter(Mandatory)]$VM, [Parameter(Mandatory)]$NodeSpec)
    $expected = Get-SentinelFreshNode -Node $NodeSpec.Role
    if ($VM.Name -cne $expected.Name -or $NodeSpec.Folder -cne $expected.Folder) { throw 'BLOCKED: VM differs from private profile' }
    Assert-SentinelFreshPath -Path $expected.Folder
    $path = [IO.Path]::GetFullPath([string]$VM.Path).TrimEnd('\')
    if ($path -ine $expected.Folder -and -not $path.StartsWith($expected.Folder+'\',[StringComparison]::OrdinalIgnoreCase)) { throw 'BLOCKED: VM configuration path changed' }
    Assert-SentinelFreshPath -Path $path
    $disks = @(Get-VMHardDiskDrive -VM $VM -ErrorAction Stop)
    if ($disks.Count -ne 1 -or $disks[0].Path -ine ($expected.Folder+'\os.vhdx')) { throw 'BLOCKED: VM disk identity changed' }
    Assert-SentinelFreshPath -Path $disks[0].Path
    $nics = @(Get-VMNetworkAdapter -VM $VM -ErrorAction Stop)
    if ($nics.Count -ne 2 -or
        @($nics | Where-Object { $_.SwitchName -ceq $script:Profile.spec.host.managementSwitch -and $_.MacAddress -ceq $expected.ManagementMAC }).Count -ne 1 -or
        @($nics | Where-Object { $_.SwitchName -ceq $script:Profile.spec.host.privateSwitch -and $_.MacAddress -ceq $expected.PrivateMAC }).Count -ne 1) { throw 'BLOCKED: VM NIC identity changed' }
    $manifestPath = $expected.Folder+'\provisioning.json'
    Assert-SentinelFreshPath -Path $manifestPath
    $directoryAcl = Get-Acl -LiteralPath $expected.Folder -ErrorAction Stop
    if (-not $directoryAcl.AreAccessRulesProtected) { throw 'BLOCKED: provisioning directory ACL is not protected' }
    Assert-SentinelOwnershipACL $directoryAcl
    $manifestFile = Get-Item -LiteralPath $manifestPath -Force -ErrorAction Stop
    if ($manifestFile.PSIsContainer -or $manifestFile.Length -gt 4096) { throw 'BLOCKED: missing or oversized provisioning manifest' }
    Assert-SentinelOwnershipACL (Get-Acl -LiteralPath $manifestPath -ErrorAction Stop)
    $manifest = Get-Content -LiteralPath $manifestPath -Raw -ErrorAction Stop | ConvertFrom-Json
    if ($manifest.schema -ne 3 -or $manifest.purpose -cne 'sentinel-fresh-cluster-v1' -or
        $manifest.node -cne $expected.Name -or $manifest.vmId -ine ([string]$VM.Id) -or
        $manifest.privateIP -cne $expected.IP -or $manifest.managementMAC -cne $expected.ManagementMAC -or
        $manifest.privateMAC -cne $expected.PrivateMAC -or $manifest.nonce -cnotmatch '^[a-f0-9]{64}$' -or
        $manifest.sourceImageSHA256 -cne $script:Profile.spec.provisioning.image.sha256 -or $manifest.kubernetesInstall -ne $false) { throw 'BLOCKED: VM is not independently bound to its provisioning manifest' }
    # Legacy manifests predate config provenance. Present provenance must be complete
    # and well formed; topology/UUID/disk/NIC/image above remain the ownership authority.
    $hasRevision = $null -ne $manifest.PSObject.Properties['configRevision']
    $hasHash = $null -ne $manifest.PSObject.Properties['profileSHA256']
    if ($hasRevision -ne $hasHash -or ($hasRevision -and
        ($manifest.configRevision -cnotmatch '^[a-f0-9]{40}$' -or $manifest.profileSHA256 -cnotmatch '^[a-f0-9]{64}$'))) { throw 'BLOCKED: malformed provisioning provenance' }
}
function Assert-SentinelOwnershipACL {
    param([Parameter(Mandatory)]$ACL)
    $allowed=@([Security.Principal.WindowsIdentity]::GetCurrent().User.Value,'S-1-5-18','S-1-5-32-544')
    if ($ACL.GetOwner([Security.Principal.SecurityIdentifier]).Value -notin $allowed) { throw 'BLOCKED: provisioning evidence has an unexpected owner' }
    # Hyper-V service identities and inherited application capabilities are
    # legitimate on existing VM folders. Reject broadly writable access rather
    # than changing or rejecting those existing service-specific ACL entries.
    $broad=@('S-1-1-0','S-1-5-11','S-1-5-32-545')
    $writeMask=[Security.AccessControl.FileSystemRights]::Write -bor [Security.AccessControl.FileSystemRights]::Delete -bor [Security.AccessControl.FileSystemRights]::ChangePermissions -bor [Security.AccessControl.FileSystemRights]::TakeOwnership
    foreach ($rule in $ACL.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])) {
        if ($rule.AccessControlType -eq [Security.AccessControl.AccessControlType]::Allow -and
            $rule.IdentityReference.Value -in $broad -and ($rule.FileSystemRights -band $writeMask) -ne 0) { throw 'BLOCKED: provisioning evidence grants broad write access' }
    }
}
function Get-SentinelIPv4Range {
    param([Parameter(Mandatory)][string]$CIDR)
    $parts = $CIDR.Split('/')
    $bytes = [Net.IPAddress]::Parse($parts[0]).GetAddressBytes()
    if ($bytes.Length -ne 4 -or $parts.Count -ne 2 -or [int]$parts[1] -notin 0..32) { throw 'BLOCKED: invalid IPv4 range' }
    $number = ([long]$bytes[0]*16777216)+([long]$bytes[1]*65536)+([long]$bytes[2]*256)+$bytes[3]
    $size = [long][math]::Pow(2,32-[int]$parts[1])
    $start = [long]([math]::Floor($number/$size)*$size)
    return @($start,($start+$size-1))
}
function Assert-SentinelFreshHost {
    [CmdletBinding()]
    param([Parameter(Mandatory)][ValidateSet('control-plane','worker')][string]$Node, [switch]$ForCreation)
    $nodeSpec = Get-SentinelFreshNode -Node $Node
    $s = $script:Profile.spec
    Assert-SentinelFreshPath -Path $nodeSpec.Folder
    $vms = @(Get-VM -ErrorAction Stop)
    $switch = @(Get-VMSwitch -Name $s.host.privateSwitch -ErrorAction Stop)
    if ($switch.Count -ne 1 -or $switch[0].SwitchType -ne 'Internal') { throw 'BLOCKED: configured internal switch missing/drifted' }
    $addresses = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop)
    $prefix = [int]$s.network.nodeCIDR.Split('/')[1]
    if (@($addresses | Where-Object { $_.IPAddress -eq $s.provisioning.hostAddress -and $_.PrefixLength -eq $prefix -and $_.InterfaceAlias -eq ('vEthernet ('+$s.host.privateSwitch+')') }).Count -ne 1) { throw 'BLOCKED: host interface differs from configured topology' }
    foreach ($route in @(Get-NetRoute -AddressFamily IPv4 -ErrorAction Stop)) {
        if (([string]$route.DestinationPrefix).EndsWith('/0')) { continue }
        $observed = Get-SentinelIPv4Range $route.DestinationPrefix
        foreach ($cidr in @($s.network.podCIDR,$s.network.serviceCIDR)) {
            $desired = Get-SentinelIPv4Range $cidr
            if ($observed[0] -le $desired[1] -and $desired[0] -le $observed[1]) { throw 'BLOCKED: host route overlaps configured Kubernetes networks' }
        }
    }
    if ($ForCreation) {
        if (@($addresses | Where-Object { $_.IPAddress -eq $nodeSpec.IP }).Count -gt 0) { throw 'BLOCKED: node IP is assigned to the host' }
        if (@($vms | Where-Object { $_.Name -ieq $nodeSpec.Name }).Count -gt 0 -or (Test-Path -LiteralPath $nodeSpec.Folder)) { throw 'BLOCKED: target exists; creation never adopts or overwrites partial state' }
        $peerRole = if ($Node -eq 'control-plane') { 'worker' } else { 'control-plane' }
        $peer = Get-SentinelFreshNode -Node $peerRole
        $peers = @($vms | Where-Object { $_.Name -ieq $peer.Name })
        if ($peers.Count -gt 1) { throw 'BLOCKED: ambiguous peer VM' }
        if ($peers.Count -eq 1) { Assert-SentinelFreshVM -VM $peers[0] -NodeSpec $peer }
        elseif (Test-Path -LiteralPath $peer.Folder) { throw 'BLOCKED: partial peer storage requires inspection' }
        $remaining = if ($peers.Count -eq 1) { 1 } else { 2 }
        $free = [long](Get-CimInstance Win32_OperatingSystem -ErrorAction Stop).FreePhysicalMemory*1KB
        if ($free -lt (($remaining*$s.host.memoryGB+$s.provisioning.hostMemoryReserveGB)*1GB)) { throw 'BLOCKED: insufficient current RAM for guests and configured host reserve' }
        $drive = [IO.Path]::GetPathRoot($s.host.vmRoot).Substring(0,1)
        if ([long](Get-Volume -DriveLetter $drive -ErrorAction Stop).SizeRemaining -lt (($remaining*$s.host.diskGB+$s.provisioning.hostDiskReserveGB)*1GB)) { throw 'BLOCKED: insufficient disk for guests and configured reserve' }
        foreach ($nic in @(Get-VMNetworkAdapter -All -ErrorAction Stop)) {
            $observedIPs = @()
            if ($null -ne $nic.PSObject.Properties['IPAddresses']) { $observedIPs = @($nic.IPAddresses) }
            if ($nic.MacAddress -in @($nodeSpec.ManagementMAC,$nodeSpec.PrivateMAC) -or $nodeSpec.IP -in $observedIPs) { throw 'BLOCKED: node IP or MAC belongs to another adapter' }
        }
    }
}
Export-ModuleMember -Function Set-SentinelHyperVProfile, Get-SentinelFreshNode, Assert-SentinelFreshPath, Assert-SentinelFreshVM, Assert-SentinelFreshHost
