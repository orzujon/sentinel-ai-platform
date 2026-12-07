resource "helm_release" "this" {
  name       = var.release_name
  repository = "https://helm.datadoghq.com"
  chart      = "datadog"
  version    = var.chart_version
  namespace  = var.namespace

  create_namespace = false
  values           = [yamlencode(var.datadog_values)]
}