# Private cluster configuration

Start at [`sentinel.py`](../../sentinel.py). It reads one named cluster from one
explicit commit of the private `orzujon/sentinel-environment-config` repository.
It can validate, render inputs, check existing machines, or run a Terraform plan.
It cannot deploy, create VMs, import resources, reset nodes or migrate Terraform state.
Explicit VM provisioning and power commands live in [Hyper-V](../hyperv/README.md)
and read the same pinned private profile.

| Cluster profile in the private repo | Infrastructure |
| --- | --- |
| `environments/hyperv.yaml` | Hyper-V guests; Terraform `windows` root |
| `environments/dell.yaml` | Manually created VMware guests and external GPU worker; Terraform `dell` root |

Each profile holds node addresses, networks, versions, SSH references, kubeconfig
context, existing state path/lineage, cluster identity and non-secret Helm values.
Credentials stay in their existing secret stores. An external GPU node participates
in cluster verification but is excluded from Ansible guest preparation.

The real Hyper-V/Dell profiles are maintained in the private repo and have passed
live cluster and guest checks. Public fixtures are synthetic examples, never live
defaults. Hyper-V's additional `provisioning` section selects the cached image,
SSH key references, DNS, host address and capacity reserves. VM names, addresses,
MACs, sizes and Kubernetes versions come from the same profile's existing fields.
Provisioning retains VM identity checks and refuses occupied target slots.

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
| `readiness` | Check SSH, hostname, exact guest address/interface/prefix and Python from Linux/WSL |
| `verify` | Use the controller's explicit kubeconfig on Windows or Linux to check cluster identity, membership, Ready/version/IP, networks and Dell GPU RuntimeClass; no guest sudo |
| `hyperv-plan` | Inspect named VMs and switches on Windows; presence is not proof of ownership |
| `terraform-plan` | Require matching existing state, live cluster identity and Dell GPU RuntimeClass before planning |

Every action except `validate` requires a new `--output` directory outside this
checkout. Use controller-native paths in the profile; paths are not silently
translated between Windows and WSL.
Terraform uses the default workspace only and rejects ambient variable overrides.
If Terraform's existing service account cannot read cluster-wide identity or node
information, `terraform.verificationContext` selects an existing context for those
read-only checks. Terraform itself still uses `inputs.kube_context`; the runner
does not expand that account's permissions. Both contexts must resolve to the
same unique cluster entry in the same kubeconfig.

SSH defaults to `privateKeyPath` file authentication. For KeePass, set
`ssh.authentication: agent`, `publicKeyPath` and `agentSocket`, without
`privateKeyPath`. The controller checks that the selected public identity is loaded
in the agent. Unlock KeePass and start the existing bridge before guest checks;
private keys are not exported.

Readiness checks passwordless sudo when the profile requires it. Otherwise the
default result reports `sudoVerified: false` and checks SSH/hostname/network/Python
only. Choose `--ask-become-pass` to check sudo interactively, or `--with-credentials`
to use the existing private helper pinned by `ssh.credentialPlaybookPath` and
`credentialPlaybookSHA256`. These options are mutually exclusive and apply only
to readiness. The self-contained helper is hash-checked and run with readiness in
one Ansible invocation so in-memory host credentials survive; it may prompt for
the KeePass database password. The remote `145-profile-verify.yml` remains available
for the older guest-admin route.

Dell profiles must explicitly set `terraform.inputs.enable_advanced_vllm`.
Disabling it is blocked when existing state manages advanced vLLM; retirement is
a separate change. Determine the value from current live resources and state.

Plans are saved privately as `terraform.tfplan`; review them before any separate
apply operation. A plan may propose Helm metadata/value updates even when live
settings match. A live release missing from state must be adopted deliberately,
not recreated.

For an existing Kubernetes service-account login, `kube_token.py` can be installed
as a kubeconfig exec helper to obtain short-lived tokens from an existing issuer
context. It checks cluster identity first and keeps the same service-account
permissions. It is a credential plugin, not a command to run directly in a terminal.

For an offline example: `python infrastructure/config/cluster.py --config-file infrastructure/config/fixtures/dell.example.yaml --environment dell`.
The older lab planner, image-catalog experiment and staged runners are historical
source under `docs/archive/automation`; they are no longer supported entry points.

[Home](../../README.md)
