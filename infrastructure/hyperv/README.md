# Hyper-V cluster

Windows host provisioning and lifecycle for the private `hyperv` profile.
Node addresses, VM names, switches, paths, resources, DNS, image pins and SSH
identity references come from the private configuration repository at a full commit.

```powershell
$config = 'C:/path/to/private-config'
$revision = git -C $config rev-parse HEAD
.\infrastructure\hyperv\tools\Get-SentinelProfilePlan.ps1 -ConfigRepo $config -Revision $revision
```

| Task | Entry point |
| --- | --- |
| Inspect configured host targets | `Get-SentinelProfilePlan.ps1` |
| Check capacity and empty target slots | `Get-SentinelFreshClusterPlan.ps1` |
| Create and bootstrap a new pair, or verify an existing pair | `Invoke-SentinelFreshCluster.ps1` |
| Create one approved node | `New-SentinelFreshVM.ps1` |
| Verify/register VM-bound SSH trust | `Invoke-SentinelFreshTrust.ps1` |
| Inspect, start or gracefully stop owned VMs | `Invoke-SentinelLifecycle.ps1` |

All tools require `-ConfigRepo` and `-Revision`; the environment is `hyperv`.
Creation, trust registration, guest configuration and power changes require their
explicit approval token. PLAN never authorizes creation. Existing target names,
folders or changed VM UUID/disk/NIC/nonce bindings block creation or adoption.
Lifecycle mutations require `HYPERV_START` or `HYPERV_STOP`. Start verifies the
explicit kubeconfig context, cluster UID, node identities and readiness.

The profile's `provisioning` section references an existing verified image/cache,
Windows and WSL SSH identities and existing switches; these tools do not create
credentials or download an image. Keep runtime VM folders and manifests in place.
Existing schema-3 manifests remain usable only when their independent VM identity,
network and source-image evidence match. Newly created manifests also record the
configuration revision and profile hash for audit.

`src/` contains implementation; `tests/` contains offline mocked checks. Guest
configuration is delegated to `../ansible/fresh_cluster.py` using the same revision.
