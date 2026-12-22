#!/usr/bin/env bash
# THE ONE COMMAND for the v3 experiment:   bash scripts/start_v3.sh
# Diagnoses the CPU cost per request, recalibrates until the SLO really breaks, derives equivalent targets, measures the
# replicas each spike needs, then runs three scalers (CPU HPA, KEDA on request rate, KEDA on CPU) at 2C and 4C with a 0.25C
# baseline: 10 closed-loop runs per case, then 5 open-loop runs per case. Safe to re-run: finished steps and runs are skipped.
# Options (environment): STAGES="closed open" (default) or STAGES=closed; AMPS="2 4"; RUNS_CLOSED=10; RUNS_OPEN=5.
_E_STAGES="${STAGES:-}"; _E_AMPS="${AMPS:-}"; _E_RC="${RUNS_CLOSED:-}"; _E_RO="${RUNS_OPEN:-}"; _E_OA="${OPEN_AMPS:-}"
source "$(dirname "$0")/lib_v3.sh"
exec > >(tee -a results/logs/start_v3.log) 2>&1
DRY="${DRY_RUN:-0}"
done_() { [ -f "results/.state/$1" ]; }
mark()  { mkdir -p results/.state; touch "results/.state/$1"; }
rn()    { run_step "$@"; }
STAGES="${_E_STAGES:-$STAGES}"; AMPS="${_E_AMPS:-$AMPS}"; RUNS_CLOSED="${_E_RC:-$RUNS_CLOSED}"; RUNS_OPEN="${_E_RO:-$RUNS_OPEN}"; OPEN_AMPS="${_E_OA:-$OPEN_AMPS}"

banner "v3 EXPERIMENT. What will happen (about 1.5 to 2 days, almost all unattended)"
cat <<TXT
   Answers the reviewer's points: recalibrated targets, a measured capacity, a lower baseline, a KEDA-CPU arm, measured
   "replicas needed", and open-loop load. Your earlier results stay in their folders (calibration saved in results/archive_v2).
   1. patch the harness and check the tools                                   (~2 min)
   2. check the machine and cluster, close apps, clean up                     (~10 min)
   3. find why CPU per request rose (probe / threads) and fix it              (~25 min)
   4. recalibrate one pod until the SLO really breaks; derive targets         (~1 h 15 min)
   5. machine speed reference, stability check, cold start                    (~30 min)
   6. measure the replicas each spike needs (static replicas)                 (~40 min)
   7. closed-loop runs:  $AMPS x C, 3 scalers, $RUNS_CLOSED runs per case     (~$(( $(echo $AMPS | wc -w) * 3 * RUNS_CLOSED * 24 / 60 )) h)
   8. open-loop runs:    $OPEN_AMPS x C, 3 scalers, $RUNS_OPEN runs per case       (~$(( $(echo $OPEN_AMPS | wc -w) * 3 * RUNS_OPEN * 24 / 60 )) h)   [skipped if STAGES=closed]
   9. analysis and push to GitHub                                              (~5 min)
   Stages selected: $STAGES. You see a status line every 5 minutes. Keep the laptop plugged in with the lid open.
TXT
if v3_alive; then say "the experiment is already running: attaching the watcher"; exec bash scripts/watch_v3.sh; fi

banner "STEP 1/9: preparing the tools"
for f in load/openloop.py k8s/templates/scaledobject-keda-cpu.yaml.tpl scripts/apply_v3_patch.py; do
  [ -f "$f" ] || die "$f is missing: unzip the v3 package (and openloop-update.zip) in the project folder first"; done
[ -f scripts/apply_openloop_patch.py ] && { run_step "patch" python scripts/apply_openloop_patch.py || die "could not apply the open-loop patch"; }
run_step "patch" python scripts/apply_v3_patch.py || die "could not patch the project (send the message above to the assistant)"
if [ "$DRY" != 1 ]; then
  python -c "import aiohttp" 2>/dev/null || { say "installing aiohttp"; pip install -q aiohttp || die "run: pip install aiohttp"; }
  python -c "import locust, yaml, scipy" 2>/dev/null || die "a Python package is missing: run  pip install locust pyyaml scipy"
fi
ok "tools ready"

banner "STEP 2/9: checking the machine, closing apps, cleaning up"
if [ "$DRY" = 1 ]; then echo "  (dry run) bash scripts/doctor.sh"; else
  bash scripts/doctor.sh || die "fix the [FAIL] items above (the FIX line shows the command), then run this again"; fi
[ "$DRY" = 1 ] && export URL="${URL:-http://192.168.49.2:30080}"
get_url; say "service address: $URL"
close_apps
if [ "$DRY" != 1 ]; then
  stale=$(pgrep -f "tests/test_scaler_runs.py|locust|scripts/run_experiment.sh|scripts/run_all_amplitudes.sh|scripts/run_openloop_all.sh|scripts/run_v3_all.sh|load/openloop.py" | grep -v "^$$\$" | tr '\n' ' ')
  if [ -n "$stale" ]; then warn "stopping leftover experiment processes: $stale"; kill -TERM $stale 2>/dev/null; sleep 3; fi
fi
run_step "reset" kubectl delete hpa ml-inference-cpu ml-inference-inflight --ignore-not-found
run_step "reset" kubectl delete scaledobject ml-inference-keda ml-inference-keda-cpu --ignore-not-found
run_step "reset" kubectl scale deployment ml-inference --replicas=1
run_step "reset" kubectl rollout status deployment/ml-inference --timeout=300s
[ "$DRY" = 1 ] || ensure_prometheus || die "Prometheus is not reachable. Run: kubectl -n monitoring get pods"
if ! done_ v3_archived; then
  run_step "archive" mkdir -p results/archive_v2
  for f in calibration.json targets.json probe_reference.json environment.json; do [ -f "results/$f" ] && run_step "archive" cp "results/$f" results/archive_v2/; done
  for d in calibration cold_start; do [ -d "results/$d" ] && run_step "archive" cp -r "results/$d" results/archive_v2/; done
  [ -d k8s/generated ] && run_step "archive" cp -r k8s/generated results/archive_v2/k8s_generated
  [ -f k8s/deployment.yaml ] && run_step "archive" cp k8s/deployment.yaml results/archive_v2/deployment.yaml
  [ "$DRY" = 1 ] || mark v3_archived
fi
ok "cluster is clean; earlier calibration archived in results/archive_v2"

banner "STEP 3/9: why does CPU per request rise? (about 25 min)"
if ! done_ v3_diagnosed; then
  rn "cpu cost diagnosis" python scripts/diagnose_cpu_cost.py || die "the diagnosis failed (see results/logs/cpu_cost_diagnosis.log). Check that metrics-server works: kubectl top pods"
  mark v3_diagnosed
else say "diagnosis already done (skipping): $(python -c "import json; d=json.load(open('results/v3/cpu_cost_diagnosis.json')); print('adopted variant', d['adopted'])" 2>/dev/null)"; fi

banner "STEP 4/9: recalibration until the SLO really breaks, then targets (about 1 h 15 min)"
if ! done_ v3_calibrated; then
  rn "hardware record" python scripts/capture_environment.py results/environment.json || warn "hardware record failed (continuing)"
  [ -f results/calibration.json ] && mv results/calibration.json results/calibration_before_v3.json
  export CAL_STEP_USERS="${CAL_STEP_USERS:-2}" CAL_STEPS="${CAL_STEPS:-45}" CAL_REPEATS="${CAL_REPEATS:-3}"
  rn "calibration" python tests/calibrate_c.py || die "calibration failed. Check Prometheus (curl localhost:9090/-/ready) and the pod, then run this again"
  if [ "$DRY" != 1 ] && ! python - <<'PY'
import glob, json, sys
c = json.load(open("results/calibration.json"))["C_RPS"]
mx = max(r["users"] for f in glob.glob("results/calibration/pass*/table.json") for r in json.load(open(f)))
print(f"measured capacity C = {c} req/s per pod; the sweep went up to {mx} users")
sys.exit(0 if c <= 0.9 * mx else 1)
PY
  then die "the sweep ended before the SLO broke, so C is only a lower bound. FIX: rm results/.state/v3_calibrated; CAL_STEPS=80 bash scripts/start_v3.sh"; fi
  rn "derive targets" python scripts/derive_targets.py || die "could not derive targets from results/calibration.json"
  mark v3_calibrated
else say "calibration already done (skipping)"; fi

banner "STEP 5/9: machine speed reference, stability, cold start (about 30 min)"
if ! done_ v3_reference; then rn "reference speed" python scripts/platform_probe.py --set-reference || die "reference probe failed (does the service answer at $URL?)"; mark v3_reference; fi
if ! done_ v3_stable; then
  rn "stability check" python scripts/stability_check.py --minutes "${STABILITY_MIN:-20}" || {
    echo; echo "THE MACHINE IS NOT STABLE. Plug in the charger, run: sudo cpupower frequency-set -g performance, close other programs, let it cool 15 minutes, then run this again."; exit 1; }
  mark v3_stable
fi
if ! done_ v3_coldstart; then rn "cold start" python scripts/cold_start.py --reps 15 || warn "cold-start measurement failed (not critical)"; mark v3_coldstart; fi

banner "STEP 6/9: how many replicas does each spike really need? (about 40 min)"
if ! done_ v3_needed; then
  rn "needed replicas" python scripts/needed_replicas.py --amps $AMPS || die "the needed-replicas measurement failed (see results/logs/needed_replicas.log)"
  mark v3_needed
fi
# amplitudes that only the open-loop stage uses (OPEN_AMPS) get their own replicas-needed measurement
if [ "$DRY" != 1 ]; then
  missing=$(AMPS_ALL="$AMPS $OPEN_AMPS" python - <<'PY'
import json, os
have = json.load(open("results/v3/needed_replicas.json"))["amps"]
want = sorted({float(x) for x in os.environ["AMPS_ALL"].split()})
print(" ".join(f"{x:g}" for x in want if f"{x:g}" not in have))
PY
)
  if [ -n "$missing" ]; then rn "needed replicas (extra amplitudes: $missing)" python scripts/needed_replicas.py --amps $missing --merge || die "the needed-replicas measurement for $missing failed (see results/logs/needed_replicas.log)"; fi
fi
[ "$DRY" = 1 ] || python - <<'PY'
import json
n = json.load(open("results/v3/needed_replicas.json")); t = json.load(open("results/targets.json"))
print(f"  capacity C = {t['C_RPS']} req/s per pod | request-rate target {t['request_rate_target']} req/s | CPU target {t['cpu_target_pct']}%")
for a, d in n["amps"].items():
    flag = "  <- more than 6 pods: the 8-thread laptop will be under pressure, read the 4C results with care" if isinstance(d["needed"], int) and d["needed"] > 6 else ""
    print(f"  {a}C = {d['users']} users: measured replicas needed = {d['needed']}{flag}")
PY

banner "STEP 7/9: starting the runs in the background"
if [ "$DRY" = 1 ]; then echo "  (dry run) nohup setsid systemd-inhibit bash scripts/run_v3_all.sh >> $V3_LOG &"
else
  printf 'STAGES="%s"\nRUNS_CLOSED=%s\nRUNS_OPEN=%s\nAMPS="%s"\nOPEN_AMPS="%s"\n' "$STAGES" "$RUNS_CLOSED" "$RUNS_OPEN" "$AMPS" "$OPEN_AMPS" > results/.v3_config
  INHIBIT=""; command -v systemd-inhibit >/dev/null && INHIBIT="systemd-inhibit --what=sleep:idle --why=v3-experiment"
  nohup setsid $INHIBIT bash scripts/run_v3_all.sh >> $V3_LOG 2>&1 &
  echo $! > results/.v3.pid
  sleep 3
  v3_alive && ok "experiment started (pid $(cat results/.v3.pid)); it keeps running even if you close this window" || die "the experiment did not start: see $V3_LOG"
  # progress push: preparation results now, then every PUSH_EVERY_MIN (default 60) min whenever something new is finished
  nohup setsid bash scripts/push_progress_v3.sh loop >/dev/null 2>&1 &
  ok "progress pushes to GitHub are on (every ${PUSH_EVERY_MIN:-60} min when new runs are finished; log: results/logs/push_progress_v3.log)"
fi
say "if you close this window: run   bash scripts/start_v3.sh   again to watch it, or   bash scripts/status_v3.sh   for a snapshot"

banner "STEP 8/9 and 9/9: watching; the analysis and the push happen automatically at the end"
[ "$DRY" = 1 ] && { echo "  (dry run) bash scripts/watch_v3.sh"; exit 0; }
exec bash scripts/watch_v3.sh
