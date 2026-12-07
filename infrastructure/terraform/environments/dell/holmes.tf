resource "kubernetes_service_account_v1" "holmes" {
  # The existing base release owns namespace creation; do not add a second owner.
  depends_on = [helm_release.sentinel_vllm]
  metadata {
    name      = "sa-sentinel-holmes"
    namespace = "sentinel-ai"
  }
}

resource "kubernetes_cluster_role_v1" "holmes" {
  metadata {
    name = "sentinel-holmes-reader"
  }

  rule {
    api_groups = [""]
    resources = [
      "pods",
      "pods/log",
      "services",
      "endpoints",
      "events",
      "nodes",
      "namespaces"
    ]
    verbs = ["get", "list", "watch"]
  }

  rule {
    api_groups = ["apps"]
    resources = [
      "deployments",
      "replicasets",
      "statefulsets",
      "daemonsets"
    ]
    verbs = ["get", "list", "watch"]
  }

  rule {
    api_groups = ["batch"]
    resources  = ["jobs", "cronjobs"]
    verbs      = ["get", "list", "watch"]
  }

  rule {
    api_groups = ["networking.k8s.io"]
    resources  = ["ingresses", "networkpolicies"]
    verbs      = ["get", "list", "watch"]
  }

  rule {
    api_groups = ["discovery.k8s.io"]
    resources  = ["endpointslices"]
    verbs      = ["get", "list", "watch"]
  }

  rule {
    api_groups = ["metrics.k8s.io"]
    resources  = ["pods", "nodes"]
    verbs      = ["get", "list"]
  }
}

resource "kubernetes_cluster_role_binding_v1" "holmes" {
  metadata {
    name = "sentinel-holmes-reader"
  }

  role_ref {
    api_group = "rbac.authorization.k8s.io"
    kind      = "ClusterRole"
    name      = kubernetes_cluster_role_v1.holmes.metadata[0].name
  }

  subject {
    kind      = "ServiceAccount"
    name      = kubernetes_service_account_v1.holmes.metadata[0].name
    namespace = "sentinel-ai"
  }
}

resource "helm_release" "holmes" {
  name       = "sentinel-holmes"
  repository = "https://robusta-charts.storage.googleapis.com"
  chart      = "holmes"
  version    = "0.49.0"
  namespace  = "sentinel-ai"

  values = [
    file("${path.module}/holmes-values.yaml")
  ]

  wait    = true
  timeout = 600

  depends_on = [
    kubernetes_cluster_role_binding_v1.holmes
  ]
}
