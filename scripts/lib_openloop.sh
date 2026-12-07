#!/usr/bin/env bash
# Helpers for the open-loop experiment (sourced by the other open-loop scripts).
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
OL_EXPECTED="${OL_EXPECTED_RUNS:-20}"        # 2 amplitudes x 2 scalers x 5 runs
OL_LOG=results/openloop.log
ol_alive() { [ -f results/.openloop.pid ] && kill -0 "$(cat results/.openloop.pid)" 2>/dev/null; }
ol_count() { ls results/exp5_openloop_amp${1}C/$2/bursty/run*/summary.json 2>/dev/null | wc -l; }
ol_snapshot() {
  local total=0 line A s n left g age newest
  echo "  experiment : $(ol_alive && echo RUNNING || echo 'NOT running')"
  for A in 4 6; do
    line="  open-loop ${A}C:"
    for s in cpu-hpa keda; do n=$(ol_count $A $s); total=$((total + n)); line="$line $s $n/5 "; done
    echo "$line"
  done
  left=$((OL_EXPECTED - total)); [ $left -lt 0 ] && left=0
  echo "  progress   : $total of $OL_EXPECTED runs finished | about $((left * 24 / 60)) h $((left * 24 % 60)) min left"
  echo "  doing now  : $(grep -E '^(===== amplitude|=== warm-up|=== [0-9]{4}-)' $OL_LOG 2>/dev/null | tail -n1)"
  g=$(ls -t results/exp5_openloop_amp*/*/bursty/run*/platform_gate.json 2>/dev/null | head -1)
  if [ -n "$g" ]; then python - "$g" <<'PY'
import json, sys
a = json.load(open(sys.argv[1]))["attempts"][-1]
print(f"  machine    : speed check {a['ratio']:.2f}x the reference ({'OK' if a['ok'] else 'OUT OF RANGE'})")
PY
  fi
  g=$(ls -t results/exp5_openloop_amp*/*/bursty/run*/openloop_stats.json 2>/dev/null | head -1)
  if [ -n "$g" ]; then python - "$g" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
print(f"  generator  : last run sent {d['sent']} of {d['planned']} planned requests, {d['dropped']} dropped, schedule lag p99 {d['lag_ms_p99']:.1f} ms, max in flight {d['max_inflight']}")
PY
  fi
  newest=$(find results/exp5_openloop_amp* -type f -printf '%T@\n' 2>/dev/null | sort -n | tail -1)
  if [ -n "$newest" ] && ol_alive; then
    age=$(( $(date +%s) - ${newest%.*} )); [ $age -gt 2700 ] && warn "no new data for $((age / 60)) min - the run may be stuck (see: tail -n 30 $OL_LOG)"
  fi
  echo "  load/temp  : load average $(cut -d' ' -f1-3 /proc/loadavg), free memory $(free -m | awk '/Mem:/{print $7}') MB $(sensors 2>/dev/null | grep -m1 -E 'Package id 0|Tctl|Core 0' | sed 's/  */ /g')"
  for f in results/exp5_openloop_amp*/GATE_FAILED; do [ -f "$f" ] && warn "gate stopped a run: $(head -1 "$f")"; done
  for f in results/exp5_openloop_amp*/failures.log; do [ -f "$f" ] && warn "failed runs: $(tr '\n' ';' < "$f")"; done
}
