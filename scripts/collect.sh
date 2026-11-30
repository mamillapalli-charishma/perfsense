#!/usr/bin/env bash
# Collect one labelled dataset file while (optionally) creating load.
#
# Usage:   ./scripts/collect.sh <label> <seconds> [stress-ng arguments...]
# Examples:
#   ./scripts/collect.sh normal 300
#   ./scripts/collect.sh cpu_hog 120 --cpu 4
#   ./scripts/collect.sh mem_hog 120 --vm 2 --vm-bytes 70%
#   ./scripts/collect.sh disk_hog 120 --hdd 2
set -euo pipefail

LABEL="${1:?label missing, e.g. normal}"
SECS="${2:?seconds missing, e.g. 120}"
shift 2

cd "$(dirname "$0")/.."
mkdir -p data bin

# Build the agent once
if [ ! -x bin/perfsense-agent ]; then
  (cd agent && go build -o ../bin/perfsense-agent .)
fi

echo "Collecting '$LABEL' for ${SECS}s -> data/${LABEL}.csv"

# ':0' lets the OS pick a free port, so runs never clash
./bin/perfsense-agent -addr 127.0.0.1:0 -csv "data/${LABEL}.csv" \
  -label "$LABEL" -duration "${SECS}s" &
AGENT_PID=$!
# Ctrl+C now stops the agent and the stress test too
trap 'kill "$AGENT_PID" 2>/dev/null; pkill -x stress-ng 2>/dev/null; echo; echo Stopped early; exit 130' INT TERM

# Give the agent 5 seconds of calm data first, then start the load
if [ "$#" -gt 0 ]; then
  sleep 5
  stress-ng "$@" --timeout "$((SECS - 10))s" || true
fi

wait "$AGENT_PID" || true
echo "Saved $(($(wc -l < "data/${LABEL}.csv") - 1)) samples to data/${LABEL}.csv"
