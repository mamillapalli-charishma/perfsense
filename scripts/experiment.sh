#!/usr/bin/env bash
# PerfSense experiment: measures the demo app's latency in 3 conditions,
# 3 runs each, and prints a summary table.
#   A  baseline        app alone
#   B  hog, no control a CPU hog shares the app's core
#   C  hog + PerfSense the same hog, with the controller running
# Run:  sudo ./scripts/experiment.sh        (takes about 4 minutes)
set -u
cd "$(dirname "$0")/.."
[ "$(id -u)" -eq 0 ] || { echo "Please run with sudo"; exit 1; }

PY=.venv/bin/python
CG=/sys/fs/cgroup/perfsense_ctl
OUT=results/latency_runs.csv
RUNS=3
SECS=15

if [ -d "$CG" ] && [ -n "$(cat "$CG/cgroup.procs")" ]; then
  echo "The limited group is not empty. Aborting."; exit 1
fi
mkdir -p results
echo "condition,run,requests,p50_ms,p95_ms,p99_ms" > "$OUT"

cleanup() {
  kill "${APP:-}" 2>/dev/null
  kill "${CTL:-}" 2>/dev/null
  pkill -x stress-ng 2>/dev/null
}
trap cleanup EXIT

one_run() {   # $1 = condition letter, $2 = run number, $3 = hog (yes/no)
  taskset -c 0 python3 app/app.py > /dev/null 2>&1 &
  APP=$!
  sleep 1
  if [ "$3" = "yes" ]; then
    taskset -c 0 stress-ng --cpu 1 --timeout 40s > /dev/null 2>&1 &
    sleep 1
  fi
  out=$(python3 app/loadtest.py "$SECS" 2>&1)
  req=$(echo "$out" | awk '/requests:/{print $2}')
  p50=$(echo "$out" | sed -n 's/.*p50: \([0-9.]*\) ms.*/\1/p')
  p95=$(echo "$out" | sed -n 's/.*p95: \([0-9.]*\) ms.*/\1/p')
  p99=$(echo "$out" | sed -n 's/.*p99: \([0-9.]*\) ms.*/\1/p')
  if [ -z "$p99" ]; then
    echo "   run failed: $out"
  else
    echo "$1,$2,$req,$p50,$p95,$p99" >> "$OUT"
    echo "   $1 run $2: p50 ${p50} ms   p99 ${p99} ms   ($req requests)"
  fi
  kill "$APP" 2>/dev/null
  pkill -x stress-ng 2>/dev/null
  sleep 4
}

echo "Condition A: baseline (app alone)"
for r in $(seq 1 $RUNS); do one_run A "$r" no; done

echo "Condition B: hog on the app's core, no controller"
for r in $(seq 1 $RUNS); do one_run B "$r" yes; done

echo "Condition C: same hog, PerfSense controller running"
$PY controller/controller.py > /tmp/exp_ctl.log 2>&1 &
CTL=$!
sleep 5
for r in $(seq 1 $RUNS); do one_run C "$r" yes; done
kill "$CTL" 2>/dev/null
sleep 2
if [ -d "$CG" ]; then echo "WARNING: limited group still exists: $(cat "$CG/cgroup.procs")"; fi

[ -n "${SUDO_USER:-}" ] && chown -R "$SUDO_USER" results
echo
python3 - << 'PYEOF'
import csv
from statistics import mean
names = {"A": "A baseline (no hog)", "B": "B hog, no control", "C": "C hog + PerfSense"}
rows = {}
for r in csv.DictReader(open("results/latency_runs.csv")):
    rows.setdefault(r["condition"], []).append(r)
print(f"{'condition':<22}{'runs':>5}{'requests':>10}{'p50 ms':>9}{'p95 ms':>9}{'p99 ms':>9}")
for c in "ABC":
    rs = rows.get(c, [])
    if not rs:
        print(f"{names[c]:<22}{0:>5}   no data")
        continue
    f = lambda k: mean(float(x[k]) for x in rs)
    print(f"{names[c]:<22}{len(rs):>5}{f('requests'):>10.0f}{f('p50_ms'):>9.1f}{f('p95_ms'):>9.1f}{f('p99_ms'):>9.1f}")
print("\nRaw runs saved in results/latency_runs.csv")
PYEOF
