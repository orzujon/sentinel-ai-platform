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
  validation {
    condition = try(
      length(trimspace(var.datadog_values.datadog.apiKeyExistingSecret)) > 0 &&
      !contains(keys(var.datadog_values.datadog), "apiKey") &&
      !contains(keys(var.datadog_values.datadog), "appKey"),
      false
    )
    error_message = "Use datadog.apiKeyExistingSecret; inline apiKey/appKey values are not supported."
  }
}
