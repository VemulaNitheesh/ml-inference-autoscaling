#!/usr/bin/env bash
# The open-loop experiment (started by start_openloop.sh): bursty spikes of 4C and 6C sent at a FIXED request rate,
# CPU HPA vs KEDA, 5 runs each. Retries an amplitude up to 3 times if runs are missing.
source "$(dirname "$0")/lib.sh"
get_url
export LOADGEN=openloop
export BURST_LEAD_S=120 BURST_SPIKES=2 BURST_GAP_S=180 BURST_TAIL_S=180 SPIKE_SECONDS=180
export SCALERS="cpu-hpa keda" LOADS_OVERRIDE=bursty RUNS="${RUNS:-5}"
for A in 4 6; do
  attempt=0
  while true; do
    echo "===== amplitude ${A}C open-loop, attempt $((attempt + 1)) ($(date))"
    ensure_prometheus || echo "WARNING: Prometheus not reachable yet"
    MULT_BURSTY_SPIKE=$A EXPERIMENT=exp5_openloop_amp${A}C bash scripts/run_experiment.sh exp3
    code=$?
    n=$(ls results/exp5_openloop_amp${A}C/*/bursty/run*/summary.json 2>/dev/null | wc -l)
    [ "$n" -ge $((2 * RUNS)) ] && { echo "amplitude ${A}C complete ($n runs)"; break; }
    attempt=$((attempt + 1))
    if [ $attempt -ge 3 ]; then
      echo "GIVING UP on amplitude ${A}C after 3 attempts ($n of $((2 * RUNS)) runs done, last exit code $code)."
      echo "Most likely the machine is not in its calibrated state. Fix it, then run: bash scripts/start_openloop.sh"
      exit 1
    fi
    echo "amplitude ${A}C incomplete ($n of $((2 * RUNS)) runs, exit code $code). Waiting 10 minutes, then retrying ($attempt of 3)..."
    sleep 600
  done
  export SKIP_WARMUP=1
done
echo "ALL DONE ($(date))"
