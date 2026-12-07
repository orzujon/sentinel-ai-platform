resource "helm_release" "sentinel_vllm" {
  name             = "sentinel-vllm"
  chart            = "${path.module}/charts/sentinel-vllm"
  namespace        = "sentinel-ai"
  create_namespace = true

  wait    = true
  timeout = 900

  values = [yamlencode({
    gpuNodeName      = var.gpu_node_name
    runtimeClassName = var.runtime_class_name
    modelCachePath   = var.model_cache_path
  })]

  depends_on = [
    helm_release.nvidia_device_plugin
  ]
}
