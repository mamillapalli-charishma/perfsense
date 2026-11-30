"""Writes monitoring/dashboards/perfsense.json (an importable Grafana dashboard)."""
import json
import os

PANELS = [
    ("CPU busy (%)", "percent", [("perfsense_cpu_percent", "CPU %")]),
    ("Memory used (%)", "percent", [("perfsense_mem_percent", "Memory %")]),
    ("Context switches per second", "ops", [("perfsense_ctx_switches_per_sec", "context switches/s")]),
    ("Page faults per second", "ops", [("perfsense_page_faults_per_sec", "page faults/s"),
                                       ("perfsense_major_faults_per_sec", "major faults/s")]),
    ("Pressure stall (PSI, % of last 10 s)", "percent", [("perfsense_psi_cpu_avg10", "CPU"),
                                                         ("perfsense_psi_memory_avg10", "memory"),
                                                         ("perfsense_psi_io_avg10", "I/O")]),
    ("Disk throughput (KB/s)", "KBs", [("perfsense_disk_read_kbps", "read"),
                                       ("perfsense_disk_write_kbps", "write")]),
]

panels = []
for i, (title, unit, queries) in enumerate(PANELS):
    panels.append({
        "id": i + 1,
        "type": "timeseries",
        "title": title,
        "datasource": "Prometheus",
        "gridPos": {"h": 8, "w": 12, "x": 12 * (i % 2), "y": 8 * (i // 2)},
        "targets": [{"expr": q, "legendFormat": legend, "refId": chr(65 + j)}
                    for j, (q, legend) in enumerate(queries)],
        "fieldConfig": {"defaults": {"unit": unit}, "overrides": []},
    })

dashboard = {
    "uid": "perfsense",
    "title": "PerfSense - live OS metrics",
    "schemaVersion": 39,
    "version": 1,
    "refresh": "5s",
    "time": {"from": "now-15m", "to": "now"},
    "panels": panels,
}

os.makedirs("dashboards", exist_ok=True)
with open("dashboards/perfsense.json", "w") as f:
    json.dump(dashboard, f, indent=2)
print("Wrote dashboards/perfsense.json with", len(panels), "panels")
