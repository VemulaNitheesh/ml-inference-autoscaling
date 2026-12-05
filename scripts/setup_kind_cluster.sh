#!/usr/bin/env bash
# Build a 3-worker kind cluster with everything the experiments need.
# Run this on the machine that will host the cluster. Requires docker, kind, kubectl, helm.
#
#   HOST_IP=192.168.1.20 bash scripts/setup_kind_cluster.sh
#
# Afterwards copy kubeconfig-autoscale.yaml to the LOAD GENERATOR machine:
#   export KUBECONFIG=~/kubeconfig-autoscale.yaml ; export URL=http://$HOST_IP:30080
#
# NOTE: kind nodes are containers that share the host's CPUs. This gives a realistic multi-node scheduling and
# networking path but NOT hardware-isolated nodes; state this in the paper, or use k3s on three machines.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${HOST_IP:?set HOST_IP to the address of this machine}"
CLUSTER="${CLUSTER:-autoscale}"
for t in docker kind kubectl helm; do command -v $t >/dev/null || { echo "missing: $t"; exit 1; }; done

sed "s/@@HOST_IP@@/$HOST_IP/" cluster/kind-3node.yaml.tpl > cluster/kind-3node.yaml
kind get clusters | grep -qx "$CLUSTER" || kind create cluster --name "$CLUSTER" --config cluster/kind-3node.yaml

docker build -t ml-inference:v2 .
kind load docker-image ml-inference:v2 --name "$CLUSTER"

helm repo add metrics-server https://kubernetes-sigs.github.io/metrics-server/ >/dev/null
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts >/dev/null
helm repo add kedacore https://kedacore.github.io/charts >/dev/null
helm repo update >/dev/null

# kind kubelets use self-signed certificates, hence --kubelet-insecure-tls
helm upgrade --install metrics-server metrics-server/metrics-server -n kube-system --set args={--kubelet-insecure-tls}
helm upgrade --install prom prometheus-community/kube-prometheus-stack -n monitoring --create-namespace \
  --set grafana.enabled=false --set alertmanager.enabled=false
helm upgrade --install keda kedacore/keda -n keda --create-namespace

kubectl apply -f k8s/deployment.yaml -f k8s/service.yaml -f k8s/monitoring/servicemonitor.yaml
kubectl rollout status deployment/ml-inference --timeout=300s
kubectl -n monitoring rollout status statefulset/prometheus-prom-kube-prometheus-stack-prometheus --timeout=600s || true

kind get kubeconfig --name "$CLUSTER" | sed "s#https://0.0.0.0:6443#https://$HOST_IP:6443#" > kubeconfig-autoscale.yaml
echo
echo "Cluster ready: $(kubectl get nodes --no-headers | wc -l) nodes."
echo "On the load-generator machine:  export KUBECONFIG=\$PWD/kubeconfig-autoscale.yaml  URL=http://$HOST_IP:30080"
echo "Then install the adapter for scaler B after calibration (see EXPERIMENTS_V2.md)."
