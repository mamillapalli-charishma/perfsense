"""
PerfSense - Step 2: anomaly detection.

Idea: learn what a *normal* system looks like from data/normal.csv,
then check how many samples in the faulty runs (cpu_hog, mem_hog, ...)
are flagged as "not normal".

Run:  python ml/train_anomaly.py
"""
import glob
import os

import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler

FEATURES = [
    "cpu_pct", "mem_pct", "ctx_per_sec", "pgfault_per_sec",
    "majfault_per_sec", "load1", "psi_cpu", "psi_mem", "psi_io",
    "disk_read_kbps", "disk_write_kbps",
]

DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data")

normal_path = os.path.join(DATA_DIR, "normal.csv")
if not os.path.exists(normal_path):
    raise SystemExit("data/normal.csv not found. Run ./scripts/collect.sh normal 300 first.")

normal = pd.read_csv(normal_path)

# Time-based split: first 70% to learn, last 30% to measure false alarms.
cut = int(len(normal) * 0.7)
train, held_out_normal = normal.iloc[:cut], normal.iloc[cut:]

scaler = StandardScaler().fit(train[FEATURES])
model = IsolationForest(n_estimators=200, contamination=0.02, random_state=42)
model.fit(scaler.transform(train[FEATURES]))


def anomaly_rate(df):
    """Fraction of rows the model flags as anomalies (-1)."""
    pred = model.predict(scaler.transform(df[FEATURES]))
    return (pred == -1).mean()


print(f"Trained on {len(train)} normal samples\n")
print(f"{'dataset':<14}{'samples':>9}{'flagged %':>12}")
print("-" * 35)
print(f"{'normal (test)':<14}{len(held_out_normal):>9}{100 * anomaly_rate(held_out_normal):>11.1f}%"
      "   <- false alarms, want LOW")

for path in sorted(glob.glob(os.path.join(DATA_DIR, "*.csv"))):
    name = os.path.splitext(os.path.basename(path))[0]
    if name in ("normal", "normal_busy"):
       continue
    df = pd.read_csv(path, usecols=FEATURES)
    print(f"{name:<14}{len(df):>9}{100 * anomaly_rate(df):>11.1f}%   <- detection rate, want HIGH")
