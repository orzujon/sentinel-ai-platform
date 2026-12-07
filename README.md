# Sentinel AI Platform

**Kubernetes automation and GPU-backed AI incident investigation.**

| Essential | Open |
| --- | --- |
| Start — select a cluster and validate private inputs | [sentinel.py and configuration](infrastructure/config/README.md) |
| Terraform — Datadog, NVIDIA, vLLM, Holmes | [infrastructure/terraform](infrastructure/terraform/README.md) |
| Ansible — Ubuntu and Kubernetes setup | [infrastructure/ansible](infrastructure/ansible/README.md) |
| PowerShell — Hyper-V VM provisioning | [infrastructure/level1](infrastructure/level1/README.md) |
| Interview — what to explain and show | [Five-minute guide](docs/interview-guide.md) |

Two separate clusters: **Hyper-V** and **Dell**. PowerShell provisions Hyper-V
guests; Dell's VMware guests are currently created manually. Dell also has a
WSL2 GPU worker. Ansible configures Ubuntu/Kubernetes; Terraform manages cluster
services, including Holmes for investigation and vLLM for model serving.

The new configuration entry point reads a pinned private profile and supports
checks and plans only. Private profiles still need live verification before
replacing the existing deployment routes. VMware VM creation is not automated yet.

**Checks:** GitHub Actions has one manual workflow in this branch: **Check Sentinel**.
Choose infrastructure, Terraform or all. Nothing runs on push, pull request
or a schedule. Checks do not deploy or change the lab.

**Status:** lab project; AI output needs human review. Advanced vLLM is defined
but was absent from inspected state. Guardian is an offline demonstration.
Keep private inputs, credentials and Terraform state outside Git.

[Historical evidence and technical references](docs/archive)
