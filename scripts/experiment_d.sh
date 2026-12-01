#!/usr/bin/env bash
# PerfSense sensitivity test: condition D = same hog, controller threshold 40%.
# Adds 3 runs as condition D to results/latency_runs.csv and prints all rows.
# Run:  sudo ./scripts/experiment_d.sh        (takes about 2 minutes)
set -u
cd "$(dirname "$0")/.."
[ "$(id -u)" -eq 0 ] || { echo "Please run with sudo"; exit 1; }

PY=.venv/bin/python
CG=/sys/fs/cgroup/perfsense_ctl
OUT=results/latency_runs.csv
LOG=/tmp/exp_ctl40.log
RUNS=3
SECS=15

if [ -d "$CG" ] && [ -n "$(cat "$CG/cgroup.procs")" ]; then
  echo "The limited group is not empty. Aborting."; exit 1
fi
mkdir -p results
[ -f "$OUT" ] || echo "condition,run,requests,p50_ms,p95_ms,p99_ms" > "$OUT"
sed -i '/^D,/d' "$OUT"      # replace any earlier D rows

cleanup() {
  kill "${APP:-}" 2>/dev/null
  kill "${CTL:-}" 2>/dev/null
  pkill -x stress-ng 2>/dev/null
}
trap cleanup EXIT

one_run() {   # $1 = run number
  taskset -c 0 python3 app/app.py > /dev/null 2>&1 &
  APP=$!
  sleep 1
  taskset -c 0 stress-ng --cpu 1 --timeout 40s > /dev/null 2>&1 &
  sleep 1
  out=$(python3 app/loadtest.py "$SECS" 2>&1)
  req=$(echo "$out" | awk '/requests:/{print $2}')
  p50=$(echo "$out" | sed -n 's/.*p50: \([0-9.]*\) ms.*/\1/p')
  p95=$(echo "$out" | sed -n 's/.*p95: \([0-9.]*\) ms.*/\1/p')
  p99=$(echo "$out" | sed -n 's/.*p99: \([0-9.]*\) ms.*/\1/p')
  if [ -z "$p99" ]; then
    echo "   run failed: $out"
  else
    echo "D,$1,$req,$p50,$p95,$p99" >> "$OUT"
    echo "   D run $1: p50 ${p50} ms   p99 ${p99} ms   ($req requests)"
  fi
  kill "$APP" 2>/dev/null
  pkill -x stress-ng 2>/dev/null
  sleep 4
}

echo "Condition D: same hog, controller threshold 40%"
PERFSENSE_HOT_PCT=40 $PY controller/controller.py > "$LOG" 2>&1 &
CTL=$!
sleep 6
for r in $(seq 1 $RUNS); do one_run "$r"; done
kill "$CTL" 2>/dev/null
sleep 2
echo "Controller throttled the hog $(grep -c 'AUTO-HEALING' "$LOG") time(s) in $RUNS runs."
if [ -d "$CG" ]; then echo "WARNING: limited group still exists: $(cat "$CG/cgroup.procs")"; fi

[ -n "${SUDO_USER:-}" ] && chown -R "$SUDO_USER" results
echo
python3 - << 'PYEOF'
import csv
from statistics import mean
names = {"A": "A baseline (no hog)", "B": "B hog, no control",
         "C": "C hog + PerfSense 80%", "D": "D hog + PerfSense 40%"}
rows = {}
for r in csv.DictReader(open("results/latency_runs.csv")):
    rows.setdefault(r["condition"], []).append(r)
print(f"{'condition':<24}{'runs':>5}{'requests':>10}{'p50 ms':>9}{'p95 ms':>9}{'p99 ms':>9}")
for c in "ABCD":
    rs = rows.get(c, [])
    if not rs:
        print(f"{names[c]:<24}{0:>5}   no data")
        continue
    f = lambda k: mean(float(x[k]) for x in rs)
    print(f"{names[c]:<24}{len(rs):>5}{f('requests'):>10.0f}{f('p50_ms'):>9.1f}{f('p95_ms'):>9.1f}{f('p99_ms'):>9.1f}")
PYEOF
