# Sentinel AI Platform

**Kubernetes automation and GPU-backed AI incident investigation.**

| Essential | Open |
| --- | --- |
| Terraform — Datadog, NVIDIA, vLLM, Holmes | [infrastructure/terraform](infrastructure/terraform/README.md) |
| Ansible — Ubuntu and Kubernetes setup | [infrastructure/ansible](infrastructure/ansible/README.md) |
| PowerShell — Hyper-V VM provisioning | [infrastructure/level1](infrastructure/level1/README.md) |
| AI API — retrieval and investigation | [api](api) · [run commands](docs/ai-operations.md) |
| Interview — what to explain and show | [Five-minute guide](docs/interview-guide.md) |

PowerShell creates guests → Ansible configures Kubernetes → Terraform manages
cluster services. The separate Compose lab runs FastAPI, runbook retrieval and Ollama.

**Checks:** GitHub Actions has one manual workflow in this branch: **Check Sentinel**.
Choose API, infrastructure, Terraform or all. Nothing runs on push, pull request
or a schedule. Checks do not deploy or change the lab.

**Status:** lab project; AI output needs human review. Advanced vLLM is defined
but was absent from inspected state. Guardian is an offline demonstration.
Keep private inputs, credentials and Terraform state outside Git.

[Historical evidence and technical references](docs/archive)
