#!/usr/bin/env bash
# Analyses the v3 runs (all that are finished) and pushes everything to GitHub.   bash scripts/finish_v3.sh
source "$(dirname "$0")/lib.sh"
banner "ANALYSING THE v3 RUNS"
python scripts/analyze_v3.py || die "analysis failed (are there finished runs in results/exp6_v3_closed_amp2C etc.?)"
banner "PUSHING TO GITHUB"
git add -f results tests scripts load k8s inference-app ':(exclude)*.bak_before_*' >/dev/null 2>&1
git commit -m "v3 experiment: recalibrated, KEDA-CPU arm, empirical needed replicas, closed- and open-loop" >/dev/null 2>&1
git push && ok "pushed to GitHub" || { warn "push failed (login or network?)"; fix "git push   (then tell the assistant it is pushed)"; }
echo; echo "DONE. Tell the assistant the results are pushed."
