#!/usr/bin/env bash
# The v3 experiment (started by start_v3.sh). Bursty spikes of $AMPS x C (baseline 0.25 C); three arms interleaved:
# CPU HPA, KEDA on request rate, KEDA on CPU. Stage "closed": Locust users, 10 runs per case. Stage "open": fixed request
# rate, 5 runs per case. Retries an amplitude up to 3 times if runs are missing.
source "$(dirname "$0")/lib.sh"
[ -f results/.v3_config ] && source results/.v3_config
STAGES="${STAGES:-closed open}"; RUNS_CLOSED="${RUNS_CLOSED:-10}"; RUNS_OPEN="${RUNS_OPEN:-5}"; AMPS="${AMPS:-2 4}"; OPEN_AMPS="${OPEN_AMPS:-$AMPS}"
get_url
export BURST_LEAD_S=120 BURST_SPIKES=2 BURST_GAP_S=180 BURST_TAIL_S=180 SPIKE_SECONDS=180 MULT_BURSTY_BASE=0.25
export SCALERS="cpu-hpa keda keda-cpu" LOADS_OVERRIDE=bursty

run_stage() {   # name prefix runs loadgen amplitudes
  local name="$1" prefix="$2" runs="$3" gen="$4" amps="$5" A attempt n code
  for A in $amps; do
    attempt=0
    while true; do
      echo "===== $name amplitude ${A}C, attempt $((attempt + 1)) ($(date))"
      ensure_prometheus || echo "WARNING: Prometheus not reachable yet"
      LOADGEN=$gen OPENLOOP_MAX_INFLIGHT=3000 MULT_BURSTY_SPIKE=$A EXPERIMENT=${prefix}${A}C RUNS=$runs bash scripts/run_experiment.sh exp3
      code=$?
      n=$(ls results/${prefix}${A}C/*/bursty/run*/summary.json 2>/dev/null | wc -l)
      [ "$n" -ge $((3 * runs)) ] && { echo "$name amplitude ${A}C complete ($n runs)"; break; }
      attempt=$((attempt + 1))
      if [ $attempt -ge 3 ]; then
        echo "GIVING UP on $name amplitude ${A}C after 3 attempts ($n of $((3 * runs)) runs done, last exit code $code)."
        echo "Most likely the machine is not in its calibrated state. Fix it, then run: bash scripts/start_v3.sh"
        exit 1
      fi
      echo "$name amplitude ${A}C incomplete ($n of $((3 * runs)) runs, exit code $code). Waiting 10 minutes, then retrying ($attempt of 3)..."
      sleep 600
    done
    export SKIP_WARMUP=1
  done
}
[[ " $STAGES " == *" closed "* ]] && run_stage "closed-loop" exp6_v3_closed_amp "$RUNS_CLOSED" locust "$AMPS"
[[ " $STAGES " == *" open "* ]] && run_stage "open-loop" exp7_v3_open_amp "$RUNS_OPEN" openloop "$OPEN_AMPS"
echo "ALL DONE ($(date))"
