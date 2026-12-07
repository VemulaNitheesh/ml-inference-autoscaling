#!/usr/bin/env bash
# THE ONE COMMAND for the open-loop experiment:   bash scripts/start_openloop.sh
# Prepares and checks everything, starts the experiment in the background (4C and 6C spikes sent at a fixed rate,
# CPU HPA vs KEDA, 5 runs each, about 8 hours), prints a heartbeat every 5 minutes, then compares the result with
# the closed-loop experiment and pushes everything. Safe to re-run: finished runs are skipped.
source "$(dirname "$0")/lib_openloop.sh"
exec > >(tee -a results/logs/start_openloop.log) 2>&1
DRY="${DRY_RUN:-0}"

banner "OPEN-LOOP EXPERIMENT. What will happen (about 8 hours, almost all unattended)"
cat <<'TXT'
   Your 60 closed-loop runs stay as they are. This adds a second experiment in which requests are sent at a
   FIXED rate (whatever the replies do), to test whether KEDA still stops at 3 replicas.
   1. patch the harness and check the tools                          (~1 min)
   2. check the machine and cluster                                  (~5 min)
   3. close apps that slow the laptop (asks first)                   (~1 min)
   4. clean up and reset the cluster                                 (~2 min)
   5. confirm targets, machine speed and stability                   (~15 min)
   6. run 20 runs in the background                                  (~8 h)
   7. compare with the closed-loop results and push                  (~5 min)
   You will see a status line every 5 minutes. Keep the laptop plugged in with the lid open.
TXT
if ol_alive; then say "the experiment is already running: attaching the watcher"; exec bash scripts/watch_openloop.sh; fi

banner "STEP 1/7: preparing the tools"
for f in results/calibration.json results/targets.json results/probe_reference.json load/payload.json load/openloop.py; do
  [ -f "$f" ] || die "$f is missing. The earlier experiment's calibration is needed: run 'bash scripts/start_all.sh' first (or restore the file)."
done
run_step "patch" python scripts/apply_openloop_patch.py || die "could not patch tests/test_scaler_runs.py (send the message above to the assistant)"
if [ "$DRY" != 1 ]; then
  python -c "import aiohttp" 2>/dev/null || { say "installing aiohttp"; pip install -q aiohttp || die "could not install aiohttp: run  pip install aiohttp"; }
fi
ok "tools ready"

banner "STEP 2/7: checking everything"
if [ "$DRY" = 1 ]; then echo "  (dry run) bash scripts/doctor.sh"; else
  bash scripts/doctor.sh || die "fix the [FAIL] items above (the FIX line shows the command), then run this again"; fi
[ "$DRY" = 1 ] && export URL="${URL:-http://192.168.49.2:30080}"
get_url; say "service address: $URL"

banner "STEP 3/7: closing apps that slow the laptop"
close_apps

banner "STEP 4/7: cleaning up"
if [ "$DRY" != 1 ]; then
  stale=$(pgrep -f "tests/test_scaler_runs.py|locust|scripts/run_experiment.sh|scripts/run_all_amplitudes.sh|scripts/run_openloop_all.sh|load/openloop.py" | grep -v "^$$\$" | tr '\n' ' ')
  if [ -n "$stale" ]; then warn "stopping leftover experiment processes: $stale"; kill -TERM $stale 2>/dev/null; sleep 3; fi
fi
run_step "reset" kubectl delete hpa ml-inference-cpu ml-inference-inflight --ignore-not-found
run_step "reset" kubectl delete scaledobject ml-inference-keda --ignore-not-found
run_step "reset" kubectl scale deployment ml-inference --replicas=1
run_step "reset" kubectl rollout status deployment/ml-inference --timeout=300s
[ "$DRY" = 1 ] || ensure_prometheus || die "Prometheus is not reachable. Run: kubectl -n monitoring get pods"
ok "cluster is clean: 1 replica, no autoscaler"

banner "STEP 5/7: targets, machine speed and stability"
if [ "$DRY" != 1 ]; then
  python - <<'PY' || { say "the generated CPU manifest does not match results/targets.json: regenerating"; python scripts/derive_targets.py || die "could not regenerate the manifests"; }
import json, sys, yaml
t = json.load(open("results/targets.json"))["cpu_target_pct"]
m = yaml.safe_load(open("k8s/generated/hpa-cpu.yaml"))["spec"]["metrics"][0]["resource"]["target"]["averageUtilization"]
sys.exit(0 if m == t else 1)
PY
fi
ok "scaler manifests match the calibrated targets"
if [ "$DRY" = 1 ]; then echo "  (dry run) python scripts/platform_probe.py"; else
  python scripts/platform_probe.py || die "the machine is not at its calibrated speed. Let it cool 15 min with other apps closed and run this again. If it stays out of range, the calibration is stale: rm -rf results/.state && bash scripts/start_all.sh"; fi
if [ "${STABILITY_MIN:-10}" != 0 ]; then
  run_step "stability check" python scripts/stability_check.py --minutes "${STABILITY_MIN:-10}" || {
    echo; echo "THE MACHINE IS NOT STABLE. Plug in the charger, run: sudo cpupower frequency-set -g performance, close other programs, let it cool 15 minutes, then run this again."; exit 1; }
fi

banner "STEP 6/7: starting the experiment in the background (20 runs)"
if [ "$DRY" = 1 ]; then echo "  (dry run) nohup setsid systemd-inhibit bash scripts/run_openloop_all.sh >> $OL_LOG &"
else
  INHIBIT=""; command -v systemd-inhibit >/dev/null && INHIBIT="systemd-inhibit --what=sleep:idle --why=openloop-experiment"
  nohup setsid $INHIBIT bash scripts/run_openloop_all.sh >> $OL_LOG 2>&1 &
  echo $! > results/.openloop.pid
  sleep 3
  ol_alive && ok "experiment started (pid $(cat results/.openloop.pid)); it keeps running even if you close this window" || die "the experiment did not start: see $OL_LOG"
fi
say "if you close this window: run   bash scripts/start_openloop.sh   again to watch it, or   bash scripts/status_openloop.sh   for a snapshot"

banner "STEP 7/7: watching the experiment (heartbeat every 5 minutes)"
[ "$DRY" = 1 ] && { echo "  (dry run) bash scripts/watch_openloop.sh"; exit 0; }
exec bash scripts/watch_openloop.sh
