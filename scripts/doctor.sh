#!/usr/bin/env bash
# Checks everything the experiment needs and tells you the exact command to fix anything that is wrong.
#   bash scripts/doctor.sh          (start_all.sh runs it automatically)
source "$(dirname "$0")/lib.sh"
FAILS=0
bad() { fail "$1"; fix "$2"; FAILS=$((FAILS + 1)); }

banner "CHECKING THE MACHINE AND THE CLUSTER"

# --- python packages
miss=$(python - <<'PY' 2>/dev/null
import importlib
print(" ".join(m for m in ("pandas", "numpy", "scipy", "matplotlib", "pytest", "locust", "yaml") if importlib.util.find_spec(m) is None))
PY
)
if [ -z "$miss" ]; then ok "python packages installed"
else warn "missing python packages: $miss - installing"; pip install -q -r requirements-experiments.txt pyyaml >/dev/null 2>&1 \
  && ok "installed" || bad "could not install python packages" "pip install -r requirements-experiments.txt pyyaml"; fi

# --- disk and memory
free_gb=$(df -P . | awk 'NR==2{printf "%d", $4/1048576}')
[ "${free_gb:-0}" -ge 5 ] && ok "disk space: ${free_gb} GB free" || bad "only ${free_gb} GB free disk" "free some space (docker system prune -f; delete old files)"
mem_mb=$(free -m | awk '/Mem:/{print $7}')
[ "${mem_mb:-0}" -ge 2000 ] && ok "memory available: ${mem_mb} MB" || bad "only ${mem_mb} MB memory available" "close other programs (re-run with CLOSE_APPS=yes) or restart the laptop"

# --- power
ac=$(cat /sys/class/power_supply/A*/online 2>/dev/null | head -1)
if [ "${ac:-1}" = "0" ]; then bad "charger not connected" "plug in the charger"; else ok "power: charger connected (or not detectable)"; fi
gov=$(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor 2>/dev/null || echo n/a)
if [ "$gov" = "powersave" ]; then
  if sudo -n cpupower frequency-set -g performance >/dev/null 2>&1; then ok "CPU governor switched to performance"
  else bad "CPU is in power-save mode" "sudo cpupower frequency-set -g performance   (then run this again)"; fi
else ok "CPU governor: $gov"; fi

# --- cluster tools
for t in kubectl minikube curl; do command -v $t >/dev/null && ok "$t found" || bad "$t not found" "install $t"; done
if command -v minikube >/dev/null; then
  if minikube status 2>/dev/null | grep -q "host: Running"; then ok "minikube is running"
  else warn "minikube is not running - starting it (a few minutes)"; minikube start >/dev/null 2>&1 \
    && ok "minikube started" || bad "minikube would not start" "minikube delete && minikube start --cpus=6 --memory=8192"; fi
fi
if command -v kubectl >/dev/null; then
  ctx=$(kubectl config current-context 2>/dev/null); [ "$ctx" = "minikube" ] && ok "kubectl points at minikube" \
    || bad "kubectl points at '$ctx'" "kubectl config use-context minikube"
  cpus=$(kubectl get nodes -o jsonpath='{.items[0].status.capacity.cpu}' 2>/dev/null)
  [ "${cpus:-0}" -ge 6 ] && ok "cluster has $cpus CPUs" || warn "cluster has only ${cpus:-?} CPUs: the 6C bursts need about 8 pods; consider: minikube stop && minikube start --cpus=8 --memory=8192"

  # metrics-server
  if kubectl top nodes >/dev/null 2>&1; then ok "metrics-server works (kubectl top)"
  else warn "metrics-server not answering - enabling it"; minikube addons enable metrics-server >/dev/null 2>&1; sleep 45
    kubectl top nodes >/dev/null 2>&1 && ok "metrics-server enabled" || bad "metrics-server still not working" "minikube addons enable metrics-server; wait 2 minutes; kubectl top nodes"; fi

  # KEDA
  if kubectl get crd scaledobjects.keda.sh >/dev/null 2>&1 && kubectl -n keda get deploy keda-operator >/dev/null 2>&1; then ok "KEDA is installed"
  else bad "KEDA is not installed" "helm repo add kedacore https://kedacore.github.io/charts && helm upgrade --install keda kedacore/keda -n keda --create-namespace"; fi

  # Prometheus + ServiceMonitor
  if kubectl -n monitoring get pods 2>/dev/null | grep -q "prometheus-prom-kube-prometheus-stack-prometheus-0.*Running"; then ok "Prometheus pod is running"
  else bad "Prometheus pod not running" "kubectl -n monitoring get pods   (wait a few minutes after minikube start; if missing: helm upgrade --install prom prometheus-community/kube-prometheus-stack -n monitoring --create-namespace)"; fi
  kubectl get servicemonitor ml-inference >/dev/null 2>&1 && ok "ServiceMonitor present" \
    || { kubectl apply -f k8s/monitoring/servicemonitor.yaml >/dev/null 2>&1 && ok "ServiceMonitor applied" || bad "ServiceMonitor missing" "kubectl apply -f k8s/monitoring/servicemonitor.yaml"; }
  ensure_prometheus && ok "Prometheus reachable on localhost:9090" || bad "Prometheus not reachable on localhost:9090" "kubectl -n monitoring port-forward svc/prom-kube-prometheus-stack-prometheus 9090:9090 &   (see /tmp/prom-pf.log)"

  # the application
  if kubectl get deployment ml-inference >/dev/null 2>&1; then
    kubectl apply -f k8s/deployment.yaml >/dev/null 2>&1
    kubectl rollout status deployment/ml-inference --timeout=240s >/dev/null 2>&1 && ok "deployment ml-inference is ready" \
      || bad "deployment ml-inference is not ready" "kubectl get pods; kubectl describe pod -l app=ml-inference | tail -20"
  else kubectl apply -f k8s/deployment.yaml -f k8s/service.yaml >/dev/null 2>&1 && ok "deployment created" || bad "deployment missing" "kubectl apply -f k8s/deployment.yaml -f k8s/service.yaml"; fi
  get_url
  if curl -sf "$URL/health" >/dev/null 2>&1; then ok "service answers at $URL"
  else bad "service does not answer at $URL" "minikube service ml-inference --url   (use that address: export URL=<it>)"; fi
  if curl -sf -X POST "$URL/predict" -H 'Content-Type: application/json' -d @load/payload.json >/dev/null 2>&1; then ok "/predict works"
  else bad "/predict failed" "check load/payload.json and: kubectl logs -l app=ml-inference --tail=20"; fi
  curl -sf "$URL/metrics" 2>/dev/null | grep -q "inference_requests_total" && ok "request counter (inference_requests_total) is exported" \
    || bad "the request counter is missing: the running image is too old" "eval \$(minikube docker-env) && docker build -t ml-inference:v2 . && kubectl rollout restart deployment/ml-inference"
fi

# --- repo
git remote -v 2>/dev/null | grep -q push && ok "git remote configured (results can be pushed)" || warn "no git remote: finish.sh will not be able to push"

echo
if [ $FAILS -eq 0 ]; then echo "ALL CHECKS PASSED"; exit 0
else echo "$FAILS check(s) FAILED. Run the FIX command shown under each [FAIL] line, then run this again."; exit 1; fi
