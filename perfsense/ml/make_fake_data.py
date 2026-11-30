"""
Makes FAKE data in data/ so you can test train_anomaly.py before you have
real measurements. Delete the fake files before collecting real data.

Run:  python ml/make_fake_data.py
"""
import os

import numpy as np
import pandas as pd

rng = np.random.default_rng(0)
DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data")
os.makedirs(DATA_DIR, exist_ok=True)


def make(n, label, cpu=10, mem=40, psi_cpu=0.5, pgf=500, disk_w=50):
    return pd.DataFrame({
        "timestamp": pd.date_range("2026-01-01", periods=n, freq="s"),
        "cpu_pct": rng.normal(cpu, 3, n).clip(0, 100),
        "mem_pct": rng.normal(mem, 1, n).clip(0, 100),
        "ctx_per_sec": rng.normal(3000 + cpu * 100, 300, n).clip(0),
        "pgfault_per_sec": rng.normal(pgf, 80, n).clip(0),
        "majfault_per_sec": rng.normal(0.2, 0.2, n).clip(0),
        "load1": rng.normal(cpu / 25, 0.1, n).clip(0),
        "psi_cpu": rng.normal(psi_cpu, 0.3, n).clip(0),
        "psi_mem": rng.normal(0.1, 0.05, n).clip(0),
        "psi_io": rng.normal(0.2, 0.1, n).clip(0),
        "disk_read_kbps": rng.normal(30, 10, n).clip(0),
        "disk_write_kbps": rng.normal(disk_w, 15, n).clip(0),
        "label": label,
    })


make(400, "normal").to_csv(os.path.join(DATA_DIR, "normal.csv"), index=False)
make(120, "cpu_hog", cpu=95, psi_cpu=40).to_csv(os.path.join(DATA_DIR, "cpu_hog.csv"), index=False)
make(120, "mem_hog", mem=88, pgf=40000).to_csv(os.path.join(DATA_DIR, "mem_hog.csv"), index=False)
make(120, "disk_hog", disk_w=90000).to_csv(os.path.join(DATA_DIR, "disk_hog.csv"), index=False)
print("Fake data written to data/")
