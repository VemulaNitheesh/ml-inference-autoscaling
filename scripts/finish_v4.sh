#!/usr/bin/env bash
# Analyses the v4 runs (all that are finished) and pushes everything to GitHub.   bash scripts/finish_v4.sh
source "$(dirname "$0")/lib_v4.sh"
banner "ANALYSING THE v4 RUNS"
python scripts/analyze_v4.py || die "analysis failed (are there finished runs in results/exp8_v4_open_amp3C etc.?)"
banner "PUSHING TO GITHUB"
git add -f results tests scripts load k8s inference-app ':(exclude)*.bak_before_*' >/dev/null 2>&1
git commit -m "v4 experiment: open loop 2C/3C with warm-up and random order, ingress counter, calibration repeat" >/dev/null 2>&1
git push && ok "pushed to GitHub" || { warn "push failed (login or network?)"; fix "git push   (then tell the assistant it is pushed)"; }
echo; echo "DONE. Tell the assistant the results are pushed."
