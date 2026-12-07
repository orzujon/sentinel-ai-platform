# Sentinel AI Platform

**Kubernetes automation and GPU-backed AI incident investigation.**

| Essential | Open |
| --- | --- |
| Start — select a cluster and validate private inputs | [sentinel.py and configuration](infrastructure/config/README.md) |
| Terraform — Datadog, NVIDIA, vLLM, Holmes | [infrastructure/terraform](infrastructure/terraform/README.md) |
| Ansible — Ubuntu and Kubernetes setup | [infrastructure/ansible](infrastructure/ansible/README.md) |
| Hyper-V — VM provisioning and power controls | [infrastructure/hyperv](infrastructure/hyperv/README.md) |
| Interview — what to explain and show | [Five-minute guide](docs/interview-guide.md) |

Two separate clusters: **Hyper-V** and **Dell**. PowerShell provisions Hyper-V
guests; Dell's VMware guests are currently created manually. Dell also has a
WSL2 GPU worker. Ansible configures Ubuntu/Kubernetes; Terraform manages cluster
services, including Holmes for investigation and vLLM for model serving.

Use `sentinel.py` with a committed private profile for existing-cluster readiness,
verification, generated Ansible/Terraform inputs and Terraform plans. Hyper-V and
Dell profiles have passed live checks. Hyper-V provisioning also reads a pinned
private profile; existing VM identities and occupied-slot protections remain in
place. VMware VM creation is still manual.

**Checks:** GitHub Actions has one manual workflow in this branch: **Check Sentinel**.
Choose infrastructure, Terraform or all. Nothing runs on push, pull request
or a schedule. Checks do not deploy or change the lab.

**Status:** lab project; AI output needs human review. Both vLLM releases are
deployed on Dell.
Keep private inputs, credentials and Terraform state outside Git.

[Historical evidence and technical references](docs/archive)
