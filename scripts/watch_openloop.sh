#!/usr/bin/env bash
# Prints the open-loop experiment status every 5 minutes until it finishes, then analyses and pushes the results.
source "$(dirname "$0")/lib_openloop.sh"
trap 'echo; say "stopped watching. The experiment keeps running in the background. Watch again: bash scripts/watch_openloop.sh"; exit 0' INT
BASE=$(grep -c "ALL DONE" $OL_LOG 2>/dev/null); BASE=${BASE:-0}
[ -n "${OL_BASE:-}" ] && BASE=$OL_BASE
while true; do
  banner "HEARTBEAT (open-loop experiment)"
  ol_snapshot
  if [ "$(grep -c 'ALL DONE' $OL_LOG 2>/dev/null)" -gt "$BASE" ]; then
    banner "THE OPEN-LOOP EXPERIMENT FINISHED"
    if [ "${AUTO_FINISH:-1}" = 1 ]; then bash scripts/finish_openloop.sh; else say "next: bash scripts/finish_openloop.sh"; fi
    exit 0
  fi
  if ! ol_alive; then
    banner "THE EXPERIMENT HAS STOPPED BEFORE FINISHING"
    for f in results/exp5_openloop_amp*/GATE_FAILED; do [ -f "$f" ] && { echo "Reason: the machine left its calibrated state:"; sed 's/^/   /' "$f"
      echo "FIX: plug in the charger, sudo cpupower frequency-set -g performance, close other programs, let it cool 15 min, then: bash scripts/start_openloop.sh"; }; done
    echo "Last lines of the log:"; tail -n 15 $OL_LOG | sed 's/^/   /'
    echo "If the cause is unclear, send these lines and the output of 'bash scripts/doctor.sh' to the assistant."
    exit 1
  fi
  sleep "$HB"
done
