#!/usr/bin/env bash
# One snapshot of the open-loop experiment.   bash scripts/status_openloop.sh
source "$(dirname "$0")/lib_openloop.sh"
banner "STATUS (open-loop experiment)"
ol_snapshot
echo "  last log lines:"; tail -n 5 $OL_LOG 2>/dev/null | sed 's/^/    /'
