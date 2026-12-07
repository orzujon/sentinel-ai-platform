moved {
  from = helm_release.sentinel_vllm_advanced
  to   = helm_release.sentinel_vllm_advanced[0]
}

resource "helm_release" "sentinel_vllm_advanced" {
  count = var.enable_advanced_vllm ? 1 : 0

  name      = "sentinel-vllm-advanced"
  namespace = "sentinel-ai"
  chart     = "${path.module}/charts/sentinel-vllm"
  timeout   = 1800
  wait      = true

  values = [
    yamlencode({
      gpuNodeName                  = var.gpu_node_name
      runtimeClassName             = var.runtime_class_name
      modelCachePath               = var.model_cache_path
      name                         = "sentinel-vllm-advanced"
      model                        = "RedHatAI/Qwen3.5-9B-NVFP4"
      servedModelName              = "sentinel-llm-advanced"
      port                         = 8081
      dtype                        = "auto"
      gpuMemoryUtilization         = "0.60"
      maxModelLen                  = "16384"
      maxNumSeqs                   = "1"
      toolCallParser               = "qwen3_coder"
      toolCallParserSingleArgument = false
      reasoningParser              = "qwen3"
      languageModelOnly            = true
    })
  ]

  depends_on = [helm_release.sentinel_vllm]
}
