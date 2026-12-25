#!/usr/bin/env bash
# Run one complete experiment (resumable: finished runs with summary.json are skipped).
#
#   bash scripts/run_experiment.sh exp3     # controlled loads, 3 scalers x 3 loads x RUNS (default 10)
#   bash scripts/run_experiment.sh exp1     # saturation loads, 3 scalers x 2 loads x RUNS (default 5)
#   bash scripts/run_experiment.sh noise    # fixed replicas, measures the platform's run-to-run noise
#
# Environment: URL (service URL as seen from THIS machine), RUNS, SCALERS, PROM_URL, SKIP_WARMUP=1,
#              SKIP_CALIBRATION=1, ENV_NOTE (free text stored in environment.json).
set -uo pipefail
cd "$(dirname "$0")/.."

MODE="${1:-exp3}"
export PROM_URL="${PROM_URL:-http://localhost:9090}"
read -ra SCALERS <<< "${SCALERS:-cpu-hpa hpa-inflight keda}"

case "$MODE" in
  exp3)  export LOAD_MODEL=controlled EXPERIMENT="${EXPERIMENT:-exp3_calibrated}"; LOADS=(normal bursty heavy); export RUNS="${RUNS:-10}" ;;
  exp1)  export LOAD_MODEL=saturation EXPERIMENT="${EXPERIMENT:-exp1_saturation_v2}"; LOADS=(normal bursty); export RUNS="${RUNS:-5}" ;;
  noise) export LOAD_MODEL=controlled EXPERIMENT="${EXPERIMENT:-noise_floor}" STATIC_REPLICAS="${STATIC_REPLICAS:-3}"
         LOADS=(normal); SCALERS=(static); export RUNS="${RUNS:-10}"; export SKIP_WARMUP=1 ;;
  *) echo "usage: $0 exp3|exp1|noise"; exit 2 ;;
esac
[ -n "${LOADS_OVERRIDE:-}" ] && read -ra LOADS <<< "$LOADS_OVERRIDE"   # e.g. LOADS_OVERRIDE=bursty
mkdir -p "results/$EXPERIMENT"
rm -f "results/$EXPERIMENT/GATE_FAILED"

# --- Prometheus must be reachable (the in-flight gauge is read from it)
if ! curl -sf "$PROM_URL/-/ready" >/dev/null 2>&1; then
  echo "Starting Prometheus port-forward on 9090 ..."
  kubectl -n monitoring port-forward svc/prom-kube-prometheus-stack-prometheus 9090:9090 >/tmp/prom-pf.log 2>&1 &
  PF=$!; trap 'kill $PF 2>/dev/null' EXIT; sleep 5
  curl -sf "$PROM_URL/-/ready" >/dev/null || { echo "Prometheus not reachable at $PROM_URL"; exit 1; }
fi

# --- calibration and targets (once)
if [ "${SKIP_CALIBRATION:-0}" != "1" ] && [ ! -f results/calibration.json ]; then
  echo "=== calibration (about 40 min)"; python tests/calibrate_c.py || exit 1
fi
if [ "$MODE" != "noise" ] && [ ! -f results/targets.json ]; then python scripts/derive_targets.py || exit 1; fi
[ "$MODE" = "noise" ] && [ ! -f results/targets.json ] && python scripts/derive_targets.py >/dev/null 2>&1

python scripts/capture_environment.py "results/$EXPERIMENT/environment.json" >/dev/null 2>&1 || true

# --- short warm-up per scaler (separate folder, never analysed)
if [ "${SKIP_WARMUP:-0}" != "1" ]; then
  for s in "${SCALERS[@]}"; do
    echo "=== warm-up: $s"
    SKIP_GATE=1 EXPERIMENT=warmup NORMAL_SECONDS=120 SCALER=$s RUNS=1 pytest tests/test_scaler_runs.py -v -s -k "normal-run1" \
      || echo "warm-up failed for $s (continuing)"
  done
fi

# --- main loop: for every (run, load) block the scaler order is shuffled (deterministic) => interleaved
for run in $(seq 1 "$RUNS"); do
  for load in "${LOADS[@]}"; do
    ORDER=$(python3 -c 'import random, sys; a = sys.argv[2:]; random.Random(sys.argv[1]).shuffle(a); print(" ".join(a))' "$MODE-$run-$load-$EXPERIMENT" "${SCALERS[@]}")
    echo "run$run $load: $ORDER" >> "results/$EXPERIMENT/order.log"
    for s in $ORDER; do
      echo "=== $(date '+%F %T')  [$MODE] $s  $load  run$run/$RUNS"
      SCALER=$s pytest "tests/test_scaler_runs.py::test_run[${load}-run${run}]" -v -s 2>&1 | tee -a "results/$EXPERIMENT/run.log"
      [ "${PIPESTATUS[0]}" -eq 0 ] || echo "FAILED $s $load run$run" >> "results/$EXPERIMENT/failures.log"
      if [ -f "results/$EXPERIMENT/GATE_FAILED" ]; then
        echo; echo "STOPPED: the platform is no longer in its calibrated state."; cat "results/$EXPERIMENT/GATE_FAILED"
        echo "Fix the machine, then re-run the same command; finished runs are kept."; exit 3
      fi
    done
  done
done

# --- aggregate and analyse
for s in "${SCALERS[@]}"; do SCALER=$s pytest tests/test_scaler_runs.py -v -s -k aggregate; done
if [ "$MODE" = "noise" ]; then
  python - <<PY
import json, glob, statistics as st
runs = [json.load(open(f)) for f in sorted(glob.glob("results/$EXPERIMENT/static/normal/run*/summary.json"))]
print(f"\nNoise floor: {len(runs)} runs, fixed replicas, identical load")
for k in ("p50_ms", "p95_ms", "p99_ms", "throughput_rps", "cpu_ms_per_request"):
    v = [r[k] for r in runs if r.get(k) is not None]
    if len(v) > 1: print(f"  {k:20s} mean {st.fmean(v):9.1f}  sd {st.stdev(v):8.1f}  CV {100*st.stdev(v)/st.fmean(v):5.1f}%  range {min(v):.1f}-{max(v):.1f}")
PY
else
  python scripts/investigate_anomalies.py --root "results/$EXPERIMENT"
  python scripts/analyze_stats.py --root "results/$EXPERIMENT"
  python scripts/make_figures.py --root "results/$EXPERIMENT" 2>/dev/null || true
fi
echo "Done. Results in results/$EXPERIMENT (failures, if any, in failures.log)"
