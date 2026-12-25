#!/usr/bin/env bash
# Prints the status every 5 minutes until the v4 runs finish, then analyses and pushes the results.
source "$(dirname "$0")/lib_v4.sh"
trap 'echo; say "stopped watching. The experiment keeps running in the background. Watch again: bash scripts/watch_v4.sh"; exit 0' INT
BASE=$(grep -c "V4 ALL DONE" $V4_LOG 2>/dev/null); BASE=${BASE:-0}
while true; do
  banner "HEARTBEAT (v4 experiment)"
  v4_snapshot
  if [ "$(grep -c 'V4 ALL DONE' $V4_LOG 2>/dev/null)" -gt "$BASE" ]; then
    banner "THE v4 EXPERIMENT FINISHED"; bash scripts/finish_v4.sh; exit 0
  fi
  if ! v4_alive; then
    banner "THE EXPERIMENT HAS STOPPED BEFORE FINISHING"
    for f in results/exp[89]_v4_*/GATE_FAILED; do [ -f "$f" ] && { echo "Reason: the machine left its calibrated state:"; sed 's/^/   /' "$f"
      echo "FIX: plug in the charger, sudo cpupower frequency-set -g performance, close other programs, let it cool 15 min, then: bash scripts/start_v4.sh full"; }; done
    echo "Last lines of the log:"; tail -n 15 $V4_LOG | sed 's/^/   /'
    echo "Finished runs are kept; 'bash scripts/start_v4.sh full' continues. If the cause is unclear, send these lines to the assistant."
    exit 1
  fi
  sleep "$HB"
done
