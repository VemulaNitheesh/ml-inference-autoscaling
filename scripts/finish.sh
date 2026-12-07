#!/usr/bin/env bash
# Analyses the results and pushes them to GitHub (watch.sh runs this automatically).   bash scripts/finish.sh
source "$(dirname "$0")/lib.sh"
banner "ANALYSING THE RESULTS"
python scripts/combine_amplitudes.py --roots results/exp4_amp2C results/exp4_amp4C results/exp4_amp6C --scalers cpu-hpa keda \
  || die "analysis failed (are there finished runs in results/exp4_amp*?)"
banner "PUSHING TO GITHUB"
git add -f results && git commit -m "bursty amplitude experiment" >/dev/null 2>&1
git push && ok "pushed to GitHub" || { warn "push failed (login or network?)"; fix "git push   (then tell the assistant it is pushed)"; }
echo; echo "DONE. Tell the assistant the results are pushed."
