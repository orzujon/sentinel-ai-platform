> Historical record: the Docker/Ollama API prototype was retired on 5 December 2026. References to that stack below are superseded.

# Consolidation status — 4 December 2026

[Project home](../../../README.md)

## What was behind

The original development checkout matched GitHub `main` at `f0829d1`.
The separate fresh-cluster checkout was four commits behind that revision.
An older disconnected infrastructure checkout contained untracked Terraform;
GitHub main contained no Terraform tree.

Five local Ansible files were outside the published commit: two modified
playbooks, Ubuntu prerequisites and two Dell bootstrap variants. They are now
included in this review branch. The variants remain separately labelled
because there is no evidence that the candidate safely replaces the earlier one.

## What changed

- A short homepage and task-based guides replace stage-number navigation.
- Detailed AI commands moved to `ai-operations.md`; original infrastructure
  reference text is collapsed beneath current entry-point guides.
- Terraform source, chart, examples and lock files are brought into the same
  repository as Ansible and the API. Private state and inputs are excluded.
- The adjacent NVIDIA RuntimeClass prerequisite is included as a manifest.
- Dell Kubernetes and Helm providers share explicit target inputs. Resource
  addresses, release names, chart pins and existing runtime paths are retained.
- A Terraform workflow validates both environments without a backend or cluster.

## Evidence boundaries

The existing Windows state contained Datadog. Dell state contained Datadog,
NVIDIA, base vLLM, Holmes and its RBAC. Advanced vLLM existed only in source
relative to the inspected state; its live deployment was not verified.

The cleanup performs no infrastructure apply, import, resource deletion or state
migration. Previous checkouts remain intact. Live plan and Dell bootstrap
acceptance from the consolidated path remain separate validation work.

Unmerged feature/proposal branches are not automatically merged or deleted.
For example, the Terraform Level 1 foundation branch is a different proposal
from the recovered Kubernetes-service Terraform roots.

## Validation of this cleanup

- Both Terraform roots initialized with their existing lock files, backend
  disabled, and passed `terraform validate`; recursive formatting passed.
- The local vLLM chart passed `helm lint`.
- Linux regression suites ran 187 tests: 186 passed, one skipped (28 config,
  109 Ansible, 38 provisioning, 12 Guardian). Initial Windows-only failures
  involved POSIX permissions, symlink privileges and Bash; the same suites
  passed in an isolated WSL filesystem copy without changing the tests.
- Fresh-cluster rendered playbooks, both recovered Dell workflows and the
  modified readiness/Flannel playbooks passed Ansible syntax checks.
- No live infrastructure plan/apply or Dell guest execution was performed.
