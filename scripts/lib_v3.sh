#!/usr/bin/env bash
# Helpers for the v3 experiment (sourced by the other v3 scripts).
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
V3_LOG=results/v3.log
[ -f results/.v3_config ] && source results/.v3_config
STAGES="${STAGES:-closed open}"; RUNS_CLOSED="${RUNS_CLOSED:-10}"; RUNS_OPEN="${RUNS_OPEN:-5}"; AMPS="${AMPS:-2 4}"; OPEN_AMPS="${OPEN_AMPS:-$AMPS}"
v3_alive() { [ -f results/.v3.pid ] && kill -0 "$(cat results/.v3.pid)" 2>/dev/null; }
v3_count() { ls results/$1${2}C/$3/bursty/run*/summary.json 2>/dev/null | wc -l; }   # prefix amp scaler
v3_expected() {
  local n=0 na; na=$(echo $AMPS | wc -w)
  [[ " $STAGES " == *" closed "* ]] && n=$((n + na * 3 * RUNS_CLOSED))
  [[ " $STAGES " == *" open "* ]] && n=$((n + $(echo $OPEN_AMPS | wc -w) * 3 * RUNS_OPEN))
  echo $n
}
v3_snapshot() {
  local total=0 line A s n left g age newest stage pre
  echo "  experiment : $(v3_alive && echo RUNNING || echo 'NOT running')"
  for stage in closed open; do
    [[ " $STAGES " == *" $stage "* ]] || continue
    pre=exp6_v3_closed_amp; runs=$RUNS_CLOSED; [ "$stage" = open ] && { pre=exp7_v3_open_amp; runs=$RUNS_OPEN; }
    amps_here="$AMPS"; [ "$stage" = open ] && amps_here="$OPEN_AMPS"
    for A in $amps_here; do
      line="  $stage ${A}C:"
      for s in cpu-hpa keda keda-cpu; do n=$(v3_count $pre $A $s); total=$((total + n)); line="$line $s $n/$runs "; done
      echo "$line"
    done
  done
  left=$(( $(v3_expected) - total )); [ $left -lt 0 ] && left=0
  echo "  progress   : $total of $(v3_expected) runs finished | about $((left * 24 / 60)) h $((left * 24 % 60)) min left"
  echo "  doing now  : $(grep -E '^(===== |=== warm-up|=== [0-9]{4}-)' $V3_LOG 2>/dev/null | tail -n1)"
  g=$(ls -t results/exp[67]_v3_*/*/bursty/run*/platform_gate.json 2>/dev/null | head -1)
  if [ -n "$g" ]; then python - "$g" <<'PY'
import json, sys
a = json.load(open(sys.argv[1]))["attempts"][-1]
print(f"  machine    : speed check {a['ratio']:.2f}x the reference ({'OK' if a['ok'] else 'OUT OF RANGE'})")
PY
  fi
  python - <<'PY'
import glob, json, os
fs = sorted(glob.glob("results/exp[67]_v3_*/*/bursty/run*/summary.json"), key=os.path.getmtime)[-3:]
for f in fs:
    d = json.load(open(f)); sh = 100 * d.get("failures", 0) / max(d.get("requests", 1), 1)
    name = f.split("/")[1].replace("exp6_v3_closed_amp", "closed ").replace("exp7_v3_open_amp", "open ")
    print(f"  last runs  : {name} {f.split('/')[-2]}: failed {sh:.1f}%, SLO-violating {100*d.get('slo_violation_rate',0):.1f}%, peak replicas {d.get('peak_replicas')}" + ("   <-- MANY FAILURES: send this to the assistant" if sh > 5 else ""))
PY
  newest=$(find results/exp6_v3_* results/exp7_v3_* -type f -printf '%T@\n' 2>/dev/null | sort -n | tail -1)
  if [ -n "$newest" ] && v3_alive; then
    age=$(( $(date +%s) - ${newest%.*} )); [ $age -gt 2700 ] && warn "no new data for $((age / 60)) min - the run may be stuck (see: tail -n 30 $V3_LOG)"
  fi
  echo "  load/temp  : load average $(cut -d' ' -f1-3 /proc/loadavg), free memory $(free -m | awk '/Mem:/{print $7}') MB $(sensors 2>/dev/null | grep -m1 -E 'Package id 0|Tctl|Core 0' | sed 's/  */ /g')"
  for f in results/exp[67]_v3_*/GATE_FAILED; do [ -f "$f" ] && warn "gate stopped a run: $(head -1 "$f")"; done
  for f in results/exp[67]_v3_*/failures.log; do [ -f "$f" ] && warn "failed runs: $(tr '\n' ';' < "$f")"; done
}
