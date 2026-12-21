# Scaler D: KEDA with its built-in CPU trigger. KEDA creates an ordinary HPA on CPU utilization, so this arm uses the
# KEDA controller with the SAME signal and target as scaler A (HPA on CPU): it separates the controller from the signal.
apiVersion: keda.sh/v1alpha1
kind: ScaledObject
metadata:
  name: ml-inference-keda-cpu
  namespace: default
spec:
  scaleTargetRef:
    name: ml-inference
  pollingInterval: 5
  cooldownPeriod: 120
  minReplicaCount: 1
  maxReplicaCount: @@MAX_REPLICAS@@
  advanced:
    horizontalPodAutoscalerConfig:
      name: ml-inference-keda-cpu
      behavior:
        scaleDown:
          stabilizationWindowSeconds: 120
          selectPolicy: Max
          policies:
            - type: Percent
              value: 100
              periodSeconds: 15
        scaleUp:
          stabilizationWindowSeconds: 0
          selectPolicy: Max
          policies:
            - type: Pods
              value: 4
              periodSeconds: 15
            - type: Percent
              value: 100
              periodSeconds: 15
  triggers:
    - type: cpu
      metricType: Utilization
      metadata:
        value: "@@CPU_TARGET@@"
