#!/usr/bin/env bash
# THE ONE COMMAND:   bash scripts/start_all.sh
# Checks and fixes the machine, closes unneeded apps, archives old results, calibrates, checks stability,
# starts the overnight experiment, then stays on screen and prints a heartbeat every 5 minutes until it is done,
# and finally analyses and pushes the results. Safe to re-run: finished steps are skipped and a running
# experiment is simply watched.
source "$(dirname "$0")/lib.sh"
exec > >(tee -a results/logs/start_all.log) 2>&1
DRY="${DRY_RUN:-0}"
done_() { [ -f "results/.state/$1" ]; }
mark()  { mkdir -p results/.state; touch "results/.state/$1"; }
rn()    { run_step "$@"; }

banner "STARTING. What will happen (about 12 hours in total, almost all unattended)"
cat <<'TXT'
   1. check the machine and cluster, and fix what can be fixed        (~5 min)
   2. close apps that slow the laptop (asks first)                    (~1 min)
   3. clean up old runs and reset the cluster                         (~2 min)
   4. calibrate one pod, check the machine is stable, measure cold start (~1 h 30 min)
   5. run the experiment: 30 runs in the background                    (~10 h)
   6. analyse the results and push them to GitHub                      (~5 min)
   You will see a status line every 5 minutes. Keep the laptop plugged in with the lid open.
TXT

# --- an experiment already running? then just watch it
if alive; then say "an experiment is already running: attaching the watcher"; exec bash scripts/watch.sh; fi

banner "STEP 1/6: checking everything"
if [ "$DRY" = 1 ]; then echo "  (dry run) bash scripts/doctor.sh"; else
  bash scripts/doctor.sh || die "fix the [FAIL] items above (the FIX line shows the command), then run this again"; fi
[ "$DRY" = 1 ] && export URL="${URL:-http://192.168.49.2:30080}"
get_url
say "service address: $URL"

banner "STEP 2/6: closing apps that slow the laptop"
close_apps

banner "STEP 3/6: cleaning up"
if [ "$DRY" != 1 ]; then
  stale=$(pgrep -f "tests/test_scaler_runs.py|locust|scripts/run_experiment.sh|scripts/run_all_amplitudes.sh" | grep -v "^$$\$" | tr '\n' ' ')
  if [ -n "$stale" ]; then warn "stopping leftover experiment processes from an earlier run: $stale"; kill -TERM $stale 2>/dev/null; sleep 3; fi
fi
if ! done_ calibrated; then
  for d in results/exp4_amp*C; do [ -d "$d" ] && { run_step "archive" mv "$d" "results/_old_attempt_$(date +%s)_$(basename "$d")"; say "archived earlier partial results: $d"; }; done
  [ -d results/exp3_calibrated ] && [ ! -d results/exp3_phase1_uncontrolled ] && { run_step "archive" mv results/exp3_calibrated results/exp3_phase1_uncontrolled; say "old runs saved as results/exp3_phase1_uncontrolled"; }
fi
run_step "reset" kubectl delete hpa ml-inference-cpu ml-inference-inflight --ignore-not-found
run_step "reset" kubectl delete scaledobject ml-inference-keda --ignore-not-found
run_step "reset" kubectl scale deployment ml-inference --replicas=1
run_step "reset" kubectl rollout status deployment/ml-inference --timeout=300s
[ "$DRY" = 1 ] || ensure_prometheus || die "Prometheus is not reachable. Run: kubectl -n monitoring get pods"
ok "cluster is clean: 1 replica, no autoscaler"

banner "STEP 4/6: calibration and stability (about 1 h 30 min). Output follows; a heartbeat prints every 5 min"
rn "hardware record" python scripts/capture_environment.py results/environment.json || warn "hardware record failed (continuing)"
if ! done_ calibrated; then
  say "calibrating one pod (about 40 min)"
  [ -f results/calibration.json ] && mv results/calibration.json "results/calibration_old_$(date +%s).json"
  rn "calibration" python tests/calibrate_c.py || die "calibration failed. Check Prometheus (curl localhost:9090/-/ready) and the pod (kubectl get pods), then run this again"
  rn "derive targets" python scripts/derive_targets.py || die "could not derive targets from results/calibration.json"
  mark calibrated
else say "calibration already done (skipping)"; fi
if ! done_ reference; then
  rn "reference speed" python scripts/platform_probe.py --set-reference || die "reference probe failed (does the service answer at $URL?)"
  mark reference
else say "reference speed already stored (skipping)"; fi
if ! done_ stable; then
  say "stability check (30 min): is the machine steady under load?"
  rn "stability check" python scripts/stability_check.py --minutes "${STABILITY_MIN:-30}" || {
    echo; echo "THE MACHINE IS NOT STABLE. Do these in order, then run this command again:"
    echo "  1. plug in the charger and set performance mode:  sudo cpupower frequency-set -g performance"
    echo "  2. close every other program; let the laptop cool for 15 minutes on a hard surface"
    echo "  3. if it fails twice, use the fallback: write the paper from the existing runs (ask the assistant)"
    exit 1; }
  mark stable
else say "stability already confirmed (skipping)"; fi
if ! done_ coldstart; then
  say "measuring pod cold start (6 min)"
  rn "cold start" python scripts/cold_start.py --reps 15 || warn "cold-start measurement failed (not critical)"
  mark coldstart
fi

banner "STEP 5/6: starting the experiment in the background (30 runs, about 10 hours)"
if [ "$DRY" = 1 ]; then echo "  (dry run) nohup setsid systemd-inhibit bash scripts/run_all_amplitudes.sh > results/overnight.log &"
else
  INHIBIT=""; command -v systemd-inhibit >/dev/null && INHIBIT="systemd-inhibit --what=sleep:idle --why=autoscaling-experiment"
  nohup setsid $INHIBIT bash scripts/run_all_amplitudes.sh >> results/overnight.log 2>&1 &
  echo $! > results/.overnight.pid
  sleep 3
  alive && ok "experiment started (pid $(cat results/.overnight.pid)); it keeps running even if you close this window" || die "the experiment did not start: see results/overnight.log"
fi
say "if you close this window: run   bash scripts/start_all.sh   again to watch it, or   bash scripts/status.sh   for a snapshot"

banner "STEP 6/6: watching the experiment (heartbeat every 5 minutes)"
[ "$DRY" = 1 ] && { echo "  (dry run) bash scripts/watch.sh"; exit 0; }
exec bash scripts/watch.sh
