# Experiments v2: calibrated targets, controlled loads, statistics

This update answers the review of the first paper version. Everything below is automated; the
commands are in section 3.

## 1. What changed and why

| # | Review comment | What changed in the code | What you still have to run |
|---|---|---|---|
| 1 | Targets not calibrated to the SLO | `tests/calibrate_c.py` measures, for one pod at its SLO capacity C, the CPU (% of request) **and** the in-flight gauge. `scripts/derive_targets.py` sets **both** targets to `TARGET_FRACTION` (0.8) of those values and renders all manifests. The harness refuses to run if a live scaler does not match `results/targets.json`. Both in-flight scalers use the same smoothed query (`avg_over_time[15s]`). | calibration, derive, run |
| 2 | Loads too light, spikes too short, too few runs | Loads are multiples of C: normal 2C, bursty 0.5C -> **6C for 180 s**, heavy ramp to **8C**. `RUNS` defaults to **10**. `maxReplicas` is 10. `scripts/analyze_stats.py`: Kruskal-Wallis, Mann-Whitney with Holm correction, Vargha-Delaney A12, bootstrap CIs, cluster-bootstrap CIs for pooled percentiles. | `run_experiment.sh exp3` |
| 3 | Environment | The harness runs on any machine with a kubeconfig and `URL`, so Locust can run on a **separate machine**. `scripts/setup_kind_cluster.sh` builds a multi-node cluster. `scripts/capture_environment.py` records hardware and versions of both sides and warns if they share a host. `run_experiment.sh noise` measures the platform's run-to-run noise with fixed replicas. | cluster, noise run |
| 4 | Experiment 1 incomplete | `run_experiment.sh exp1` runs the saturation experiment with **all three scalers, interleaved** (shuffled order per block), with the same calibrated targets. | `run_experiment.sh exp1` |
| 5 | Table III vs text | One definition: scale-up response = time from spike onset to the first rise of the HPA **desired** replicas, counted only if it happens **before the next spike**. The old code searched without an upper bound and credited one scale-up to several spikes. `scripts/resummarize.py` recomputes old runs. Per-spike outcomes are stored in `scale_response_steps`. | `resummarize.py` (offline) |
| 6 | Synthetic workload | Describe it as a synthetic CPU-bound inference workload (title/abstract of the paper). The Deployment manifest now contains the workload settings that had been applied by hand. | - |
| 7 | Related work | Done in the paper (32 verified references). | - |
| 8 | Unexplained observations | `scripts/investigate_anomalies.py` reproduces the three diagnoses (below). Run-level `cpu_ms_per_request` is now in every summary and drives a contention flag. `preStop` + 60 s grace period added to the Deployment, `Connection` timeouts added to Locust. | check `anomalies.csv` |

### Findings from the existing data (reproducible with `investigate_anomalies.py`)
* **KEDA normal run 1 (9,351 requests vs ~16,000):** it consumed 28.8 CPU-ms per request versus 13.8-15.9 in the
  other five runs of that experiment: the same work took twice the CPU time, i.e. the host was slower or contended
  during that run. It is not a scaler effect.
* **53 failed requests (KEDA bursty):** all 53 fall within [-6 s, +2 s] of a pod leaving the Ready set. CPU HPA had
  none because it never removed a pod while load was running. Cause: new connections still routed to a terminating
  pod (no preStop / connection draining). Remedy: `preStop: sleep 10` and `terminationGracePeriodSeconds: 60`.
* **In-flight above the number of users:** the server-side gauge is a sum of per-pod samples taken at different
  instants. Against the exact client-side count (from the request log) the gauge averages 0.86-1.03x under saturation,
  with large single-sample excursions: sampling noise, not double counting. At the light loads of Experiment 2 the gauge
  showed only ~0.4x of the client-side outstanding requests, i.e. part of the backlog is not yet visible to the
  application, which makes calibrating the target against the gauge itself (not Little's law) essential.
* **Why targets of 5 and 50% were wrong:** at C = 4 req/s one pod showed a gauge of ~0.38 and CPU of ~42% of its
  request. The in-flight target of 5 was ~13x too high; during the heavy hold the gauge fell from ~5 per pod at one
  replica to ~0.2-0.5 at two, so a target of 5 made every scale-up cancel itself (the scale-in during the hold).

## 2. Machines

* **Cluster machine (A):** Docker, kind, kubectl, helm. At least 8 cores / 16 GB are recommended for 3 workers plus
  Prometheus and KEDA. kind nodes share the host's CPUs: this is a multi-node scheduling/network setup, not isolated
  hardware (say so in the paper, or use k3s on three real machines).
* **Load-generator machine (B):** Python 3.10+, kubectl, helm, network access to A (API 6443, NodePort 30080).
  Use `performance` CPU governor and close other applications. If you cannot use a second machine, run everything on A:
  the harness then prints a warning and `environment.json` records `load_generator_shares_host_with_cluster: true`.

## 3. Commands

```bash
# ---------- machine A (cluster) ----------
cd ~/ml-inference-autoscaling
unzip -o ~/Downloads/ml-inference-autoscaling-v2.zip
HOST_IP=<A's LAN address> bash scripts/setup_kind_cluster.sh      # builds the cluster, ~10-15 min
scp kubeconfig-autoscale.yaml <user>@<B>:~/

# ---------- machine B (load generator) ----------
git clone https://github.com/VemulaNitheesh/ml-inference-autoscaling && cd ml-inference-autoscaling   # then unzip the v2 zip on top
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements-experiments.txt
export KUBECONFIG=~/kubeconfig-autoscale.yaml  URL=http://<A's LAN address>:30080
kubectl get nodes                                  # expect 4 nodes
export ENV_NOTE="load generator on separate machine; kind 1+3 nodes"

kubectl -n monitoring port-forward svc/prom-kube-prometheus-stack-prometheus 9090:9090 &
python tests/calibrate_c.py                        # ~40 min: writes results/calibration.json
python scripts/derive_targets.py                   # prints the derived targets, writes k8s/generated/ and results/targets.json

helm repo add prometheus-community https://prometheus-community.github.io/helm-charts && helm repo update
helm upgrade --install prometheus-adapter prometheus-community/prometheus-adapter -n monitoring \
     -f k8s/generated/prometheus-adapter-values.yaml
kubectl get --raw "/apis/custom.metrics.k8s.io/v1beta1/namespaces/default/pods/*/inference_requests_in_flight" | head -c 300
kubectl top pods                                   # must still work

# quick pilot of the riskiest scaler (~8 min) before the long runs
SCALER=hpa-inflight EXPERIMENT=pilot NORMAL_SECONDS=120 RUNS=1 pytest tests/test_scaler_runs.py -v -s -k normal-run1

screen -S exp
bash scripts/run_experiment.sh noise               # ~2 h   platform noise floor (fixed replicas)
bash scripts/run_experiment.sh exp3                # ~30 h  main experiment, resumable (re-run the same command)
bash scripts/run_experiment.sh exp1                # ~8 h   saturation experiment, 3 scalers, interleaved

# offline, any time
python scripts/resummarize.py --root results/exp2_controlled     # old runs with the corrected definitions
python scripts/resummarize.py --root results/runs
python scripts/investigate_anomalies.py --root results/exp3_calibrated
python scripts/analyze_stats.py --root results/exp3_calibrated

git add -f results && git commit -m "Experiment results v2" && git push
```

Useful variants: `RUNS=5 bash scripts/run_experiment.sh exp3` (shorter), `SCALERS="cpu-hpa keda" ...` (skip scaler B),
`TARGET_FRACTION=0.7 python scripts/derive_targets.py` (different headroom), `MULT_HEAVY=6 ...` (different load).
Re-running `derive_targets.py` after changing a target requires restarting the experiment (the harness checks targets).

## 4. Obsolete files
`k8s/scalers/hpa-cpu.yaml`, `k8s/scalers/hpa-inflight.yaml`, `k8s/scaledobject-keda.yaml` and
`k8s/monitoring/prometheus-adapter-values.yaml` (hard-coded targets 50% / 5) are superseded by `k8s/templates/` and
`k8s/generated/`. Remove them with `git rm` once the new runs are done; the old results were produced with them.

## 5. Limits that remain
Synthetic CPU-bound workload; kind nodes share host CPUs; closed-loop clients (users send ~1 req/s but wait for the
reply); the gauge undercounts requests queued before the handler; timings are accurate to a few seconds.
