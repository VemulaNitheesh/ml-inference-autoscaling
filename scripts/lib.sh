#!/usr/bin/env bash
# Shared helpers for the one-command runner. Sourced by the other scripts; not run directly.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1
export PYTHONUNBUFFERED=1   # show python output immediately, not at the end of a step
mkdir -p results/logs
[ -f .venv/bin/activate ] && source .venv/bin/activate
HB="${HEARTBEAT_S:-300}"                 # heartbeat interval in seconds (default 5 minutes)
EXPECTED="${EXPECTED_RUNS:-30}"          # 3 amplitudes x 2 scalers x 5 runs
ts()     { date '+%H:%M:%S'; }
say()    { echo "[$(ts)] $*"; }
banner() { echo; echo "================================================================"; echo "[$(ts)] $*"; echo "================================================================"; }
ok()     { echo "  [ OK ]  $*"; }
warn()   { echo "  [WARN]  $*"; }
fail()   { echo "  [FAIL]  $*"; }
fix()    { echo "          FIX: $*"; }
die()    { echo; echo "STOP: $*"; exit 1; }

get_url() { export URL="${URL:-http://$(minikube ip 2>/dev/null):30080}"; }

ensure_prometheus() {
  export PROM_URL="${PROM_URL:-http://localhost:9090}"
  curl -sf "$PROM_URL/-/ready" >/dev/null 2>&1 && return 0
  say "starting the Prometheus port-forward (localhost:9090)"
  nohup setsid kubectl -n monitoring port-forward svc/prom-kube-prometheus-stack-prometheus 9090:9090 >/tmp/prom-pf.log 2>&1 &
  for _ in $(seq 1 15); do sleep 2; curl -sf "$PROM_URL/-/ready" >/dev/null 2>&1 && return 0; done
  return 1
}

# run_step "label" command...  : streams the output, prints a heartbeat every $HB seconds, returns the exit code
run_step() {
  local label="$1"; shift
  if [ "${DRY_RUN:-0}" = 1 ]; then echo "  (dry run) $*"; return 0; fi
  local lf="results/logs/$(echo "$label" | tr ' /' '__').log" start; start=$(date +%s)
  "$@" > >(tee "$lf") 2>&1 &
  local pid=$! waited=0
  while kill -0 "$pid" 2>/dev/null; do
    sleep 1; waited=$((waited + 1))
    if [ $((waited % HB)) -eq 0 ]; then
      echo "[$(ts)] ... still running: $label ($(( ($(date +%s) - start) / 60 )) min so far). Last output: $(tail -n1 "$lf" 2>/dev/null | cut -c1-100)"
    fi
  done
  wait "$pid"; return $?
}

APPS_BROWSERS="chrome chromium chromium-browse firefox firefox-bin firefox-esr brave brave-browser opera microsoft-edge msedge vivaldi vivaldi-bin"
APPS_OTHER="slack discord spotify teams teams-for-linux zoom telegram-desktop signal-desktop vlc thunderbird code pycharm idea sublime_text obsidian soffice.bin"
close_apps() {
  local mode="${CLOSE_APPS:-ask}" found=() p a
  for p in $APPS_BROWSERS $APPS_OTHER; do pgrep -x "$p" >/dev/null 2>&1 && found+=("$p"); done
  if [ ${#found[@]} -eq 0 ]; then ok "no heavy desktop apps are running"; return 0; fi
  echo "  Apps running that can slow the experiment: ${found[*]}"
  case "$mode" in
    no) warn "leaving them open (CLOSE_APPS=no). Results may be noisier."; return 0;;
    ask)
      if [ -t 0 ]; then
        echo "  They will be closed politely. UNSAVED WORK IN THEM IS LOST, and this includes your browser (and any chat open in it)."
        read -r -p "  Close them now? [y/N] " a
        [[ "$a" =~ ^[Yy]$ ]] || { warn "not closing them"; return 0; }
      else warn "no keyboard available: run with CLOSE_APPS=yes to close them"; return 0; fi;;
  esac
  for p in "${found[@]}"; do pkill -TERM -x "$p" 2>/dev/null; done
  sleep 6
  local left=(); for p in "${found[@]}"; do pgrep -x "$p" >/dev/null 2>&1 && left+=("$p"); done
  if [ ${#left[@]} -eq 0 ]; then ok "closed: ${found[*]}"; else warn "still open (close them by hand): ${left[*]}"; fi
}

alive() { [ -f results/.overnight.pid ] && kill -0 "$(cat results/.overnight.pid)" 2>/dev/null; }
count_done() { ls results/exp4_amp${1}C/$2/bursty/run*/summary.json 2>/dev/null | wc -l; }

snapshot() {
  local total=0 line A s n left g age newest
  echo "  experiment : $(alive && echo RUNNING || echo 'NOT running')"
  for A in 2 4 6; do
    line="  amplitude ${A}C:"
    for s in cpu-hpa keda; do n=$(count_done $A $s); total=$((total + n)); line="$line $s $n/5 "; done
    echo "$line"
  done
  left=$((EXPECTED - total)); [ $left -lt 0 ] && left=0
  echo "  progress   : $total of $EXPECTED runs finished | about $((left * 20 / 60)) h $((left * 20 % 60)) min left"
  echo "  doing now  : $(grep -E '^(=====|=== )' results/overnight.log 2>/dev/null | tail -n1)"
  g=$(ls -t results/exp4_amp*/*/bursty/run*/platform_gate.json 2>/dev/null | head -1)
  if [ -n "$g" ]; then python - "$g" <<'PY'
import json, sys
a = json.load(open(sys.argv[1]))["attempts"][-1]
print(f"  machine    : speed check {a['ratio']:.2f}x the reference ({'OK' if a['ok'] else 'OUT OF RANGE'})")
PY
  fi
  newest=$(find results/exp4_amp* -type f -printf '%T@\n' 2>/dev/null | sort -n | tail -1)
  if [ -n "$newest" ] && alive; then
    age=$(( $(date +%s) - ${newest%.*} ))
    [ $age -gt 2400 ] && warn "no new data for $((age / 60)) min - the run may be stuck (see: tail -n 30 results/overnight.log)"
  fi
  echo "  load/temp  : load average $(cut -d' ' -f1-3 /proc/loadavg), free memory $(free -m | awk '/Mem:/{print $7}') MB $(sensors 2>/dev/null | grep -m1 -E 'Package id 0|Tctl|Core 0' | sed 's/  */ /g')"
  for f in results/exp4_amp*/GATE_FAILED; do [ -f "$f" ] && warn "gate stopped a run: $(head -1 "$f")"; done
  for f in results/exp4_amp*/failures.log; do [ -f "$f" ] && warn "failed runs: $(tr '\n' ';' < "$f")"; done
}
