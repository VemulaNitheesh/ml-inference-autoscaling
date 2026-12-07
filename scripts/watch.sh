#!/usr/bin/env bash
# Prints the experiment status every 5 minutes until it finishes (or stops), then analyses and pushes the results.
#   bash scripts/watch.sh      (Ctrl+C only stops the watching, not the experiment)
source "$(dirname "$0")/lib.sh"
trap 'echo; say "stopped watching. The experiment keeps running in the background. Watch again: bash scripts/watch.sh"; exit 0' INT
BASE=$(grep -c "ALL DONE" results/overnight.log 2>/dev/null); BASE=${BASE:-0}
while true; do
  banner "HEARTBEAT"
  snapshot
  if [ "$(grep -c "ALL DONE" results/overnight.log 2>/dev/null)" -gt "$BASE" ]; then
    banner "THE EXPERIMENT FINISHED"
    if [ "${AUTO_FINISH:-1}" = 1 ]; then bash scripts/finish.sh; else say "next: bash scripts/finish.sh"; fi
    exit 0
  fi
  if ! alive; then
    banner "THE EXPERIMENT HAS STOPPED BEFORE FINISHING"
    for f in results/exp4_amp*/GATE_FAILED; do [ -f "$f" ] && { echo "Reason: the machine left its calibrated state:"; sed 's/^/   /' "$f"
      echo "FIX: plug in the charger, sudo cpupower frequency-set -g performance, close other programs, let it cool 15 min, then: bash scripts/start_all.sh"; }; done
    echo "Last lines of the log:"; tail -n 15 results/overnight.log | sed 's/^/   /'
    echo "If the cause is unclear, send these lines and the output of 'bash scripts/doctor.sh' to the assistant."
    exit 1
  fi
  sleep "$HB"
done
