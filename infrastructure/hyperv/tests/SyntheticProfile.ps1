function New-SyntheticProfile {
    [pscustomobject]@{
        metadata=[pscustomobject]@{name='hyperv'}
        _resolved=[pscustomobject]@{configRevision=('a'*40);profileSHA256=('b'*64)}
        spec=[pscustomobject]@{
            provider='hyperv'
            nodes=@(
                [pscustomobject]@{name='qa-control';role='control-plane';ip='192.0.2.70';managementMAC='02AABB000010';privateMAC='02AACC000010'},
                [pscustomobject]@{name='qa-worker';role='worker';ip='192.0.2.71';managementMAC='02AABB000011';privateMAC='02AACC000011'})
            host=[pscustomobject]@{vmRoot='C:\Example\VMs';managementSwitch='Example-Management';privateSwitch='Example-Private';memoryGB=6;vcpus=3;diskGB=80}
            network=[pscustomobject]@{nodeCIDR='192.0.2.64/27';podCIDR='10.201.16.0/20';serviceCIDR='10.211.4.0/24'}
            provisioning=[pscustomobject]@{hostAddress='192.0.2.65';hostMemoryReserveGB=8;hostDiskReserveGB=40;image=[pscustomobject]@{sha256=('c'*64)}}
        }
    }
}
