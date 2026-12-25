#!/usr/bin/env bash
# Pushes the v4 results to GitHub while the experiment runs.
#   bash scripts/push_progress_v4.sh          one push now
#   bash scripts/push_progress_v4.sh loop     push every PUSH_EVERY_MIN minutes (default 60) when something new is finished, and at the end
# A failed push never stops the experiment; it is retried at the next round.
source "$(dirname "$0")/lib_v4.sh"
LOGP=results/logs/push_progress_v4.log
fingerprint() { { ls results/exp[89]_v4_*/*/bursty/run*/summary.json results/warmup_v4_*/*/bursty/run*/summary.json results/v4/*.json results/.state/v4_* 2>/dev/null | sort; } | md5sum | cut -d' ' -f1; }
push_once() {
  echo "[$(date '+%F %T')] push round" >> $LOGP
  if ls results/exp[89]_v4_*/*/bursty/run*/summary.json >/dev/null 2>&1; then
    python scripts/analyze_v4.py >> $LOGP 2>&1 || echo "  (analysis failed, pushing raw data anyway)" >> $LOGP
  fi
  for d in results tests scripts load k8s inference-app; do [ -e "$d" ] && git add -f "$d" >> $LOGP 2>&1; done
  bak=$(git ls-files --cached | grep '\.bak_before_'); [ -n "$bak" ] && git reset -q -- $bak >> $LOGP 2>&1
  find . -path ./.git -prune -o -type f -size +20M -print0 2>/dev/null | xargs -0 -r git rm -q --cached --ignore-unmatch >> $LOGP 2>&1
  git commit -m "v4 progress: $(v4_snapshot 2>/dev/null | grep 'progress' | sed 's/^ *//')" >> $LOGP 2>&1
  if git push >> $LOGP 2>&1; then echo "  pushed" >> $LOGP; return 0; fi
  git pull --rebase -q >> $LOGP 2>&1 && git push >> $LOGP 2>&1 && { echo "  pushed (after rebase)" >> $LOGP; return 0; }
  echo "  PUSH FAILED (login or network?). Will retry next round." >> $LOGP; return 1
}
if [ "${1:-}" != loop ]; then push_once && ok "pushed progress to GitHub" || warn "push failed: see $LOGP"; exit 0; fi
echo $$ > results/.v4_push.pid
last=""
while true; do
  now=$(fingerprint)
  if [ "$now" != "$last" ]; then push_once && last="$now"; fi
  v4_alive || { push_once; echo "[$(date '+%F %T')] experiment ended, loop stops" >> $LOGP; break; }
  sleep $(( ${PUSH_EVERY_MIN:-60} * 60 ))
done
rm -f results/.v4_push.pid
