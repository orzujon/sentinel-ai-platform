# Ansible — Ubuntu and Kubernetes

Ansible configures the guest operating system and Kubernetes. Hyper-V manages
the virtual machines; Terraform manages services running in Kubernetes.

| Task | Start here |
| --- | --- |
| Check the existing Hyper-V or Dell guests | [`sentinel.py readiness`](../config/README.md) |
| Verify cluster identity, nodes and networking | [`sentinel.py verify`](../config/README.md) |
| Build a new Hyper-V cluster | [Hyper-V provisioning](../hyperv/README.md) |

The private profile supplies names, addresses, SSH references, networks and
package versions. `fresh_cluster.py` turns the pinned Hyper-V profile into inputs
for `playbooks/`; it verifies the existing VM manifests and SSH trust first.
Dell's external WSL2 GPU worker participates in cluster verification but is
excluded from VM guest preparation.

Run guest checks from Ubuntu/WSL. Credentials remain in the existing SSH agent,
key stores and optional private sudo helper. Use the entry points above instead
of invoking implementation playbooks with incomplete variables.

Older lab runners and incomplete bootstrap experiments are retained only in the
[historical archive](../../docs/archive/automation/README.md).

[Home](../../README.md)
