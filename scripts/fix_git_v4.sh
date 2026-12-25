#!/usr/bin/env bash
# One-time repair: empties the 15 GB log, drops the local commits that contain it, and pushes safely.
cd "$(dirname "$0")/.."
: > results/logs/start_v4.log
for f in results/v4.log results/logs/*.log; do [ -f "$f" ] && [ "$(stat -c %s "$f")" -gt 20000000 ] && { echo "emptying big log $f"; : > "$f"; }; done
git merge --abort 2>/dev/null
git fetch -q origin
git reset -q --soft origin/main      # forget the 12 local commits (they contain the huge log), keep every file
git reset -q                         # unstage everything
bash scripts/push_safe_v4.sh
git status -sb | head -1
