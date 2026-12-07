# Ansible — Ubuntu and Kubernetes

Run from an Ubuntu/WSL controller with private inventory and trusted SSH keys.

| Task | Entry point |
| --- | --- |
| Existing-cluster readiness and verification | [sentinel.py](../config/README.md) — private profiles |
| Existing lab readiness and staged setup | [Invoke-SentinelReadiness.ps1](Invoke-SentinelReadiness.ps1) |
| Fresh Hyper-V cluster | [PowerShell orchestrator](../level1/tools/Invoke-SentinelFreshCluster.ps1) |
| Flannel and worker reconciliation | [reconcile.py](reconcile.py) |
| Earlier Dell fresh-build candidate | [bootstrap-dell-candidate.yml](bootstrap-dell-candidate.yml) — not the current three-node operations route |

For current clusters, follow the [private-profile commands](../config/README.md).
The older isolated-lab route remains available from PowerShell:

```powershell
.\infrastructure\ansible\Invoke-SentinelReadiness.ps1 -ConfigRepo 'C:\path\to\private-config'
```

Default mode checks readiness. Configuration modes require their existing approval
gates. The Dell candidate modifies guests and embeds apply flags; it has passed
syntax checks, not live acceptance. `bootstrap-dell.yml` is an older partial route.

`playbooks/` contains the implementation steps; `tests/` contains offline checks.
Do not mix the Dell, existing-lab and fresh-cluster inventories.
The new profiles distinguish managed VM guests from external cluster members:
Dell's WSL2 GPU worker is verified as a member, but never sent the VM baseline.
Pod/service networks are Ansible variables; the fresh runner no longer rewrites
playbook source text. Legacy defaults preserve the current setup during migration.

[Detailed reference](../../docs/archive/infrastructure/ansible/README.md) · [Home](../../README.md)
