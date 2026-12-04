variable "release_name" {
  description = "Helm release name."
  type        = string
}

variable "namespace" {
  description = "Namespace containing the Helm release."
  type        = string
}

variable "chart_version" {
  description = "Pinned Datadog chart version."
  type        = string
}

variable "datadog_values" {
  description = "Non-secret Datadog chart values."
  type        = any
}