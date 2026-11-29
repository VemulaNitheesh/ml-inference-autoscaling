#!/usr/bin/env bash
# Runs the whole controlled experiment: 3 scalers x 3 loads x 3 runs, interleaved.
# Resumable: finished runs (with summary.json) are skipped on re-run.
#   bash scripts/run_experiment.sh
set -uo pipefail
cd "$(dirname "$0")/.."

export EXPERIMENT="${EXPERIMENT:-exp2_controlled}"
export PROM_URL="${PROM_URL:-http://localhost:9090}"
# Override to skip scaler B:  SCALERS="cpu-hpa keda" bash scripts/run_experiment.sh
read -ra SCALERS <<< "${SCALERS:-cpu-hpa hpa-inflight keda}"
mkdir -p "results/$EXPERIMENT"

if [ ! -f results/calibration.json ] && [ -z "${C_RPS:-}" ]; then
  echo "No calibration yet. Run: python tests/calibrate_c.py"; exit 1
fi

# Prometheus must be reachable for the in-flight metric.
if ! curl -sf "$PROM_URL/-/ready" >/dev/null 2>&1; then
  echo "Starting Prometheus port-forward on 9090 ..."
  kubectl -n monitoring port-forward svc/prom-kube-prometheus-stack-prometheus 9090:9090 >/tmp/prom-pf.log 2>&1 &
  PF=$!
  trap 'kill $PF 2>/dev/null' EXIT
  sleep 5
  curl -sf "$PROM_URL/-/ready" >/dev/null || { echo "Prometheus not reachable at $PROM_URL"; exit 1; }
fi

# Short warm-up per scaler (images, caches, controllers). Stored separately and not analysed.
if [ "${SKIP_WARMUP:-0}" != "1" ]; then
  for s in "${SCALERS[@]}"; do
    echo "=== warm-up: $s"
    EXPERIMENT=warmup NORMAL_SECONDS=120 SCALER=$s pytest tests/test_scaler_runs.py -v -s -k "normal-run1" \
      || echo "warm-up failed for $s (continuing)"
  done
fi

# Interleave: for every (run, load) the scaler order is shuffled (deterministically).
for run in 1 2 3; do
  for load in normal bursty heavy; do
    for s in $(printf "%s\n" "${SCALERS[@]}" | shuf --random-source=<(yes "$run-$load")); do
      echo "=== $(date '+%F %T')  $s  $load  run$run"
      SCALER=$s pytest tests/test_scaler_runs.py -v -s -k "${load}-run${run}" 2>&1 | tee -a "results/$EXPERIMENT/run.log" \
        || echo "FAILED $s $load run$run" >> "results/$EXPERIMENT/failures.log"
    done
  done
done

for s in "${SCALERS[@]}"; do
  SCALER=$s pytest tests/test_scaler_runs.py -v -s -k aggregate
done
python scripts/make_figures.py --root "results/$EXPERIMENT"
echo "Done. Results in results/$EXPERIMENT (failures, if any, in failures.log)"
