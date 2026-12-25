#!/usr/bin/env bash
# One snapshot of the v4 experiment.   bash scripts/status_v4.sh
source "$(dirname "$0")/lib_v4.sh"
banner "STATUS (v4 experiment)"
v4_snapshot
echo "  last log lines:"; tail -n 5 $V4_LOG 2>/dev/null | sed 's/^/    /'
