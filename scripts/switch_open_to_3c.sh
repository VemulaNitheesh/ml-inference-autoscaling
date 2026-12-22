#!/usr/bin/env bash
# Changes the open-loop stage from 2C and 4C to 2C and 3C, while the v3 experiment is already running.
#   bash scripts/switch_open_to_3c.sh
# What it does: stops the running experiment (at most the run in progress, about 24 min, is lost; finished runs are kept),
# then starts it again with OPEN_AMPS="2 3". The restart skips every finished step and run, measures how many replicas 3C needs
# (about 20 min), and continues with the closed-loop runs, then the open-loop runs at 2C and 3C.
source "$(dirname "$0")/lib_v3.sh"
banner "SWITCH: open-loop stage 2C+4C -> 2C+3C"
if v3_alive; then
  pid=$(cat results/.v3.pid); pg=$(ps -o pgid= -p "$pid" | tr -d ' ')
  say "stopping the running experiment (pid $pid)"
  kill -TERM -- -"$pg" 2>/dev/null || kill -TERM "$pid" 2>/dev/null
  for _ in $(seq 1 30); do v3_alive || break; sleep 2; done
  v3_alive && { kill -KILL -- -"$pg" 2>/dev/null; sleep 2; }
  v3_alive && die "could not stop the experiment: run  kill -9 $pid  and try again"
  pkill -f "tests/test_scaler_runs.py|locust|scripts/run_experiment.sh|load/openloop.py" 2>/dev/null; sleep 3
fi
ok "stopped. Finished runs are kept."
export OPEN_AMPS="2 3"
exec bash scripts/start_v3.sh
