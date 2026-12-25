#!/usr/bin/env bash
# Leave-it-alone mode. ONE command:  bash scripts/autopilot_v4.sh
#   * keeps the laptop awake (even with the lid closed)
#   * every 30 min: analyses and pushes the results to GitHub (merging with GitHub first, so the push is not rejected)
#   * restarts the experiment if it stopped before finishing (up to 3 times)
#   * when the ingress block has 10 runs per scaler, it stops the experiment (the 2C block is not needed), cleans the cluster,
#     analyses and pushes the final results
# Log: results/logs/autopilot_v4.log
source "$(dirname "$0")/lib_v4.sh"
LOGA=results/logs/autopilot_v4.log
if [ "${1:-}" != run ]; then
  if [ -f results/.autopilot.pid ] && kill -0 "$(cat results/.autopilot.pid)" 2>/dev/null; then say "autopilot is already running (log: $LOGA)"; tail -n 5 "$LOGA"; exit 0; fi
  nohup setsid bash "$0" run >/dev/null 2>&1 &
  echo $! > results/.autopilot.pid
  ok "autopilot started (pid $!). You can close the window and leave. Keep the laptop plugged in, switched on and online."
  exit 0
fi
log() { echo "[$(date '+%F %T')] $*" >> "$LOGA"; }
systemd-inhibit --what=handle-lid-switch:sleep:idle --who=v4 --why="experiment running" sleep 5d &
INH=$!
trap 'kill $INH 2>/dev/null' EXIT
i3_done() { local s; for s in cpu-hpa keda keda-ingress; do [ "$(v4_count exp9_v4_ingress_amp3C $s)" -ge "$RUNS_FULL" ] || return 1; done; return 0; }
push_all() { bash scripts/push_safe_v4.sh >> "$LOGA" 2>&1; }
restarts=0; tick=0
log "autopilot started; blocks: $BLOCKS, runs per case: $RUNS_FULL"
push_all
while true; do
  sleep 600; tick=$((tick + 1))
  if i3_done; then
    log "ingress block complete (10 runs per scaler): stopping the experiment (2C block not needed)"
    pkill -f "run_v4_all.sh|run_experiment.sh|test_scaler_runs|openloop.py|signal_logger_v4|push_progress_v4|watch_v4.sh|start_v4.sh" 2>/dev/null; sleep 5
    kubectl delete hpa ml-inference-cpu --ignore-not-found >> "$LOGA" 2>&1
    kubectl delete scaledobject ml-inference-keda ml-inference-keda-cpu ml-inference-keda-ingress --ignore-not-found >> "$LOGA" 2>&1
    kubectl scale deployment ml-inference --replicas=1 >> "$LOGA" 2>&1
    push_all; touch results/.state/v4_autopilot_finished; log "FINISHED. Final results pushed."; break
  fi
  if ! v4_alive && [ $restarts -lt 3 ]; then
    restarts=$((restarts + 1)); log "experiment is not running: restart $restarts of 3"
    ( BLOCKS="d3 i3" nohup setsid bash scripts/start_v4.sh full >/dev/null 2>&1 & )
    sleep 120
  fi
  [ $((tick % 3)) -eq 0 ] && push_all
done
