# Sentinel in five minutes

[Project home](../README.md)

“Sentinel is my platform engineering lab: Windows/Hyper-V provisioning,
Ansible-managed Kubernetes, and Terraform-managed monitoring and GPU services.”

| Explain | Show |
| --- | --- |
| One private profile per cluster; checks before cutover | [Configuration entry point](../infrastructure/config/README.md) |
| Provision Ubuntu guests and configure Kubernetes | [Hyper-V](../infrastructure/level1/README.md) · [Ansible](../infrastructure/ansible/README.md) |
| Separate Windows/Dell environments and private state | [Terraform](../infrastructure/terraform/README.md) |
| Run models on the GPU | [NVIDIA plugin](../infrastructure/terraform/environments/dell/nvidia.tf) · [vLLM](../infrastructure/terraform/environments/dell/vllm.tf) |
| Configure incident investigation | [Holmes deployment and RBAC](../infrastructure/terraform/environments/dell/holmes.tf) · [Model and tool settings](../infrastructure/terraform/environments/dell/holmes-values.yaml) |
| Show dated bootstrap evidence | [Acceptance record](archive/infrastructure/level1/CLEAN-BOOTSTRAP-ACCEPTANCE.md) |

PowerShell owns host provisioning; Ansible owns guest configuration and cluster
bootstrap; Terraform owns cluster services. State and credentials stay private.
Dell's VMware VMs are currently created manually. Its WSL2 GPU worker belongs to
the Dell cluster but is excluded from VM guest preparation. The new private-profile
entry point supports checks and plans; deployment cutover is still pending.

Distinguish configuration from proof: advanced vLLM was absent from inspected
state, Dell bootstrap needs live acceptance, and Guardian is an offline demo.
The old Docker/Ollama API prototype is retired; it is not part of this architecture.
