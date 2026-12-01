#!/usr/bin/env bash
# PerfSense crash test: kill the controller in the middle of a throttle,
# then restart it and check that it restores the processes it left behind.
# Run:  sudo ./scripts/crash_test.sh
set -u
cd "$(dirname "$0")/.."
[ "$(id -u)" -eq 0 ] || { echo "Please run with sudo"; exit 1; }

PY=.venv/bin/python
LOG1=/tmp/ctl_run1.log
LOG2=/tmp/ctl_run2.log
CG=/sys/fs/cgroup/perfsense_ctl
STATE=controller/state/original_cgroups.json

if [ -d "$CG" ] && [ -n "$(cat "$CG/cgroup.procs")" ]; then
  echo "The limited group is not empty. Aborting."; exit 1
fi
rm -f "$STATE"        # start from a clean recovery file

echo "1. Starting the controller..."
$PY controller/controller.py > "$LOG1" 2>&1 &
CTL=$!
sleep 4

echo "2. Starting a 60 second CPU hog..."
stress-ng --cpu 2 --timeout 60s > /dev/null 2>&1 &

echo "3. Waiting for the controller to throttle it..."
for _ in $(seq 1 20); do
  grep -q "AUTO-HEALING" "$LOG1" && break
  sleep 1
done
if ! grep -q "AUTO-HEALING" "$LOG1"; then
  echo "The controller never throttled the hog. Aborting."
  kill -9 "$CTL" 2>/dev/null; pkill -x stress-ng
  exit 1
fi
sleep 2

echo "4. Killing the controller with SIGKILL (simulated crash)..."
kill -9 "$CTL"
sleep 1
echo "   still inside the limited group:"
for p in $(cat "$CG/cgroup.procs"); do echo "     $p $(cat /proc/$p/comm 2>/dev/null)"; done
echo "   saved recovery records:"
cat "$STATE"
echo

echo "5. Restarting the controller for 10 seconds..."
timeout -s INT 10 $PY controller/controller.py > "$LOG2" 2>&1
echo "   controller output:"
sed 's/^/     /' "$LOG2"

echo "6. Cleaning up..."
pkill -x stress-ng
sleep 2
if [ -d "$CG" ]; then
  echo "   limited group still exists, contents:"; cat "$CG/cgroup.procs"
else
  echo "   limited group removed: OK"
fi
