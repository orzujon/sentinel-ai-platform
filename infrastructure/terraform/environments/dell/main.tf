provider "helm" {
  kubernetes = {
    config_path    = var.kubeconfig_path
    config_context = var.kube_context
  }
}

module "datadog_agent" {
  source = "../../modules/datadog-agent"

  release_name   = var.release_name
  namespace      = var.namespace
  chart_version  = var.chart_version
  datadog_values = var.datadog_values
}
