#!/usr/bin/env bash
# One snapshot of the v3 experiment.   bash scripts/status_v3.sh
source "$(dirname "$0")/lib_v3.sh"
banner "STATUS (v3 experiment)"
v3_snapshot
echo "  last log lines:"; tail -n 5 $V3_LOG 2>/dev/null | sed 's/^/    /'
