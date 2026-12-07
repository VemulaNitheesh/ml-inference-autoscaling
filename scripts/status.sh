#!/usr/bin/env bash
# One snapshot of the experiment.   bash scripts/status.sh
source "$(dirname "$0")/lib.sh"
banner "STATUS"
snapshot
echo "  last log lines:"; tail -n 5 results/overnight.log 2>/dev/null | sed 's/^/    /'
