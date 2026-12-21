#!/usr/bin/env bash
# Prints the status every 5 minutes until the v3 experiment finishes, then analyses and pushes the results.
source "$(dirname "$0")/lib_v3.sh"
trap 'echo; say "stopped watching. The experiment keeps running in the background. Watch again: bash scripts/watch_v3.sh"; exit 0' INT
BASE=$(grep -c "ALL DONE" $V3_LOG 2>/dev/null); BASE=${BASE:-0}
[ -n "${V3_BASE:-}" ] && BASE=$V3_BASE
while true; do
  banner "HEARTBEAT (v3 experiment)"
  v3_snapshot
  if [ "$(grep -c 'ALL DONE' $V3_LOG 2>/dev/null)" -gt "$BASE" ]; then
    banner "THE v3 EXPERIMENT FINISHED"
    if [ "${AUTO_FINISH:-1}" = 1 ]; then bash scripts/finish_v3.sh; else say "next: bash scripts/finish_v3.sh"; fi
    exit 0
  fi
  if ! v3_alive; then
    banner "THE EXPERIMENT HAS STOPPED BEFORE FINISHING"
    for f in results/exp[67]_v3_*/GATE_FAILED; do [ -f "$f" ] && { echo "Reason: the machine left its calibrated state:"; sed 's/^/   /' "$f"
      echo "FIX: plug in the charger, sudo cpupower frequency-set -g performance, close other programs, let it cool 15 min, then: bash scripts/start_v3.sh"; }; done
    echo "Last lines of the log:"; tail -n 15 $V3_LOG | sed 's/^/   /'
    echo "Finished runs are kept; running 'bash scripts/start_v3.sh' again continues. If the cause is unclear, send these lines to the assistant."
    echo "To analyse what is finished so far: bash scripts/finish_v3.sh"
    exit 1
  fi
  sleep "$HB"
done
