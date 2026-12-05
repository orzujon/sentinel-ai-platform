resource "helm_release" "sentinel_vllm" {
  name             = "sentinel-vllm"
  chart            = "${path.module}/charts/sentinel-vllm"
  namespace        = "sentinel-ai"
  create_namespace = true

  wait    = true
  timeout = 900

  depends_on = [
    helm_release.nvidia_device_plugin
  ]
}