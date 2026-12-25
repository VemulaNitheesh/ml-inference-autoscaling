#!/usr/bin/env bash
# Helpers for the v4 experiment (sourced by the other v4 scripts).
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
V4_LOG=results/v4.log
mkdir -p results/v4 results/.state
[ -f results/.v4_config ] && source results/.v4_config
RUNS_FULL="${RUNS_FULL:-10}"; RUNS_PILOT="${RUNS_PILOT:-3}"; BLOCKS="${BLOCKS:-d3 i3 d2}"
# block -> experiment folder, amplitude, arms, load address
#   d3 : open loop 3C, load straight to the NodePort            (the case the reviewer questioned)
#   i3 : open loop 3C, load through the ingress; KEDA also with the counter in front of the pods
#   d2 : open loop 2C, load straight to the NodePort
block_exp()  { case "$1" in d3) echo exp8_v4_open_amp3C;; i3) echo exp9_v4_ingress_amp3C;; d2) echo exp8_v4_open_amp2C;; pilot) echo exp9_v4_pilot_amp3C;; esac; }
block_amp()  { case "$1" in d3|i3|pilot) echo 3;; d2) echo 2;; esac; }
block_arms() { case "$1" in d3|d2) echo "cpu-hpa keda keda-cpu";; i3) echo "cpu-hpa keda keda-ingress";; pilot) echo "keda-ingress";; esac; }
block_ingress() { case "$1" in i3|pilot) return 0;; *) return 1;; esac; }
v4_alive() { [ -f results/.v4.pid ] && kill -0 "$(cat results/.v4.pid)" 2>/dev/null; }
v4_count() { ls results/$1/$2/bursty/run*/summary.json 2>/dev/null | wc -l; }   # experiment scaler
v4_done_() { [ -f "results/.state/$1" ]; }
v4_mark()  { [ "${DRY_RUN:-0}" = 1 ] || touch "results/.state/$1"; }
v4_expected() { local n=0 b; for b in $BLOCKS; do n=$((n + $(echo $(block_arms $b) | wc -w) * RUNS_FULL)); done; echo $n; }
v4_snapshot() {
  local total=0 line b s n left g age newest exp
  echo "  experiment : $(v4_alive && echo RUNNING || echo 'NOT running')"
  for b in $BLOCKS; do
    exp=$(block_exp $b); line="  $exp:"
    for s in $(block_arms $b); do n=$(v4_count $exp $s); total=$((total + n)); line="$line $s $n/$RUNS_FULL "; done
    echo "$line"
  done
  left=$(( $(v4_expected) - total )); [ $left -lt 0 ] && left=0
  echo "  progress   : $total of $(v4_expected) runs finished | about $((left * 24 / 60)) h $((left * 24 % 60)) min left (warm-ups not counted)"
  echo "  doing now  : $(grep -E '^(===== |=== warm-up|=== [0-9]{4}-)' $V4_LOG 2>/dev/null | tail -n1)"
  g=$(ls -t results/exp[89]_v4_*/*/bursty/run*/platform_gate.json 2>/dev/null | head -1)
  if [ -n "$g" ]; then python - "$g" <<'PY'
import json, sys
a = json.load(open(sys.argv[1]))["attempts"][-1]
print(f"  machine    : speed check {a['ratio']:.2f}x the reference ({'OK' if a['ok'] else 'OUT OF RANGE'})")
PY
  fi
  python - <<'PY'
import glob, json, os
fs = sorted(glob.glob("results/exp[89]_v4_*/*/bursty/run*/summary.json"), key=os.path.getmtime)[-3:]
for f in fs:
    d = json.load(open(f)); sh = 100 * d.get("failures", 0) / max(d.get("requests", 1), 1)
    p = f.split("/")
    print(f"  last runs  : {p[1].replace('exp8_v4_open_', 'open ').replace('exp9_v4_ingress_', 'ingress ').replace('exp9_v4_pilot_', 'pilot ')} {p[2]} {p[-2]}: failed {sh:.1f}%, SLO-violating {100*d.get('slo_violation_rate',0):.1f}%, peak replicas {d.get('peak_replicas')}")
PY
  newest=$(find results/exp8_v4_* results/exp9_v4_* -type f -printf '%T@\n' 2>/dev/null | sort -n | tail -1)
  if [ -n "$newest" ] && v4_alive; then
    age=$(( $(date +%s) - ${newest%.*} )); [ $age -gt 2700 ] && warn "no new data for $((age / 60)) min - the run may be stuck (see: tail -n 30 $V4_LOG)"
  fi
  echo "  load/temp  : load average $(cut -d' ' -f1-3 /proc/loadavg), free memory $(free -m | awk '/Mem:/{print $7}') MB $(sensors 2>/dev/null | grep -m1 -E 'Package id 0|Tctl|Core 0' | sed 's/  */ /g')"
  for f in results/exp[89]_v4_*/GATE_FAILED; do [ -f "$f" ] && warn "gate stopped a run: $(head -1 "$f")"; done
  for f in results/exp[89]_v4_*/failures.log; do [ -f "$f" ] && warn "failed runs: $(tr '\n' ';' < "$f")"; done
}
