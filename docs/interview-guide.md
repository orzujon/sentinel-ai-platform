# Sentinel in five minutes

[Project home](../README.md)

“Sentinel is my platform engineering lab: Windows/Hyper-V provisioning,
Ansible-managed Kubernetes, and Terraform-managed monitoring and GPU services.”

| Explain | Show |
| --- | --- |
| One private profile per cluster; verified inputs for daily operations | [Configuration entry point](../infrastructure/config/README.md) |
| Provision Ubuntu guests and configure Kubernetes | [Hyper-V](../infrastructure/hyperv/README.md) · [Ansible](../infrastructure/ansible/README.md) |
| Separate Windows/Dell environments and private state | [Terraform](../infrastructure/terraform/README.md) |
| Run models on the GPU | [NVIDIA plugin](../infrastructure/terraform/environments/dell/nvidia.tf) · [vLLM](../infrastructure/terraform/environments/dell/vllm.tf) |
| Configure incident investigation | [Holmes deployment and RBAC](../infrastructure/terraform/environments/dell/holmes.tf) · [Model and tool settings](../infrastructure/terraform/environments/dell/holmes-values.yaml) |
| Show dated bootstrap evidence | [Acceptance record](archive/infrastructure/level1/CLEAN-BOOTSTRAP-ACCEPTANCE.md) |

PowerShell owns host provisioning; Ansible owns guest configuration and cluster
bootstrap; Terraform owns cluster services. State and credentials stay private.
Dell's VMware VMs are currently created manually. Its WSL2 GPU worker belongs to
the Dell cluster but is excluded from VM guest preparation. Private profiles drive
readiness, verification and Terraform plans for both existing clusters, plus
Hyper-V provisioning and power commands.

The existing Hyper-V pair passed the operator-run reboot and active networking
test in December 2026. This demonstrates recovery and connectivity on the existing
cluster; a clean rebuild using the current code remains a separate acceptance test.

Both vLLM releases are deployed on Dell; reliable concurrent GPU sharing remains
a planned milestone. Provisioning remains an explicit operation
and refuses occupied VM names or storage; cleanup does not rebuild the clusters.
The old Docker/Ollama API prototype is retired; it is not part of this architecture.

Next: prove a disposable clean build, keep KVP tools aligned with kernel updates,
benchmark shared GPU workloads, and publish an interactive showcase at aorzu.com.
See the [current milestones](../README.md#next-milestones).
