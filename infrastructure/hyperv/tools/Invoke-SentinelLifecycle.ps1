#Requires -Version 5.1
# Operate only on manifest-owned VMs from a pinned Hyper-V environment.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$ConfigRepo,
    [Parameter(Mandatory)][ValidatePattern('^[a-fA-F0-9]{40}$')][string]$Revision,
    [ValidateSet('hyperv')][string]$Environment='hyperv',
    [ValidateSet('Status','Start','Stop')][string]$Action='Status',
    [string]$Approval,
    [ValidateRange(30,1800)][int]$TimeoutSeconds=240)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
if ($Action -ne 'Status' -and $Approval -cne ('HYPERV_'+$Action.ToUpperInvariant())) { throw 'BLOCKED: explicit environment-scoped lifecycle approval required' }
if ($Action -eq 'Status' -and $Approval) { throw 'BLOCKED: status does not accept mutation approval' }
Import-Module (Join-Path $PSScriptRoot '..\src\Sentinel.Profile.psm1') -Force
Import-Module (Join-Path $PSScriptRoot '..\src\Sentinel.FreshCluster.psm1') -Force
$profile=Read-SentinelHyperVProfile -ConfigRepo $ConfigRepo -Revision $Revision -Environment $Environment
Set-SentinelHyperVProfile $profile
$vms=@{}
# Validate both VM UUIDs, manifest nonces, disks and NICs BEFORE any power action.
foreach ($role in @('control-plane','worker')) {
    $node=Get-SentinelFreshNode $role
    $found=@(Get-VM -Name $node.Name -ErrorAction Stop)
    if ($found.Count -ne 1) { throw 'BLOCKED: configured VM is absent or ambiguous' }
    Assert-SentinelFreshVM -VM $found[0] -NodeSpec $node
    $vms[$role]=$found[0]
}
if ($Action -eq 'Status') {
    @($vms.Values | Select-Object Name,Id,State,MemoryAssigned,ProcessorCount)
    return
}
$roles=if ($Action -eq 'Start') { @('control-plane','worker') } else { @('worker','control-plane') }
foreach ($role in $roles) {
    $vm=Get-VM -Id $vms[$role].Id -ErrorAction Stop
    Assert-SentinelFreshVM -VM $vm -NodeSpec (Get-SentinelFreshNode $role)
    if ($Action -eq 'Start') {
        if ($vm.State -eq 'Off') { Start-VM -VM $vm -ErrorAction Stop | Out-Null }
        elseif ($vm.State -ne 'Running') { throw 'BLOCKED: VM must be Off or Running' }
    } else {
        if ($vm.State -eq 'Running') { Stop-VM -VM $vm -ErrorAction Stop | Out-Null }
        elseif ($vm.State -ne 'Off') { throw 'BLOCKED: VM must be Off or Running' }
    }
}
if ($Action -eq 'Stop') { Write-Output 'HYPERV_STOP_REQUESTED: graceful guest shutdown requested; no forced power-off'; return }
$kube=Get-SentinelKubernetesVerificationTarget $profile
$expected=@($profile.spec.nodes)
$deadline=[datetime]::UtcNow.AddSeconds($TimeoutSeconds)
do {
    $uid=Invoke-SentinelNativeProbe -FilePath kubectl -Arguments @("--kubeconfig=$($kube.Kubeconfig)", "--context=$($kube.Context)", '--request-timeout=10s', 'get', 'namespace', 'kube-system', '-o', 'jsonpath={.metadata.uid}')
    if ($uid.ExitCode -eq 0) {
        if (($uid.Output -join '').Trim() -cne $profile.spec.terraform.clusterUID) { throw 'BLOCKED: kubeconfig context reaches a different cluster UID' }
        $raw=Invoke-SentinelNativeProbe -FilePath kubectl -Arguments @("--kubeconfig=$($kube.Kubeconfig)", "--context=$($kube.Context)", '--request-timeout=10s', 'get', 'nodes', '-o', 'json')
        if ($raw.ExitCode -eq 0) {
            $nodes=(($raw.Output -join "`n") | ConvertFrom-Json).items
            $ready=@($expected | Where-Object {
                $wanted=$_
                $actual=@($nodes | Where-Object { $_.metadata.name -ceq $wanted.name })
                $actual.Count -eq 1 -and @($actual[0].status.conditions | Where-Object { $_.type -eq 'Ready' -and $_.status -eq 'True' }).Count -eq 1 -and
                    $wanted.ip -in @($actual[0].status.addresses | Where-Object { $_.type -eq 'InternalIP' } | ForEach-Object { $_.address })
            })
            if ($ready.Count -eq $expected.Count -and @($nodes).Count -eq $expected.Count) { Write-Output 'HYPERV_READY: configured cluster UID and nodes verified'; return }
        }
    }
    Start-Sleep -Seconds 5
} while ([datetime]::UtcNow -lt $deadline)
throw 'BLOCKED: VMs started but configured Kubernetes cluster did not become ready before timeout'
