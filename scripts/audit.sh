#!/usr/bin/env bash
# PerfSense audit: read-only checks of every part of the project.
# Changes nothing. Run:  ./scripts/audit.sh        (no sudo needed)
cd "$(dirname "$0")/.." || exit 1
PASS=0; FAIL=0
ok()   { echo "  [OK]   $1"; PASS=$((PASS+1)); }
bad()  { echo "  [FAIL] $1"; FAIL=$((FAIL+1)); }
note() { echo "  [NOTE] $1"; }
PY=.venv/bin/python
[ -x "$PY" ] || PY=python3

echo "1. Files"
missing=""
FILES="agent/main.go agent/go.mod agent/Dockerfile app/app.py app/loadtest.py app/Dockerfile
controller/controller.py ml/train_hybrid.py ml/train_anomaly.py ml/hybrid_model.pkl
monitoring/docker-compose.yml monitoring/prometheus.yml monitoring/dashboards/perfsense.json
scripts/collect.sh scripts/cgroup_demo.sh scripts/crash_test.sh scripts/experiment.sh
scripts/experiment_d.sh results/latency_runs.csv
data/normal.csv data/cpu_hog.csv data/mem_hog.csv data/disk_hog.csv"
total=0
for f in $FILES; do total=$((total+1)); [ -f "$f" ] || missing="$missing $f"; done
[ -z "$missing" ] && ok "all $total expected files present" || bad "missing:$missing"

echo "2. Git"
if git rev-parse --git-dir >/dev/null 2>&1; then
  note "branch $(git rev-parse --abbrev-ref HEAD), last commit: $(git log -1 --format='%h %s')"
  n=$(git status --porcelain | wc -l)
  [ "$n" -eq 0 ] && ok "no uncommitted changes" || bad "$n uncommitted file(s)"
else
  bad "not a git repository"
fi

echo "3. Python code"
$PY -m py_compile controller/controller.py app/app.py app/loadtest.py ml/train_hybrid.py ml/train_anomaly.py 2>/dev/null \
  && ok "Python files compile" || bad "a Python file has a syntax error"
$PY -c "
import joblib
b = joblib.load('ml/hybrid_model.pkl')
need = ('model','scaler','limits','features','rule_features','consecutive')
assert all(k in b for k in need)
" 2>/dev/null && ok "ML model file loads and has all parts" || bad "ML model file does not load"

echo "4. Go agent"
if command -v go >/dev/null 2>&1; then
  (cd agent && go vet ./... 2>/dev/null) && ok "go vet is clean" || bad "go vet reports problems"
  (cd agent && go build -o /tmp/perfsense-agent-check . 2>/dev/null) && ok "agent builds" || bad "agent does not build"
else
  bad "Go is not installed"
fi
cnt=$(curl -s -m 3 localhost:9100/metrics | grep -c '^perfsense_')
[ "$cnt" -ge 11 ] && ok "agent is running ($cnt metrics on :9100)" || bad "agent not serving metrics on :9100 (got $cnt)"

echo "5. Prometheus and Grafana"
curl -s -m 3 localhost:9090/-/healthy | grep -qi healthy && ok "Prometheus is healthy" || bad "Prometheus not reachable on :9090"
curl -s -m 3 localhost:9090/api/v1/targets | grep -q '"health":"up"' && ok "Prometheus target perfsense-agent is UP" || bad "Prometheus target is not UP"
curl -s -m 3 localhost:3000/api/health | grep -q '"database": *"ok"' && ok "Grafana is healthy" || bad "Grafana not reachable on :3000"
d=$(curl -s -m 3 -u admin:admin 'localhost:3000/api/search?query=PerfSense')
echo "$d" | grep -q '"uid":"perfsense"' && ok "Grafana dashboard is loaded" \
  || note "could not confirm the dashboard (it may need a different admin password)"

echo "6. Cgroups and leftovers"
[ "$(stat -fc %T /sys/fs/cgroup 2>/dev/null)" = "cgroup2fs" ] && ok "cgroup v2 available" || bad "cgroup v2 not available"
grep -qw cpu /sys/fs/cgroup/cgroup.subtree_control 2>/dev/null && ok "cpu controller enabled" || bad "cpu controller not enabled"
[ -d /sys/fs/cgroup/perfsense_ctl ] && bad "left-over PerfSense cgroup exists" || ok "no left-over PerfSense cgroup"
pgrep -x stress-ng >/dev/null && bad "stress-ng still running" || ok "no stray stress-ng"
pgrep -f "[c]ontroller/controller.py" >/dev/null && note "a controller is running now" || ok "no controller running"

echo "7. Results"
c=$(awk -F, 'NR>1{n[$1]++} END{for(k in n) printf "%s=%d ", k, n[k]}' results/latency_runs.csv 2>/dev/null)
note "rows per condition: ${c:-none}"
for k in A B C D; do echo "$c" | grep -q "$k=3" || bad "condition $k does not have 3 runs"; done

echo
echo "Result: $PASS passed, $FAIL failed"
