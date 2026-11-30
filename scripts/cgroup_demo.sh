#!/usr/bin/env bash
# PerfSense - cgroup demo: shows a CPU hog being throttled, in ONE window.
# Run:  sudo ./scripts/cgroup_demo.sh
set -u
CG=/sys/fs/cgroup/perfsense_demo

[ "$(id -u)" -eq 0 ] || { echo "Please run with sudo"; exit 1; }

cleanup() {
  pkill -x stress-ng 2>/dev/null
  for _ in 1 2 3 4 5; do rmdir "$CG" 2>/dev/null && break; sleep 1; done
}
trap cleanup EXIT
trap 'exit 130' INT TERM

echo "+cpu +memory" > /sys/fs/cgroup/cgroup.subtree_control 2>/dev/null || true
mkdir -p "$CG"

# CPU used by the group over 1 second, in percent of one core
measure() {
  for _ in $(seq "$1"); do
    a=$(awk '/usage_usec/{print $2}' "$CG/cpu.stat"); sleep 1
    b=$(awk '/usage_usec/{print $2}' "$CG/cpu.stat")
    echo "  hog CPU: $(( (b - a) / 10000 ))%"
  done
}

# Start the hog inside the group: the shell joins the group, then becomes stress-ng
sh -c "echo \$\$ > $CG/cgroup.procs; exec stress-ng --cpu 2 --timeout 60s" >/dev/null 2>&1 &
sleep 2

echo "BEFORE the limit (hog unrestricted, 2 cores = about 200%):"
measure 8

echo
echo "Applying limit: 20% of one core"
echo "20000 100000" > "$CG/cpu.max"

echo "AFTER the limit:"
measure 8
echo
echo "Done. Cleaning up."
