#!/usr/bin/env bash
# Starts everything PerfSense needs for a demo (not the controller: you start
# that yourself in its own window so the audience can watch its log).
# Run:  ./scripts/start_demo.sh
cd "$(dirname "$0")/.." || exit 1

echo "1. Docker service"
sudo service docker start > /dev/null 2>&1

echo "2. Monitoring agent"
[ -x bin/perfsense-agent ] || (cd agent && go build -o ../bin/perfsense-agent .)
if ! pgrep -x perfsense-agent > /dev/null; then
  nohup ./bin/perfsense-agent > /tmp/agent.log 2>&1 &
fi

echo "3. Prometheus and Grafana"
(cd monitoring && sudo docker compose up -d > /dev/null 2>&1)

echo "4. Demo app on port 8080"
if ! pgrep -f "[a]pp/app.py" > /dev/null; then
  nohup python3 app/app.py > /tmp/app.log 2>&1 &
fi

sleep 20
echo
echo "Status:"
n=$(curl -s -m 3 localhost:9100/metrics | grep -c '^perfsense_')
[ "$n" -ge 11 ] && echo "  [OK]   agent ($n metrics)" || echo "  [FAIL] agent not serving metrics"
curl -s -m 3 localhost:9090/-/healthy | grep -qi healthy && echo "  [OK]   Prometheus" || echo "  [FAIL] Prometheus"
curl -s -m 3 localhost:3000/api/health | grep -q '"database": *"ok"' && echo "  [OK]   Grafana" || echo "  [FAIL] Grafana"
curl -s -m 3 localhost:8080 | grep -q '"ok"' && echo "  [OK]   demo app" || echo "  [FAIL] demo app"
echo
echo "Open in your Windows browser:"
echo "  Grafana     http://localhost:3000   (admin / admin)"
echo "  Prometheus  http://localhost:9090/targets"
echo "  Demo app    http://localhost:8080"
