#!/usr/bin/env bash
# Safe push: never adds a file larger than 20 MB (GitHub refuses files above 100 MB), merges GitHub first, then pushes.
source "$(dirname "$0")/lib.sh" 2>/dev/null || cd "$(dirname "$0")/.."
LOGP=results/logs/push_safe_v4.log
echo "[$(date '+%F %T')] push" >> $LOGP
python scripts/analyze_v4.py >> $LOGP 2>&1 || echo "  (analysis failed, pushing raw data anyway)" >> $LOGP
for d in results scripts tests k8s load inference-app; do [ -e "$d" ] && git add -f "$d" >> $LOGP 2>&1; done
find . -path ./.git -prune -o -type f -size +20M -print0 2>/dev/null | xargs -0 -r git rm -q --cached --ignore-unmatch >> $LOGP 2>&1
bak=$(git ls-files --cached | grep '\.bak_before_'); [ -n "$bak" ] && git reset -q -- $bak >> $LOGP 2>&1
git commit -qm "v4 progress $(date '+%F %T')" >> $LOGP 2>&1
git fetch -q origin >> $LOGP 2>&1; git merge --no-edit -q -X ours origin/main >> $LOGP 2>&1
if git push -q origin main >> $LOGP 2>&1; then echo "  pushed" >> $LOGP; echo "PUSHED"; else echo "  PUSH FAILED" >> $LOGP; tail -n 6 $LOGP; echo "PUSH FAILED"; fi
