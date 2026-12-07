#Requires -Version 5.1
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
function Read-SentinelHyperVProfile {
    [CmdletBinding()]
    param([Parameter(Mandatory)][string]$ConfigRepo,
        [Parameter(Mandatory)][ValidatePattern('^[a-fA-F0-9]{40}$')][string]$Revision,
        [ValidateSet('hyperv')][string]$Environment = 'hyperv')
    $loader = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\config\cluster.py'))
    $raw = @(& python $loader --config-repo $ConfigRepo --revision $Revision --environment $Environment --emit-profile --require-provisioning)
    if ($LASTEXITCODE -ne 0) { throw 'BLOCKED: pinned private Hyper-V profile could not be validated' }
    try { $profile = ($raw -join "`n") | ConvertFrom-Json -ErrorAction Stop }
    catch { throw 'BLOCKED: private profile loader did not return JSON' }
    if ($profile.metadata.name -cne $Environment -or $profile.spec.provider -cne 'hyperv' -or
        $profile._resolved.configRevision -cne $Revision.ToLowerInvariant() -or
        $profile._resolved.profileSHA256 -cnotmatch '^[a-f0-9]{64}$') { throw 'BLOCKED: resolved profile differs from requested revision' }
    return $profile
}
function Get-SentinelKubernetesVerificationTarget {
    param([Parameter(Mandatory)]$Profile)
    $tf = $Profile.spec.terraform
    $context = $tf.inputs.kube_context
    if ($null -ne $tf.PSObject.Properties['verificationContext']) { $context = $tf.verificationContext }
    if ([string]::IsNullOrWhiteSpace($context)) { throw 'BLOCKED: explicit verification context required' }
    [pscustomobject]@{ Kubeconfig=$tf.inputs.kubeconfig_path; Context=$context; ClusterUID=$tf.clusterUID }
}
Export-ModuleMember -Function Read-SentinelHyperVProfile, Get-SentinelKubernetesVerificationTarget
