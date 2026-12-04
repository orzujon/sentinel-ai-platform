# Documentation

[Project home](../README.md) · [Interview walkthrough](interview-guide.md)

Start with the guide for the task you are doing. Dated notes and stage numbers
are supporting records, not the primary navigation.

## Everyday guides

| Task | Guide |
| --- | --- |
| Terraform services and state | [Terraform](../infrastructure/terraform/README.md) |
| Guest configuration and Kubernetes | [Ansible](../infrastructure/ansible/README.md) |
| VM provisioning | [Hyper-V](../infrastructure/level1/README.md) |
| AI requests, retrieval and tests | [AI operations](ai-operations.md) |
| Docker lifecycle and model storage | [Compose operations](compose-operations.md) |
| Understand checkout differences | [Repository status](repository-status.md) |

## Engineering evidence

- [Case study](portfolio-case-study.md): problem, results and trade-offs.
- [Evaluation rubric](../evaluations/README.md): retrieval accuracy versus diagnosis quality.
- [Inference baseline](../benchmarks/2026-10-24-local-inference-baseline.md): measured local performance.
- [Clean cluster acceptance](../infrastructure/level1/CLEAN-BOOTSTRAP-ACCEPTANCE.md): dated operator evidence.

<details>
<summary>Architecture, historical stages and research</summary>

- [Infrastructure architecture](../infrastructure/level1/docs/ARCHITECTURE.md)
- [Configuration and secrets decision](architecture/adr-0001-config-and-secrets.md)
- [Image catalog decision](architecture/adr-0002-runner-image-catalog-and-public-showcase.md)
- [Configuration contract](architecture/config-contract-v1alpha1.md)
- [Private cloud proposal](architecture/rfc-0003-sentinel-fabric.md)
- [Original RAG plan](day2-rag-plan.md)
- [Inference observability](inference-observability.md)
- [Stage 4.2 details](../infrastructure/ansible/STAGE-4.2.md)
- [Stage 4.3 details](../infrastructure/ansible/STAGE-4.3.md)
- [Stage 5.4 experiment](../infrastructure/level1/STAGE54.md)
- [Stage 5.5 worker rebuild](../infrastructure/level1/STAGE55.md)
- [Historical handoff](../infrastructure/level1/HANDOFF-2026-11-03.md)
- [Self-healing research protocol](research/self-healing-kubernetes/REPLICATION-PLAN.md)
- [Platform engineering research](research/jpmc-platform-engineering-2026.md)

</details>
