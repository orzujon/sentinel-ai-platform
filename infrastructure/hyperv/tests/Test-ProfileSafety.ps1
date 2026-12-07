#Requires -Version 5.1
# Synthetic fixtures and module-local mocks only; no host or guest actions.
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
. (Join-Path $PSScriptRoot 'SyntheticProfile.ps1')
function Expect-Blocked([scriptblock]$Action) {
    try { & $Action | Out-Null } catch { if ($_.Exception.Message -notmatch 'BLOCKED') { throw }; return }
    throw 'Expected BLOCKED'
}
Get-ChildItem -LiteralPath $root -Recurse -File | Where-Object { $_.Extension -in @('.ps1','.psm1') } | ForEach-Object {
    $tokens=$null; $errors=$null
    [void][Management.Automation.Language.Parser]::ParseFile($_.FullName,[ref]$tokens,[ref]$errors)
    if ($errors.Count) { throw ($errors | Out-String) }
}
$privateArgs=@{ConfigRepo='C:\MissingPrivateFixture'; Revision=('a'*40)}
$runner=Join-Path $root 'tools\Invoke-SentinelFreshCluster.ps1'
foreach ($stage in @('BOOTSTRAP','BASELINE','REPOSITORY','PACKAGES','INIT','CNI','JOIN','NETWORK-TEST','REBOOT-TEST')) {
    Expect-Blocked { & $runner @privateArgs -Stage $stage }
    Expect-Blocked { & $runner @privateArgs -Stage $stage -Approval WRONG }
}
Expect-Blocked { & $runner @privateArgs -Stage CREATE -Node worker -Approval FRESH_CREATE_CONTROL_PLANE }
Expect-Blocked { & (Join-Path $root 'tools\New-SentinelFreshVM.ps1') @privateArgs -Mode CREATE -Node worker }
Expect-Blocked { & (Join-Path $root 'tools\Invoke-SentinelFreshTrust.ps1') @privateArgs -Mode REGISTER -Node worker }
Expect-Blocked { & (Join-Path $root 'tools\Invoke-SentinelLifecycle.ps1') @privateArgs -Action Start }
Expect-Blocked { & (Join-Path $root 'tools\Invoke-SentinelLifecycle.ps1') @privateArgs -Action Stop -Approval HYPERV_START }
Import-Module (Join-Path $root 'src\Sentinel.Profile.psm1') -Force
$contextProfile=[pscustomobject]@{spec=[pscustomobject]@{terraform=[pscustomobject]@{
    inputs=[pscustomobject]@{kube_context='example-restricted-terraform';kubeconfig_path='C:/Example/kubeconfig'}
    clusterUID='11111111-1111-4111-8111-111111111111'; verificationContext='example-readonly-verifier'
}}}
$selected=Get-SentinelKubernetesVerificationTarget $contextProfile
if ($selected.Context -cne 'example-readonly-verifier') { throw 'Verification incorrectly reused restricted Terraform context' }
$contextProfile.spec.terraform.PSObject.Properties.Remove('verificationContext')
if ((Get-SentinelKubernetesVerificationTarget $contextProfile).Context -cne 'example-restricted-terraform') { throw 'Explicit fallback context lost' }
$module=Import-Module (Join-Path $root 'src\Sentinel.FreshCluster.psm1') -Force -PassThru
Set-SentinelHyperVProfile (New-SyntheticProfile)
$node=Get-SentinelFreshNode control-plane
if ($node.Name -cne 'qa-control' -or $node.IP -cne '192.0.2.70' -or $node.MemoryGB -ne 6 -or $node.VCPUs -ne 3 -or $node.DiskGB -ne 80) { throw 'Configured node values were not preserved' }
& $module {
    $script:MockNode=Get-SentinelFreshNode control-plane
    $script:MockVM=[pscustomobject]@{Name=$script:MockNode.Name;Id='11111111-1111-4111-8111-111111111111';Path=$script:MockNode.Folder}
    $script:MockManifest=[pscustomobject]@{
        schema=3;purpose='sentinel-fresh-cluster-v1';node=$script:MockNode.Name;vmId=[string]$script:MockVM.Id
        privateIP=$script:MockNode.IP;managementMAC=$script:MockNode.ManagementMAC;privateMAC=$script:MockNode.PrivateMAC
        nonce=('d'*64);sourceImageSHA256=('c'*64);kubernetesInstall=$false
    }
    $script:MockDisk=$script:MockNode.Folder+'\os.vhdx'
    function script:Test-Path { [CmdletBinding()]param($LiteralPath) return $false }
    function script:Get-VMHardDiskDrive { [CmdletBinding()]param($VM) [pscustomobject]@{Path=$script:MockDisk} }
    function script:Get-VMNetworkAdapter {
        [CmdletBinding()]param($VM)
        [pscustomobject]@{SwitchName='Example-Management';MacAddress=$script:MockNode.ManagementMAC}
        [pscustomobject]@{SwitchName='Example-Private';MacAddress=$script:MockNode.PrivateMAC}
    }
    function script:Get-Content { [CmdletBinding()]param($LiteralPath,[switch]$Raw) $script:MockManifest | ConvertTo-Json }
    $script:UnsafeACL=$false
    function script:Get-Acl {
        [CmdletBinding()]param($LiteralPath)
        $acl=[pscustomobject]@{AreAccessRulesProtected=$true;Rules=@();OwnerSid=[Security.Principal.WindowsIdentity]::GetCurrent().User}
        if ($script:UnsafeACL) { $acl.Rules=@([pscustomobject]@{AccessControlType=[Security.AccessControl.AccessControlType]::Allow;IdentityReference=[pscustomobject]@{Value='S-1-1-0'};FileSystemRights=[Security.AccessControl.FileSystemRights]::FullControl}) }
        $acl | Add-Member ScriptMethod GetOwner { param($type) $this.OwnerSid }
        $acl | Add-Member ScriptMethod GetAccessRules { param($explicit,$inherited,$type) $this.Rules }
        $acl
    }
    function script:Get-Item { [CmdletBinding()]param($LiteralPath,[switch]$Force) [pscustomobject]@{PSIsContainer=$false;Length=512} }
    function Expect-Blocked([scriptblock]$Action) { try { & $Action } catch { if ($_.Exception.Message -notmatch 'BLOCKED') { throw }; return }; throw 'Expected BLOCKED' }
    Assert-SentinelFreshVM -VM $script:MockVM -NodeSpec $script:MockNode
    $script:UnsafeACL=$true
    Expect-Blocked { Assert-SentinelFreshVM -VM $script:MockVM -NodeSpec $script:MockNode }
    $script:UnsafeACL=$false
    $script:MockManifest.vmId='22222222-2222-4222-8222-222222222222'
    Expect-Blocked { Assert-SentinelFreshVM -VM $script:MockVM -NodeSpec $script:MockNode }
    $script:MockManifest.vmId=[string]$script:MockVM.Id
    $script:MockManifest.nonce='bad'
    Expect-Blocked { Assert-SentinelFreshVM -VM $script:MockVM -NodeSpec $script:MockNode }
    $script:MockManifest.nonce=('d'*64)
    $script:MockManifest.sourceImageSHA256=('f'*64)
    Expect-Blocked { Assert-SentinelFreshVM -VM $script:MockVM -NodeSpec $script:MockNode }
    $script:MockManifest.sourceImageSHA256=('c'*64)
    $script:MockDisk='C:\Example\other.vhdx'
    Expect-Blocked { Assert-SentinelFreshVM -VM $script:MockVM -NodeSpec $script:MockNode }
    $script:MockDisk=$script:MockNode.Folder+'\os.vhdx'
    # Historical creation provenance may differ after unrelated private repo changes.
    $script:MockManifest | Add-Member NoteProperty configRevision ('e'*40)
    $script:MockManifest | Add-Member NoteProperty profileSHA256 ('f'*64)
    Assert-SentinelFreshVM -VM $script:MockVM -NodeSpec $script:MockNode
    $script:MockManifest.profileSHA256='broken'
    Expect-Blocked { Assert-SentinelFreshVM -VM $script:MockVM -NodeSpec $script:MockNode }
    Expect-Blocked { Assert-SentinelFreshPath 'C:\Example\VMs-elsewhere\qa-control' }
}
Remove-Module $module.Name
Import-Module (Join-Path $root 'src\Sentinel.FreshClusterPlan.psm1') -Force
$plan=Get-SentinelFreshClusterCapacity -Profile (New-SyntheticProfile) -FreeMemoryBytes 20GB -FreeDiskBytes 200GB -VMs @() -OccupiedPaths @()
if (-not $plan.CapacityAndNamesPassNow -or $plan.RequiredFreeMemoryGiB -ne 20 -or $plan.RequiredFreeDiskGiB -ne 200 -or $plan.ExecutionAuthorized) { throw 'Configured capacity calculation incorrect' }
$plan=Get-SentinelFreshClusterCapacity -Profile (New-SyntheticProfile) -FreeMemoryBytes 20GB -FreeDiskBytes 200GB -VMs @([pscustomobject]@{Name='QA-WORKER'}) -OccupiedPaths @()
if ($plan.CapacityAndNamesPassNow) { throw 'Occupied configured VM was accepted' }
Write-Host 'PASS: profile parameters, pre-access approval gates, identity/disk/image ownership and provenance'
