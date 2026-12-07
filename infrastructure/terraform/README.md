# Terraform — cluster services

| Environment | What it manages |
| --- | --- |
| [windows](environments/windows) | Datadog |
| [dell](environments/dell) | Datadog, NVIDIA device plugin, vLLM, Holmes and RBAC |

Shared Datadog code: `modules/datadog-agent/`. The vLLM chart lives in the Dell
root. All `.tf` files in an environment load together.

## Check the code

From the repository root, with Terraform 1.5–1.x installed:

```powershell
$root = 'infrastructure/terraform/environments/dell' # or windows
terraform fmt -check -recursive infrastructure/terraform
terraform "-chdir=$root" init -backend=false -input=false -lockfile=readonly
terraform "-chdir=$root" validate
```

## Plan against your existing cluster

Once the private cluster profiles have been populated and verified, use
[`sentinel.py terraform-plan`](../config/README.md). It checks the existing state
lineage, live cluster identity and Dell RuntimeClass before planning; no apply or
state migration is exposed. The separate roots continue to use separate state.

Until that cutover, the existing manual route remains:

Use that environment's **existing** private inputs and state. The local workspace
`START-HERE.md` lists their machine paths. Do not create a replacement empty state.

```powershell
$state = 'C:/path/to/existing/dell/terraform.tfstate'
$inputs = 'C:/path/to/private/dell.tfvars'
if (-not (Test-Path $state -PathType Leaf)) { throw 'Existing state required' }
if (-not (Test-Path $inputs -PathType Leaf)) { throw 'Existing inputs required' }
terraform "-chdir=$root" init -input=false -lockfile=readonly "-backend-config=path=$state"
if ($LASTEXITCODE -ne 0) { throw 'Initialization failed' }
terraform "-chdir=$root" plan "-var-file=$inputs"
```

Review the plan before applying. Advanced vLLM is defined but was absent from
inspected state, so a Dell plan may propose creating it. State and resource
addresses are unchanged by this source cleanup.

Dell's GPU node, RuntimeClass and model-cache path now come from variables shared
by NVIDIA and vLLM. Compatibility defaults preserve existing manual tfvars; new
profiles must set them explicitly. Helm may still report a values update, so
equivalent placement does not guarantee an empty plan.

Datadog needs an existing API-key Secret. Dell needs the GPU driver/runtime and
[NVIDIA RuntimeClass](prerequisites/nvidia-runtimeclass.yaml). This is existing-lab
configuration, not a validated empty-cluster installer. Keep tfvars, kubeconfigs,
state and credentials out of Git.
The RuntimeClass manifest is an existing-lab example; its external owner must keep
the name and scheduling compatible with the private profile. It is not auto-applied.

[Import and prerequisite details](../../docs/archive/infrastructure/terraform/README.md) · [Home](../../README.md)
