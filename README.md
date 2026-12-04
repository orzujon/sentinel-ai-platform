# Sentinel AI Platform

**Provision Kubernetes. Run GPU inference. Investigate incidents with evidence.**

A personal platform engineering lab combining infrastructure automation with
AI-assisted incident investigation. The investigation API is advisory; its
answers require human review. This is a lab project, not a production installer.

## Find what you need

| I want to… | Open this |
| --- | --- |
| Explain the project in an interview | [Five-minute walkthrough](docs/interview-guide.md) |
| Find Terraform, inputs and state setup | [Terraform](infrastructure/terraform/README.md) |
| Find Ansible and Kubernetes automation | [Ansible](infrastructure/ansible/README.md) |
| Build or inspect Hyper-V guests | [VM provisioning](infrastructure/level1/README.md) |
| Run the AI API and its evaluations | [AI operations](docs/ai-operations.md) |
| See results, trade-offs and limitations | [Engineering case study](docs/portfolio-case-study.md) |
| Find deeper documentation | [Documentation index](docs/README.md) |

## How it fits together

```text
PowerShell → Hyper-V / Ubuntu → Ansible → Kubernetes
                                           ↓
                       Terraform → Datadog + NVIDIA + vLLM + Holmes

Docker Compose → FastAPI → runbook retrieval → Ollama → advisory report
```

These are related lab tracks, not a single integrated deployment pipeline.
Terraform manages Kubernetes services; it does not provision the Hyper-V VMs.

## What is implemented

| Area | Evidence and limits |
| --- | --- |
| AI investigation | FastAPI, Ollama, lexical runbook retrieval, abstention and offline tests; [GPU baseline](benchmarks/2026-10-24-local-inference-baseline.md) recorded in October 2026 |
| Kubernetes bootstrap | PowerShell and Ansible automation; [operator-reported clean bootstrap and reboot acceptance](infrastructure/level1/CLEAN-BOOTSTRAP-ACCEPTANCE.md) recorded in November 2026 |
| Terraform | Separate Windows and Dell roots; existing state remains outside Git. Advanced vLLM is defined in code but was absent from the inspected state |
| Self-healing | [Guardian](infrastructure/self_healing/README.md) has an offline-tested, deterministic repair proposal; live deployment is not established |

Recorded lab results are historical evidence, not a claim that the clusters are
healthy today. [Consolidation status](docs/repository-status.md) distinguishes
published code, recovered local work and remaining validation.

## Try an offline demonstration

From the repository root:

```powershell
python infrastructure/self_healing/guardian.py --mode plan --snapshot infrastructure/self_healing/fixtures/zero-replica.json
```

This produces a proposed recovery plan without contacting or changing a cluster.
For the Docker/GPU application, follow [AI operations](docs/ai-operations.md).

## Repository map

```text
api/                         FastAPI investigation service and tests
infrastructure/
  terraform/                 Windows and Dell service deployments
  ansible/                   Guest configuration and Kubernetes playbooks
  level1/                    Windows / Hyper-V provisioning
  config/                    Private configuration validation and examples
  self_healing/              Guardian demonstration
knowledge/runbooks/          Retrieval source material
evaluations/                 Synthetic cases and assessment evidence
benchmarks/                  Recorded performance results
docs/                        Guides, architecture and research
```

Keep private inventories, kubeconfigs, credentials, Terraform state and local
inputs outside version control. Existing scripts retain their paths so their
imports, tests and operator workflows continue to resolve.
