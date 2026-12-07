#!/usr/bin/env bash
# Compares open-loop with the closed-loop results and pushes everything to GitHub.   bash scripts/finish_openloop.sh
source "$(dirname "$0")/lib.sh"
banner "COMPARING OPEN-LOOP WITH CLOSED-LOOP"
python scripts/compare_openloop.py || die "comparison failed (are there finished runs in results/exp5_openloop_amp4C and 6C?)"
banner "PUSHING TO GITHUB"
git add -f results tests scripts load k8s ':(exclude)*.bak_before_openloop' >/dev/null 2>&1
git commit -m "open-loop experiment, harness and scripts" >/dev/null 2>&1
git push && ok "pushed to GitHub" || { warn "push failed (login or network?)"; fix "git push   (then tell the assistant it is pushed)"; }
echo; echo "DONE. Tell the assistant the results are pushed."
