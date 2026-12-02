#!/usr/bin/env bash
# Stops the PerfSense demo pieces. Run:  ./scripts/stop_demo.sh
cd "$(dirname "$0")/.." || exit 1
sudo pkill -INT -f "[c]ontroller/controller.py" 2>/dev/null
sleep 2
pkill -x stress-ng 2>/dev/null
pkill -f "[a]pp/app.py" 2>/dev/null
pkill -x perfsense-agent 2>/dev/null
(cd monitoring && sudo docker compose stop > /dev/null 2>&1)
[ -d /sys/fs/cgroup/perfsense_ctl ] && echo "WARNING: PerfSense cgroup still exists" || echo "Stopped. No leftover cgroup."
