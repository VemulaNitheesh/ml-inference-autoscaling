# Prometheus Adapter: expose per-pod prediction request rate for custom HPA.
prometheus:
  url: http://prom-kube-prometheus-stack-prometheus.monitoring.svc
  port: 9090

metricsRelistInterval: 15s

rules:
  default: false
  custom:
    - seriesQuery: 'inference_requests_total{namespace!="",pod!=""}'
      resources:
        overrides:
          namespace: {resource: namespace}
          pod: {resource: pod}
      name:
        matches: "^inference_requests_total$"
        as: "inference_requests_per_second"
      metricsQuery: 'sum by (<<.GroupBy>>) (rate(<<.Series>>{<<.LabelMatchers>>}[@@WINDOW@@]))'
