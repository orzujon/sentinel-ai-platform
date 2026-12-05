variable "kubeconfig_path" {
  description = "Windows path to the kubeconfig containing the Dell context."
  type        = string
}

variable "kube_context" {
  description = "Explicit Dell-cluster kubeconfig context."
  type        = string
}

variable "release_name" {
  description = "Desired Datadog Helm release name."
  type        = string
  default     = "datadog"
}

variable "namespace" {
  description = "Namespace for the Datadog Helm release."
  type        = string
  default     = "datadog"
}

variable "chart_version" {
  description = "Datadog chart version to install. Keep aligned with Windows initially."
  type        = string
  default     = "3.274.0"
}

variable "datadog_values" {
  description = "Complete intended non-secret Datadog chart values for Dell."
  type        = any
}
