# Terraform: cluster services

[Project home](../../../../README.md) · [Ansible bootstrap](../../../../infrastructure/ansible/README.md)

Terraform manages services on existing Kubernetes clusters. It does not create
VMs or install Kubernetes. Run from Windows PowerShell with Terraform 1.5–1.x
and network access to the selected cluster; the inspected toolchain is 1.13.5.

## Choose the environment

| Root | Resources | Local state observed during consolidation |
| --- | --- | --- |
| [Windows](../../../../infrastructure/terraform/environments/windows) | Datadog | Datadog address present |
| [Dell](../../../../infrastructure/terraform/environments/dell) | Datadog, NVIDIA device plugin, vLLM, Holmes and reader RBAC | All listed base services present; advanced vLLM absent |

State membership is not a live health check. `vllm-advanced.tf` defines an
additional release, so an ordinary Dell plan can propose creating it.

```text
environments/windows/    main.tf + variables.tf + versions.tf + example inputs
environments/dell/       same root structure, plus nvidia.tf / vllm*.tf / holmes.tf
  charts/sentinel-vllm/  local chart shared by both vLLM releases
modules/datadog-agent/   shared Datadog Helm release
prerequisites/          NVIDIA RuntimeClass manifest (not Terraform-managed)
```

Each environment is one Terraform root: Terraform loads all its `.tf` files
together. Filenames divide responsibilities; they are not execution stages.

## Validate source without a cluster

Run from the repository root:

```powershell
terraform fmt -check -recursive infrastructure/terraform
terraform -chdir=infrastructure/terraform/environments/windows init -backend=false -input=false -lockfile=readonly
terraform -chdir=infrastructure/terraform/environments/windows validate
terraform -chdir=infrastructure/terraform/environments/dell init -backend=false -input=false -lockfile=readonly
terraform -chdir=infrastructure/terraform/environments/dell validate
```

Initialization downloads the pinned providers. This does not import resources,
read live cluster state or apply changes. Provider lock files are versioned.

## Use an existing environment

1. Select exactly one root and its existing private inputs and state file.
   Keep the state at its current location when moving the source checkout.
2. Supply a private `.tfvars` file with `kubeconfig_path`, `kube_context`,
   Datadog release/namespace/version and complete non-secret `datadog_values`.
   Use the root's `terraform.tfvars.example` only as a template. Copy the actual
   existing values for an established environment; placeholders are not a migration.
3. Initialize with the **existing absolute state filename**, then inspect a plan:

```powershell
$environment = 'dell' # or windows
$root = "infrastructure/terraform/environments/$environment"
$state = 'C:/path/to/existing/state/dell/terraform.tfstate'
$inputs = 'C:/path/to/private/dell.tfvars'
if (-not (Test-Path -LiteralPath $state -PathType Leaf)) { throw 'Existing state file required' }
if (-not (Test-Path -LiteralPath $inputs -PathType Leaf)) { throw 'Existing inputs required' }
terraform "-chdir=$root" init -input=false -lockfile=readonly "-backend-config=path=$state"
if ($LASTEXITCODE -ne 0) { throw 'Terraform initialization failed' }
terraform "-chdir=$root" plan "-var-file=$inputs"
```

Use matching Windows paths when selecting Windows. Never run two checkouts
against the same local state concurrently. Review every creation, update and
deletion before applying; a source cleanup is not deployment approval.

## State and import

Both roots use a local backend with the path supplied at initialization. State
and inputs stay private; `.terraform/`, `.tfvars` and plans are ignored.
The actual machine paths are in the local workspace's `START-HERE.md`, outside
this public repository.

The Datadog address remains `module.datadog_agent.helm_release.this` in each
state. All Dell resource labels are retained. No state move or resource rename
is needed just because the checkout path changes.

For a genuinely new state that must adopt an existing Datadog release, inspect
the live release, reproduce all its intended values, and import its exact ID:

```powershell
terraform "-chdir=$root" import "-var-file=$inputs" module.datadog_agent.helm_release.this '<namespace>/<release-name>'
```

Do not import an address already in state. Do not initialize an empty state for
an existing environment simply because its state file cannot be found.

## Prerequisites and boundaries

- Datadog requires the namespace and an existing Secret with key `api-key`.
  Set `datadog.apiKeyExistingSecret`; never pass the API key into Terraform.
- Dell requires the GPU node, NVIDIA driver/container runtime and the
  [NVIDIA RuntimeClass](../../../../infrastructure/terraform/prerequisites/nvidia-runtimeclass.yaml). That manifest
  was recovered from the adjacent local Terraform folder; it is not applied by
  these roots. GPU node names and scheduling are lab-specific.
- The base vLLM release creates `sentinel-ai`. Holmes and advanced vLLM use that
  existing namespace. This code preserves the established lab configuration;
  it is not yet a validated empty-cluster installer.
- Both Dell providers now read the same explicit kubeconfig/context inputs.
  The inspected existing Dell inputs matched the old hardcoded Kubernetes
  target; check your own inputs before planning.
- The vLLM chart uses host networking and a host model-cache directory. Holmes
  is configured with read-oriented Kubernetes toolsets. Review access and lab
  boundaries before exposing either service.
- `nvidia.tf` contains the active device-plugin values. The adjacent
  `nvidia-device-plugin-values.yaml` is a retained reference and is not loaded
  by the Terraform resource.

The [repository status](../../docs/repository-status.md) records what was
recovered and what has not been validated live.
