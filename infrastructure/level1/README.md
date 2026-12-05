# PowerShell — Hyper-V provisioning

| Task | Entry point |
| --- | --- |
| Fresh two-node cluster | [Invoke-SentinelFreshCluster.ps1](tools/Invoke-SentinelFreshCluster.ps1) |
| Original staged host/image/VM pipeline | [sentinel.ps1](sentinel.ps1) |
| Review the fresh-cluster procedure | [Operator guide](../../docs/archive/infrastructure/level1/FRESH-CLUSTER.md) |

Keep existing VM disks, image caches, SSH trust and private configuration at their
current paths. Do not replay bootstrap on occupied VM names. Provisioning and
destructive operations retain their existing approval gates.

November 2026 acceptance records report a successful fresh bootstrap and reboot
test; they do not prove current cluster health.

[Detailed reference](../../docs/archive/infrastructure/level1/README.md) · [Home](../../README.md)
