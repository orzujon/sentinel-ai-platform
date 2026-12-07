#Requires -Version 5.1
<#
.SYNOPSIS
Explicit operator-run steps for the separate fresh Kubernetes cluster.
.DESCRIPTION
No automatic shutdown, deletion, reset or replay. PLAN observes host only.
CREATE and TRUST require a Node. Subsequent stages require both KVP-pinned
identities, then reuse the existing Ansible playbooks through a scoped runner.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$ConfigRepo,
    [Parameter(Mandatory)][ValidatePattern('^[a-fA-F0-9]{40}$')][string]$Revision,
    [ValidateSet('hyperv')][string]$Environment = 'hyperv',
    [ValidateSet('PLAN','BOOTSTRAP','CREATE','TRUST','READINESS','BASELINE','REPOSITORY','PACKAGES','INIT','CNI','JOIN','VERIFY','NETWORK-TEST','REBOOT-TEST')]
    [string]$Stage = 'PLAN',
    [ValidateSet('control-plane','worker')][string]$Node,
    [string]$Approval
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
# Check approval and arguments BEFORE any access to Hyper-V or WSL.
$Stage = $Stage.ToUpperInvariant()
$readOnly = @('PLAN','READINESS','VERIFY')
$expectedApproval = 'FRESH_'+$Stage.Replace('-','_')
if ($Stage -in @('CREATE','TRUST')) {
    if (-not $Node) { throw 'BLOCKED: exact new Node role required' }
    $expectedApproval += '_'+$Node.ToUpperInvariant().Replace('-','_')
} elseif ($Node) { throw 'BLOCKED: Node is only valid for CREATE or TRUST' }
if ($Stage -notin $readOnly -and $Approval -cne $expectedApproval) {
    throw "BLOCKED: this stage requires -Approval $expectedApproval"
}
if ($Stage -in $readOnly -and $Approval) { throw 'BLOCKED: read-only stage accepts no approval' }
Import-Module (Join-Path $PSScriptRoot '..\src\Sentinel.FreshCluster.psm1') -Force
Import-Module (Join-Path $PSScriptRoot '..\src\Sentinel.Profile.psm1') -Force
$profile = Read-SentinelHyperVProfile -ConfigRepo $ConfigRepo -Revision $Revision -Environment $Environment
Set-SentinelHyperVProfile -Profile $profile
$Distribution = $profile.spec.host.wslDistribution
$WSLPrivateKey = $profile.spec.ssh.privateKeyPath
$profileArgs = @{ConfigRepo=$ConfigRepo; Revision=$Revision; Environment=$Environment}
Import-Module (Join-Path $PSScriptRoot '..\src\Sentinel.WslPaths.psm1') -Force
if ($Stage -eq 'PLAN') {
    & (Join-Path $PSScriptRoot 'Get-SentinelFreshClusterPlan.ps1') @profileArgs
    if (@(Get-VM -ErrorAction Stop | Where-Object { $_.Name -in @($profile.spec.nodes.name) }).Count -ne 0) {
        throw 'BLOCKED: clean Hyper-V acceptance requires unoccupied configured VM names'
    }
    Assert-SentinelFreshHost -Node control-plane -ForCreation
    Assert-SentinelFreshHost -Node worker -ForCreation
    Write-Host 'FRESH_HOST_PLAN_PASS: current capacity and observed host topology pass; image/controller/guest gates remain.'
    return
}
function Assert-FreshController {
    if ($WSLPrivateKey -cnotmatch '^/[A-Za-z0-9_./-]+$') {
        throw 'BLOCKED: unsupported existing WSL key path'
    }
    $public = (Get-Content -LiteralPath $profile.spec.provisioning.windowsPublicKeyPath -Raw -ErrorAction Stop).Trim() -split '\s+'
    $derived = @(& wsl.exe -d $Distribution --exec timeout 8s ssh-keygen -y -f $WSLPrivateKey)
    if ($LASTEXITCODE -ne 0 -or $derived.Count -ne 1) { throw 'BLOCKED: cannot derive WSL public login key' }
    $parts = $derived[0].Trim() -split '\s+'
    if ($public.Count -lt 2 -or $parts.Count -lt 2 -or $public[0] -cne 'ssh-ed25519' -or
        $public[0] -cne $parts[0] -or $public[1] -cne $parts[1]) {
        throw 'BLOCKED: WSL login key does not match the public key seeded by Windows'
    }
    & wsl.exe -d $Distribution --exec ansible-playbook --version | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'BLOCKED: WSL Ansible unavailable' }
}
Assert-FreshController
if ($Stage -eq 'BOOTSTRAP') {
    # A clean acceptance run must start without registered Hyper-V guests.
    if (@(Get-VM -ErrorAction Stop | Where-Object { $_.Name -in @($profile.spec.nodes.name) }).Count -ne 0) {
        throw 'BLOCKED: clean BOOTSTRAP requires unoccupied configured VM names'
    }
    $repoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\..'))
    $platformRevision = @(& git -C $repoRoot rev-parse HEAD)
    if ($LASTEXITCODE -ne 0 -or $platformRevision.Count -ne 1 -or $platformRevision[0] -cnotmatch '^[0-9a-f]{40}$') {
        throw 'BLOCKED: clean BOOTSTRAP requires a resolvable Git commit'
    }
    $changes = @(& git -C $repoRoot status --porcelain)
    if ($LASTEXITCODE -ne 0 -or $changes.Count -gt 0) {
        throw 'BLOCKED: clean BOOTSTRAP requires a clean Git working tree'
    }
    Write-Host ("FRESH_BOOTSTRAP_REVISION_PIN: git={0} environment=hyperv" -f $platformRevision[0])
    # Both target plans must pass before creating either VM. This is a clean
    # build only; a later invocation refuses occupied names rather than replaying.
    $creator = Join-Path $PSScriptRoot 'New-SentinelFreshVM.ps1'
    foreach ($role in @('control-plane','worker')) {
        & $creator -Mode PLAN -Node $role @profileArgs
    }
    $self = $PSCommandPath
    foreach ($role in @('control-plane','worker')) {
        $roleToken = $role.ToUpperInvariant().Replace('-','_')
        & $self -Stage CREATE -Node $role @profileArgs -Approval ('FRESH_CREATE_'+$roleToken)
        $ready = $false
        $waitClock = [Diagnostics.Stopwatch]::StartNew()
        $lastWaitReason = ''
        for ($attempt=0; $attempt -lt 120; $attempt++) {
            try {
                & (Join-Path $PSScriptRoot 'Invoke-SentinelFreshTrust.ps1') -Mode VERIFY -Node $role @profileArgs
                $ready = $true
                break
            } catch {
                # Show the actual host verification failure, not a misleading
                # guest-progress claim. Do not dump guest payloads or credentials.
                $reason = ($_.Exception.Message -replace '[\r\n\x00-\x1f]+',' ').Trim()
                if ($reason.Length -gt 500) { $reason = $reason.Substring(0,500)+'...' }
                if ($reason -cne $lastWaitReason -or $attempt % 6 -eq 0) {
                    Write-Host ("FRESH_KVP_WAIT: node={0}; elapsed={1}s; attempt={2}/120; reason={3}" -f
                        $role,[int]$waitClock.Elapsed.TotalSeconds,($attempt+1),$reason)
                }
                $lastWaitReason = $reason
                Start-Sleep -Seconds 5
            }
        }
        $waitClock.Stop()
        if (-not $ready) { throw "BLOCKED: KVP not verified for $role. Last check: $lastWaitReason. Preserve partial build and inspect console; do not rerun BOOTSTRAP." }
        & $self -Stage TRUST -Node $role @profileArgs -Approval ('FRESH_TRUST_'+$roleToken)
    }
    foreach ($next in @('READINESS','BASELINE','REPOSITORY','PACKAGES','INIT','CNI','JOIN','VERIFY','NETWORK-TEST')) {
        $argsForStage = @{Stage=$next; ConfigRepo=$ConfigRepo; Revision=$Revision; Environment=$Environment}
        if ($next -notin $readOnly) { $argsForStage.Approval = 'FRESH_'+$next.Replace('-','_') }
        & $self @argsForStage
    }
    Write-Host ("FRESH_BOOTSTRAP_E2E_PASS: configured Hyper-V pair Git={0}; KVP, pinned SSH, packages, Kubernetes and active network checks passed" -f $platformRevision[0])
    return
}
if ($Stage -eq 'CREATE') {
    & (Join-Path $PSScriptRoot 'New-SentinelFreshVM.ps1') -Mode CREATE -Node $Node `
        @profileArgs -Approval CREATE_SENTINEL_FRESH_CLUSTER_NODE
    return
}
$trust = Join-Path $PSScriptRoot 'Invoke-SentinelFreshTrust.ps1'
if ($Stage -eq 'TRUST') {
    & $trust -Mode VERIFY -Node $Node @profileArgs
    & $trust -Mode REGISTER -Node $Node @profileArgs -Approval REGISTER_KVP_VERIFIED_SENTINEL_FRESH_HOST_KEY
    & $trust -Mode ACCEPT -Node $Node @profileArgs
    & $trust -Mode ANSIBLE -Node $Node @profileArgs
    return
}
# Re-read KVP and NIC/UUID/disk bindings for BOTH nodes before any guest stage.
$identities = @()
foreach ($role in @('control-plane','worker')) {
    $identities += & $trust -Mode EVIDENCE -Node $role @profileArgs
}
if ($identities.Count -ne 2 -or $identities[0].vmId -eq $identities[1].vmId -or
    $identities[0].fingerprint -ceq $identities[1].fingerprint) {
    throw 'BLOCKED: two independent guest identities required'
}
if ($Stage -eq 'REBOOT-TEST') {
    # Verify Kubernetes is healthy before the disruptive test.
    & $PSCommandPath -Stage VERIFY @profileArgs
}
$runner = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\ansible\fresh_cluster.py'))
$arguments = @('-d',$Distribution,'--exec','python3', (ConvertTo-SentinelWslMountPath $runner),
    '--stage',$Stage.ToLowerInvariant(),'--config-repo',(ConvertTo-SentinelWslMountPath $ConfigRepo),
    '--revision',$Revision,'--environment',$Environment)
if ($Stage -notin $readOnly) { $arguments += @('--approval',$Approval) }
& wsl.exe @arguments
if ($LASTEXITCODE -ne 0) { throw "BLOCKED: fresh stage $Stage failed; no automatic retry, rollback or deletion" }
if ($Stage -eq 'REBOOT-TEST') {
    & $PSCommandPath -Stage VERIFY @profileArgs
    & $PSCommandPath -Stage NETWORK-TEST @profileArgs -Approval FRESH_NETWORK_TEST
    Write-Host 'FRESH_REBOOT_PERSISTENCE_PASS: configured Hyper-V pair rebooted sequentially; Kubernetes, DNS/CNI and live cross-node/service tests passed.'
}
