# Private cluster configuration

Start at [`sentinel.py`](../../sentinel.py). It reads one named cluster from one
explicit commit of the private `orzujon/sentinel-environment-config` repository.
It can validate, render inputs, check existing machines, or run a Terraform plan.
It cannot deploy, create VMs, import resources, reset nodes or migrate Terraform state.

| Cluster profile in the private repo | Infrastructure |
| --- | --- |
| `environments/hyperv.yaml` | Hyper-V guests; Terraform `windows` root |
| `environments/dell.yaml` | Manually created VMware guests and external GPU worker; Terraform `dell` root |

Each profile holds node addresses, networks, versions, SSH references, kubeconfig
context, existing state path/lineage, cluster identity and non-secret Helm values.
Credentials stay in their existing secret stores. An external GPU node participates
in cluster verification but is excluded from Ansible guest preparation.

**Migration status:** these profiles still need to be populated and verified in
the private repo. Its existing `lab.yaml` is the older contract, not an alias for
either new profile. The fixtures here are synthetic examples, never lab defaults.
Existing provisioning routes remain available until the new inputs pass live checks.

Install Python 3.10+ and `pip install -r infrastructure/config/requirements.txt`
in a virtual environment. Then, from the repository root:

```powershell
$revision = '<full reviewed private-config commit SHA>'
python sentinel.py validate --config-repo C:/Private/config --revision $revision --environment dell
python sentinel.py render --config-repo C:/Private/config --revision $revision --environment dell --output C:/Private/new-bundle
```

| Action | Result |
| --- | --- |
| `validate` | Check the selected committed profile without connecting to a cluster |
| `render` | Write inventory, Ansible variables, Terraform inputs and a hash record into a new private directory |
| `readiness` / `verify` | Run read-only guest checks from Linux/WSL with existing trusted SSH keys; verify also checks cluster identity, members and networks |
| `hyperv-plan` | Inspect named VMs and switches on Windows; presence is not proof of ownership |
| `terraform-plan` | Require matching existing state, live cluster identity and Dell GPU RuntimeClass before planning |

Every action except `validate` requires a new `--output` directory outside this
checkout. Use controller-native paths in the profile; paths are not silently
translated between Windows and WSL. Guest checks optionally accept `--ask-become-pass`.
Terraform uses the default workspace only and rejects ambient variable overrides.

For an offline example: `python infrastructure/config/cluster.py --config-file infrastructure/config/fixtures/dell.example.yaml --environment dell`.
The older `plan.py`, image catalog and `lab.example.yaml` support the existing
Hyper-V route; they do not grant deployment approval.

[Home](../../README.md)
