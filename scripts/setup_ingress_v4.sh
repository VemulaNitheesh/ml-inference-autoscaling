#!/usr/bin/env bash
# Installs the ingress controller, routes it to the service, lets Prometheus scrape it, and creates the keda-ingress scaler.
#   bash scripts/setup_ingress_v4.sh
# Idempotent. Afterwards the service answers on http://<minikube ip>/ (through nginx) as well as on the NodePort.
source "$(dirname "$0")/lib.sh"
get_url; ensure_prometheus || die "Prometheus is not reachable"
IP="$(minikube ip)"; INGRESS_URL="http://$IP"
banner "ingress controller"
if ! kubectl -n ingress-nginx get deploy ingress-nginx-controller >/dev/null 2>&1; then
  say "enabling the minikube ingress addon (pulls images, about 2-4 min)"
  minikube addons enable ingress || die "could not enable the ingress addon"
fi
kubectl -n ingress-nginx rollout status deployment/ingress-nginx-controller --timeout=420s || die "the ingress controller did not become ready: kubectl -n ingress-nginx get pods"
ok "controller ready"
for i in $(seq 1 20); do   # the admission webhook needs a moment after the controller starts
  kubectl apply -f k8s/ingress-v4.yaml >/dev/null 2>&1 && break
  [ "$i" = 20 ] && { kubectl apply -f k8s/ingress-v4.yaml; die "could not create the Ingress"; }
  sleep 6
done
ok "ingress rule created"
kubectl apply -f k8s/monitoring/ingress-metrics-v4.yaml || die "could not create the metrics ServiceMonitor"
for i in $(seq 1 40); do curl -sf "$INGRESS_URL/health" >/dev/null 2>&1 && break; [ "$i" = 40 ] && die "the service does not answer on $INGRESS_URL/health (check: kubectl get ingress; minikube ip)"; sleep 3; done
ok "the service answers through the ingress: $INGRESS_URL"
say "waiting for Prometheus to scrape the ingress controller (up to 2 min)"
for i in $(seq 1 24); do
  n=$(curl -s "$PROM_URL/api/v1/query" --data-urlencode 'query=count(nginx_ingress_controller_nginx_process_requests_total)' | python3 -c "import sys,json; r=json.load(sys.stdin)['data']['result']; print(r[0]['value'][1] if r else 0)")
  [ "$n" != 0 ] && break; sleep 5
done
URL_INGRESS="$INGRESS_URL" python scripts/render_ingress_scaler.py || die "the ingress counter is not available (see the message above)"
echo "$INGRESS_URL" > results/v4/ingress_url.txt
ok "ingress variant ready. Load address for it: $INGRESS_URL"
