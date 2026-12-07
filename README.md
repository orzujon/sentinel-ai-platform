<div align="center">

# Sentinel AI Platform

### From virtual machines to Kubernetes and GPU-backed AI.

A platform engineering portfolio by [Orzu](https://github.com/orzujon).

Four connected infrastructure projects. Two independent Kubernetes clusters.

[Projects](#the-projects) · [Architecture](#the-architecture) · [Verified today](#what-works-today) · [Next milestones](#next-milestones)

</div>

---

I’m building the infrastructure behind an AI platform: provisioning Ubuntu VMs,
establishing trusted access, bootstrapping Kubernetes, and managing the services
that run on it. Sentinel brings that work into one repository, with clear ownership
for PowerShell, Ansible and Terraform.

The lab connects infrastructure engineering with a practical use case: GPU model
serving with **vLLM**, observability with **Datadog**, and AI-assisted incident
investigation with **Holmes**.

## The projects

| Project | Problem it solves | Explore the implementation |
| --- | --- | --- |
| **01 · VM provisioning** | Create Ubuntu guests on Hyper-V with explicit disks, networking and VM ownership checks. | [PowerShell & Hyper-V](infrastructure/hyperv/) |
| **02 · Trusted guest setup** | Verify VM identity and SSH host keys before Ansible checks access and prepares Ubuntu, containerd and Kubernetes packages. | [SSH trust](infrastructure/hyperv/tools/Invoke-SentinelFreshTrust.ps1) · [Ansible playbooks](infrastructure/ansible/playbooks/) |
| **03 · Kubernetes bootstrap** | Initialize the control plane, install Flannel, join workers, and exercise DNS, networking and reboot recovery. | [Ansible orchestration](infrastructure/ansible/fresh_cluster.py) |
| **04 · Cluster services & AI** | Manage monitoring, GPU device discovery, model serving and investigation services inside Kubernetes. | [Terraform environments](infrastructure/terraform/) |

**The ownership boundary:** PowerShell creates the Hyper-V VMs. Ansible prepares
their operating systems and builds Kubernetes. Terraform manages resources and
Helm releases **inside the existing clusters**.

## The architecture

```mermaid
flowchart TB
    config["Private configuration · pinned Git revision"]
    config -. "VM and guest inputs" .-> hv
    config -. "Guest inputs" .-> da
    config -. "Cluster and state binding" .-> ht
    config -. "Cluster and state binding" .-> dt

    subgraph hyperv["HYPER-V · provisioning and cluster lifecycle"]
        hv["PowerShell · Ubuntu VMs"] --> trust["VM identity + pinned SSH trust"]
        trust --> ha["Ansible · OS preparation + Kubernetes"]
        ha --> hk["Hyper-V Kubernetes cluster"]
        hk --> ht["Terraform · Datadog"]
    end

    subgraph dell["DELL / VMWARE · GPU and AI services"]
        dv["Manually created Ubuntu VMs"] --> da["Ansible · guest configuration"]
        da --> dk["Dell Kubernetes cluster"]
        gpu["WSL2 GPU worker"] --> dk
        dk --> dt["Terraform · Datadog + NVIDIA + vLLM + Holmes"]
    end

    classDef config fill:#eef2ff,stroke:#6366f1,color:#1e1b4b
    classDef automation fill:#ecfdf5,stroke:#059669,color:#064e3b
    classDef cluster fill:#eff6ff,stroke:#2563eb,color:#1e3a8a
    class config config
    class hv,trust,ha,da,ht,dt automation
    class hk,dk cluster
```

These are **separate clusters**, each with its own configuration and Terraform
state. Dell’s VMware VMs are currently created manually; its external WSL2 GPU
worker is excluded from VM guest preparation. GPU workloads run on Dell.

### One configuration source, explicit targets

A separate private repository holds environment-specific values and credential
references. Commands select a cluster and a full configuration commit; the loader
validates that profile and generates the Ansible and Terraform inputs. Credentials
and Terraform state stay outside this public repository.

[`sentinel.py`](sentinel.py) is the entry point for configuration validation,
guest readiness, cluster verification and Terraform plans. It does not expose an
automatic apply, reset or delete command. [Configuration and commands →](infrastructure/config/README.md)

## What works today

| Evidence | What it demonstrates |
| --- | --- |
| **Hyper-V reboot test passed · December 2026** | The existing pair survived sequential reboots and passed Kubernetes, DNS, cross-node and Service connectivity checks. |
| **Private profiles used for both clusters** | Explicit environment selection, cluster identity verification and separate state bindings. |
| **vLLM deployed on Dell** | GPU model-serving deployments alongside Terraform definitions for monitoring and investigation services. |
| **Offline regression checks** | Configuration, Ansible and Hyper-V tests, plus Terraform validation in the [manual check workflow](.github/workflows/check.yml). |

This is an actively developed lab. A complete clean rebuild with the current code
and an application-level acceptance run remain to be demonstrated. Deployed model
servers do not yet demonstrate reliable GPU sharing between workloads. AI
investigation output requires human review; automated remediation is not part of
the platform.

## Take a closer look

**For a five-minute walkthrough:** [architecture, decisions and code to show](docs/interview-guide.md).

**For hands-on operation:** [Hyper-V](infrastructure/hyperv/README.md) ·
[Ansible](infrastructure/ansible/README.md) ·
[Terraform](infrastructure/terraform/README.md) ·
[Private configuration](infrastructure/config/README.md).

GitHub Actions has one **manually triggered validation workflow**. It does not
deploy to the lab. Older experiments and dated acceptance records are kept in the
[archive](docs/archive/), outside the current operating path.

## Next milestones

- [ ] **Prove a clean rebuild:** use a disposable Hyper-V pair, then validate cluster services and application behavior without deleting the working lab.
- [ ] **Keep KVP healthy across kernel updates:** ensure Hyper-V guest tools follow the installed kernel and verify identity exchange after reboot.
- [ ] **Share one GPU across multiple workloads:** evaluate supported scheduling and memory controls on the actual hardware; measure concurrent throughput, latency and contention before choosing a design.
- [ ] **Build the aorzu.com showcase:** an interactive walkthrough of the architecture, build stages, engineering decisions and measured results. Planned; not yet published as part of this project.
