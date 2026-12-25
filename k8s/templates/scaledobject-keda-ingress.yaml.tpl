# KEDA on request rate counted at the ingress controller, in FRONT of the pods (v4 experiment).
# Same trigger settings, threshold, polling and scaling behaviour as scaledobject-keda.yaml; only the query differs.
apiVersion: keda.sh/v1alpha1
kind: ScaledObject
metadata:
  name: ml-inference-keda-ingress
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
      name: ml-inference-keda-ingress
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
    - type: prometheus
      metricType: AverageValue
      metadata:
        serverAddress: http://prom-kube-prometheus-stack-prometheus.monitoring.svc.cluster.local:9090
        metricName: inference_requests_per_second_ingress
        query: '@@INGRESS_QUERY@@'
        threshold: "@@REQUEST_RATE_TARGET@@"
