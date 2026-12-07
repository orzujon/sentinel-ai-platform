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

# Compatibility defaults preserve existing manually supplied tfvars during migration.
# New private cluster profiles must supply all three values explicitly.
variable "gpu_node_name" {
  type        = string
  description = "Existing GPU worker selected by the Dell private profile."
  default     = "sentinel-gpu01"
}

variable "runtime_class_name" {
  type        = string
  description = "Existing externally managed NVIDIA RuntimeClass."
  default     = "nvidia"
}

variable "model_cache_path" {
  type        = string
  description = "Existing GPU-node host path for model storage."
  default     = "/var/lib/sentinel/huggingface"
}

variable "enable_advanced_vllm" {
  type        = bool
  description = "Manage the advanced vLLM release. Keep false when preserving an environment where it is absent."
  default     = true
}
