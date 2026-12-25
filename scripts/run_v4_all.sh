#!/usr/bin/env bash
# The v4 runs (started by start_v4.sh):  bash scripts/run_v4_all.sh full | pilot
# Per block: first one DISCARDED warm-up run (same amplitude, full bursty profile) for every scaler, in random order; then
# RUNS_FULL measured runs per scaler, scaler order random in every repetition (written to results/<experiment>/order.log).
source "$(dirname "$0")/lib_v4.sh"
MODE="${1:-full}"
get_url; NODEPORT_URL="$URL"
[ -f results/v4/ingress_url.txt ] && INGRESS_URL="$(cat results/v4/ingress_url.txt)"
export BURST_LEAD_S=120 BURST_SPIKES=2 BURST_GAP_S=180 BURST_TAIL_S=180 SPIKE_SECONDS=180 MULT_BURSTY_BASE=0.25
export LOADS_OVERRIDE=bursty LOADGEN=openloop OPENLOOP_MAX_INFLIGHT=3000 GATE_URL="$NODEPORT_URL"
python scripts/signal_logger_v4.py --parent $$ >/dev/null 2>&1 &   # both request-rate signals, every 5 s, for the whole run

run_block() {   # block runs
  local b="$1" runs="$2" exp amp arms url s attempt=0 n code
  exp=$(block_exp $b); amp=$(block_amp $b); arms=$(block_arms $b)
  if block_ingress $b; then url="${INGRESS_URL:?run the pilot stage first (ingress address missing)}"; else url="$NODEPORT_URL"; fi
  export SCALERS="$arms" MULT_BURSTY_SPIKE=$amp URL="$url"
  if [ "$MODE" != pilot ]; then
    for s in $(python3 -c 'import random, sys; a = sys.argv[2:]; random.Random(sys.argv[1]).shuffle(a); print(" ".join(a))' "warmup-$exp" $arms); do
      if ls results/warmup_v4_$exp/$s/bursty/run1/summary.json >/dev/null 2>&1; then echo "=== warm-up $exp: $s already done"; continue; fi
      echo "=== warm-up $exp: $s (discarded) $(date)"
      ensure_prometheus || echo "WARNING: Prometheus not reachable yet"
      EXPERIMENT=warmup_v4_$exp SCALER=$s RUNS=1 pytest "tests/test_scaler_runs.py::test_run[bursty-run1]" -v -s || echo "warm-up failed for $s (continuing)"
    done
  fi
  while true; do
    echo "===== $exp: $b, amplitude ${amp}C, arms [$arms], attempt $((attempt + 1)) ($(date))"
    ensure_prometheus || echo "WARNING: Prometheus not reachable yet"
    EXPERIMENT=$exp RUNS=$runs SKIP_WARMUP=1 bash scripts/run_experiment.sh exp3
    code=$?
    n=$(ls results/$exp/*/bursty/run*/summary.json 2>/dev/null | wc -l)
    [ "$n" -ge $(( $(echo $arms | wc -w) * runs )) ] && { echo "$exp complete ($n runs)"; return 0; }
    attempt=$((attempt + 1))
    if [ $attempt -ge 3 ]; then
      echo "GIVING UP on $exp after 3 attempts ($n runs done, last exit code $code). Fix the cause, then: bash scripts/start_v4.sh full"
      exit 1
    fi
    echo "$exp incomplete ($n runs, exit code $code). Waiting 10 minutes, then retrying ($attempt of 3)..."; sleep 600
  done
}
if [ "$MODE" = pilot ]; then run_block pilot "$RUNS_PILOT"; echo "PILOT DONE ($(date))"; exit 0; fi
for b in $BLOCKS; do run_block $b "$RUNS_FULL"; done
echo "V4 ALL DONE ($(date))"
