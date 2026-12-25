#!/usr/bin/env bash
# THE COMMAND for the v4 experiment. Three stages that run one after the other (they can also be started alone):
#   bash scripts/start_v4.sh          EVERYTHING below, one after the other, unattended (this is the normal command)
#   bash scripts/start_v4.sh gate     stage A (about 4-5 h): repeat the calibration with machine-speed checks, measure the CPU of the
#                                     load generators, measure the replicas needed with the open-loop generator at 2C and 3C
#   bash scripts/start_v4.sh pilot    stage B (about 1.5 h): install the ingress controller and run KEDA with the rate counted in front
#                                     of the pods, 3 runs at 3C (open loop)
#   bash scripts/start_v4.sh full     stage C (about 1.7 days): 10 open-loop runs per case at 3C, 3C through the ingress and 2C, with a
#                                     discarded warm-up run for every scaler and random scaler order
# Safe to re-run: finished steps and runs are skipped. Results are pushed to GitHub as they appear (stage C: every hour).
STAGE="${1:-all}"
_E_BLOCKS="${BLOCKS:-}"; _E_RF="${RUNS_FULL:-}"; _E_RP="${RUNS_PILOT:-}"
source "$(dirname "$0")/lib_v4.sh"
exec > >(tee -a results/logs/start_v4.log) 2>&1
DRY="${DRY_RUN:-0}"
BLOCKS="${_E_BLOCKS:-$BLOCKS}"; RUNS_FULL="${_E_RF:-$RUNS_FULL}"; RUNS_PILOT="${_E_RP:-$RUNS_PILOT}"
rn() { run_step "$@"; }

prepare() {
  banner "PREPARING: tools, cluster, cleanup"
  for f in load/openloop.py scripts/apply_v4_patch.py scripts/recalibrate_v4.py k8s/templates/scaledobject-keda-ingress.yaml.tpl; do
    [ -f "$f" ] || die "$f is missing: unzip the v4 package in the project folder first"; done
  grep -q '"keda-cpu"' tests/test_scaler_runs.py || die "the v3 patch is missing in tests/test_scaler_runs.py: run  bash scripts/start_v3.sh  once (or  python scripts/apply_v3_patch.py)"
  [ -f results/calibration.json ] && [ -f results/targets.json ] && [ -f results/probe_reference.json ] || die "the v3 calibration files are missing in results/ (calibration.json, targets.json, probe_reference.json). Run this in the folder where v3 ran."
  run_step "patch" python scripts/apply_v4_patch.py || die "could not patch the harness (send the message above to the assistant)"
  if [ "$DRY" != 1 ]; then
    python -c "import aiohttp, psutil, locust, yaml, scipy, pandas, matplotlib" 2>/dev/null || die "a Python package is missing: run  pip install aiohttp psutil locust pyyaml scipy pandas matplotlib"
    bash scripts/doctor.sh || die "fix the [FAIL] items above (the FIX line shows the command), then run this again"
  fi
  [ "$DRY" = 1 ] && export URL="${URL:-http://192.168.49.2:30080}"
  get_url; say "service address: $URL"
  close_apps
  if [ "$DRY" != 1 ]; then
    stale=$(pgrep -f "tests/test_scaler_runs.py|locust|scripts/run_experiment.sh|scripts/run_v3_all.sh|scripts/run_v4_all.sh|load/openloop.py" | grep -v "^$$\$" | tr '\n' ' ')
    if [ -n "$stale" ]; then warn "stopping leftover experiment processes: $stale"; kill -TERM $stale 2>/dev/null; sleep 3; fi
  fi
  run_step "reset" kubectl delete hpa ml-inference-cpu ml-inference-inflight --ignore-not-found
  run_step "reset" kubectl delete scaledobject ml-inference-keda ml-inference-keda-cpu ml-inference-keda-ingress --ignore-not-found
  run_step "reset" kubectl scale deployment ml-inference --replicas=1
  run_step "reset" kubectl rollout status deployment/ml-inference --timeout=300s
  [ "$DRY" = 1 ] || ensure_prometheus || die "Prometheus is not reachable. Run: kubectl -n monitoring get pods"
  ok "ready"
}

case "$STAGE" in
all)
  # ONE command: gate -> pilot -> full runs -> analysis and push, unattended. It stops by itself only if the calibration is not reproducible.
  if [ -f results/.v4_chain.pid ] && kill -0 "$(cat results/.v4_chain.pid)" 2>/dev/null; then say "already running: showing the log (Ctrl-C leaves it running)"; exec tail -n 40 -f results/logs/start_v4.log; fi
  [ "$DRY" = 1 ] && { echo "  (dry run) gate && pilot && full"; exit 0; }
  export CLOSE_APPS="${CLOSE_APPS:-yes}"
  nohup setsid bash -c 'bash scripts/start_v4.sh gate && bash scripts/start_v4.sh pilot && bash scripts/start_v4.sh full' >/dev/null 2>&1 &
  echo $! > results/.v4_chain.pid
  say "started the whole v4 experiment in the background (gate, pilot, full runs, analysis, push). It keeps running if you close this window."
  say "showing the log now; Ctrl-C only stops the display. To look again:  bash scripts/start_v4.sh   or   bash scripts/status_v4.sh"
  sleep 2; tail -n 15 results/logs/start_v4.log; exit 0 ;;
gate)
  banner "STAGE A: gate (about 4-5 h). Answers reviewer points 2, 5 and 6"
  cat <<TXT
   A1. repeat the calibration 5 times with a machine-speed check before each pass      (~2 h 15 min)
   A2. CPU of the load generators and CPU per request, closed vs open loop             (~50 min)
   A3. replicas needed at 2C and 3C with the OPEN-loop generator                       (~1 h 30 min)
   Then it stops and shows a short report; send it to the assistant before stage B.
TXT
  v4_alive && die "the full experiment is running; wait for it or stop it first"
  prepare
  banner "A1: calibration repeat"
  if ! v4_done_ v4_recal; then
    rn "recalibration" python scripts/recalibrate_v4.py; rc=$?
    [ "$DRY" = 1 ] && rc=0
    [ $rc -eq 0 ] || { v4_mark v4_recal_failed; die "the calibration is not reproducible (see the lines above). Send them to the assistant; do NOT continue."; }
    v4_mark v4_recal
  else say "calibration repeat already done"; fi
  banner "A2: load-generator CPU"
  if ! v4_done_ v4_loadgen; then rn "loadgen cpu" python scripts/loadgen_cpu_v4.py --amp 2 --replicas 4 --reps 3 || warn "generator CPU measurement failed (see results/logs/loadgen_cpu.log)"; v4_mark v4_loadgen; fi
  banner "A3: replicas needed, open loop"
  if ! v4_done_ v4_needed_open; then rn "needed replicas open" python scripts/needed_replicas_open.py --amps 2 3 || die "the open-loop replicas-needed measurement failed (see results/logs/needed_replicas_open.log)"; v4_mark v4_needed_open; fi
  [ "$DRY" = 1 ] || { banner "GATE REPORT"; python scripts/gate_report_v4.py; }
  v4_mark v4_gate_done
  [ "$DRY" = 1 ] || bash scripts/push_progress_v4.sh
  echo; echo "STAGE A DONE. Send the GATE REPORT above (or say 'check GitHub'). Then:  bash scripts/start_v4.sh pilot" ;;
pilot)
  v4_done_ v4_gate_done || die "run stage A first:  bash scripts/start_v4.sh gate"
  v4_done_ v4_recal_failed && die "the calibration repeat failed earlier: ask the assistant first"
  v4_alive && die "the full experiment is running"
  banner "STAGE B: ingress pilot (about 1.5 h): KEDA with the request rate counted in FRONT of the pods, 3 runs at 3C, open loop"
  prepare
  rn "ingress setup" bash scripts/setup_ingress_v4.sh || die "the ingress setup failed (see the lines above; send them to the assistant)"
  [ "$DRY" = 1 ] || { INGRESS_URL="$(cat results/v4/ingress_url.txt)"; say "ingress address: $INGRESS_URL"; }
  echo $$ > results/.v4.pid   # lets the status line show RUNNING
  rn "ingress pilot" bash scripts/run_v4_all.sh pilot; rm -f results/.v4.pid
  banner "PILOT VERDICT"
  if [ "$DRY" != 1 ]; then python scripts/pilot_verdict_v4.py || die "no pilot result (see above)"; fi
  v4_mark v4_pilot_done
  [ "$DRY" = 1 ] || bash scripts/push_progress_v4.sh
  echo; echo "STAGE B DONE. Send the PILOT VERDICT above (or say 'check GitHub'). Then:  bash scripts/start_v4.sh full" ;;
full)
  v4_done_ v4_pilot_done || [ "${FORCE:-0}" = 1 ] || die "run the pilot first:  bash scripts/start_v4.sh pilot   (FORCE=1 skips this check)"
  if v4_alive; then say "the experiment is already running: attaching the watcher"; exec bash scripts/watch_v4.sh; fi
  banner "STAGE C: the full runs (about 1.7 days, unattended)"
  total=0; for b in $BLOCKS; do total=$((total + $(echo $(block_arms $b) | wc -w) * RUNS_FULL)); done
  cat <<TXT
   Blocks (in this order): $BLOCKS
     d3 = open loop 3C, load to the NodePort    (cpu-hpa, keda, keda-cpu)
     i3 = open loop 3C through the ingress      (cpu-hpa, keda counting in the pod, keda-ingress counting in front of the pods)
     d2 = open loop 2C, load to the NodePort    (cpu-hpa, keda, keda-cpu)
   $RUNS_FULL measured runs per case = $total runs (about $((total * 24 / 60)) h), plus one discarded warm-up run per scaler and block.
   Scaler order inside every repetition is random (results/<experiment>/order.log). The primary metrics are fixed in advance:
   decision time, share of slow or failed requests, replica-minutes.
TXT
  prepare
  [[ " $BLOCKS " == *" i3 "* ]] && { [ -f results/v4/ingress_url.txt ] && [ -f k8s/generated/scaledobject-keda-ingress.yaml ] || rn "ingress setup" bash scripts/setup_ingress_v4.sh || die "ingress setup failed"; }
  if [ "$DRY" = 1 ]; then echo "  (dry run) nohup setsid systemd-inhibit bash scripts/run_v4_all.sh full >> $V4_LOG &"; exit 0; fi
  printf 'BLOCKS="%s"\nRUNS_FULL=%s\nRUNS_PILOT=%s\n' "$BLOCKS" "$RUNS_FULL" "$RUNS_PILOT" > results/.v4_config
  INHIBIT=""; command -v systemd-inhibit >/dev/null && INHIBIT="systemd-inhibit --what=sleep:idle --why=v4-experiment"
  nohup setsid $INHIBIT bash scripts/run_v4_all.sh full >> $V4_LOG 2>&1 &
  echo $! > results/.v4.pid; sleep 3
  v4_alive && ok "experiment started (pid $(cat results/.v4.pid)); it keeps running if you close this window" || die "the experiment did not start: see $V4_LOG"
  nohup setsid bash scripts/push_progress_v4.sh loop >/dev/null 2>&1 &
  ok "progress pushes to GitHub are on (every ${PUSH_EVERY_MIN:-60} min when new runs are finished; log: results/logs/push_progress_v4.log)"
  say "if you close this window: bash scripts/start_v4.sh full  (watch again) or  bash scripts/status_v4.sh  (one snapshot)"
  exec bash scripts/watch_v4.sh ;;
*) echo "usage: bash scripts/start_v4.sh gate|pilot|full"; exit 2 ;;
esac
