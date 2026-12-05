variable "kubeconfig_path" {
  description = "Path to the Windows kubeconfig."
  type        = string
}

variable "kube_context" {
  description = "Kubeconfig context for the Windows cluster."
  type        = string
  default     = "sentinel"
}

variable "release_name" {
  description = "Existing Datadog Helm release name."
  type        = string
}

variable "namespace" {
  description = "Namespace containing the Datadog release."
  type        = string
}

variable "chart_version" {
  description = "Datadog Helm chart version."
  type        = string
  default     = "3.274.0"
}

variable "datadog_values" {
  description = "Non-secret Datadog Helm values."
  type        = any
}