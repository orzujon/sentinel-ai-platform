resource "helm_release" "nvidia_device_plugin" {
  name             = "nvidia-device-plugin"
  repository       = "https://nvidia.github.io/k8s-device-plugin"
  chart            = "nvidia-device-plugin"
  version          = "0.19.2"
  namespace        = "nvidia-device-plugin"
  create_namespace = true

  values = [
    yamlencode({
      runtimeClassName   = var.runtime_class_name
      failOnInitError    = true
      deviceListStrategy = "envvar"
      migStrategy        = "none"

      nodeSelector = {
        "kubernetes.io/hostname" = var.gpu_node_name
      }

      tolerations = [
        {
          key      = "nvidia.com/gpu"
          operator = "Equal"
          value    = "true"
          effect   = "NoSchedule"
        }
      ]
      config = {
        default = "time-slicing"
        map = {
          "time-slicing" = <<-EOT
            version: v1
            sharing:
              timeSlicing:
                renameByDefault: false
                failRequestsGreaterThanOne: true
                resources:
                  - name: nvidia.com/gpu
                    replicas: 2
          EOT
        }
      }
    })
  ]
}
