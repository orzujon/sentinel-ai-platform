# Sentinel in five minutes

[Project home](../README.md)

**Opening:** “Sentinel is my platform engineering lab. I automate Ubuntu and
Kubernetes provisioning, manage cluster services with Terraform, and explore
AI incident investigation with explicit evidence and human review.”

| Time | Explain | Show |
| --- | --- | --- |
| 0–1 min | The problem and the two lab tracks | [Case study](archive/docs/portfolio-case-study.md) |
| 1–2 min | Host provisioning, guest configuration and cluster validation | [Hyper-V entry point](../infrastructure/level1/tools/Invoke-SentinelFreshCluster.ps1), [Ansible map](../infrastructure/ansible/README.md) |
| 2–3 min | Separate environments, shared modules and private state | [Terraform map](../infrastructure/terraform/README.md), [Datadog module](../infrastructure/terraform/modules/datadog-agent/main.tf) |
| 3–4 min | Deterministic retrieval before model generation | [API](../api/main.py), [retrieval](../api/retrieval.py), [runbooks](../knowledge/runbooks) |
| 4–5 min | Evidence, failure modes and what remains unfinished | [Evaluation rubric](../evaluations/README.md), [baseline](archive/benchmarks/2026-10-24-local-inference-baseline.md) |

## Useful answers

- **Why Terraform and Ansible?** Terraform describes cluster service resources;
  Ansible configures Ubuntu and bootstraps Kubernetes. PowerShell handles the
  Windows/Hyper-V host. Each has a distinct ownership boundary.
- **How are environments separated?** Windows and Dell have separate Terraform
  roots and state files. Explicit kubeconfig contexts select the target.
- **What makes the AI output trustworthy?** Retrieval sources are selected by
  application code. Exact no-match inputs abstain; mechanical checks flag output
  problems. Neither proves the diagnosis is correct, so human review remains.
- **What has actually run?** Point to dated evidence. The published API baseline
  and operator-reported bootstrap are different from new source-only additions.
  Advanced vLLM was not in the inspected Terraform state; Guardian is an offline
  demonstration. Do not describe either as verified production operation.
- **What would you improve next?** A reviewed live plan from the consolidated
  checkout, Dell bootstrap acceptance, authentication for the API, and broader
  labelled evaluation. The three-runbook lexical retriever has clear limits.

Keep the homepage open during the interview. Every major component is one link
away; use the detailed stage records only when discussing a specific failure.
