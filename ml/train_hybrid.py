"""
PerfSense - Step 17: hybrid detector = Isolation Forest + threshold rules.

Model  : catches unusual COMBINATIONS of metrics.
Rules  : catch one metric that is far above anything seen in normal data.
Alarm  : raised if either one fires.

Run:  python ml/train_hybrid.py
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
# Metrics watched by the rules (load1 is left out: it lags behind real changes)
RULE_FEATURES = ["cpu_pct", "mem_pct", "pgfault_per_sec", "disk_read_kbps",
                 "disk_write_kbps", "psi_cpu", "psi_mem", "psi_io"]
CONSECUTIVE = 3  # a rule must be broken this many seconds in a row

DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data")
normal_path = os.path.join(DATA_DIR, "normal.csv")
if not os.path.exists(normal_path):
    raise SystemExit("data/normal.csv not found. Run ./scripts/collect.sh normal 300 first.")

normal = pd.read_csv(normal_path)
cut = int(len(normal) * 0.7)
train, held_out = normal.iloc[:cut], normal.iloc[cut:]

# --- model ---
scaler = StandardScaler().fit(train[FEATURES])
model = IsolationForest(n_estimators=200, contamination=0.02, random_state=42)
model.fit(scaler.transform(train[FEATURES]))

# --- rules: limit = 1.5 x the 99.9th percentile of normal, plus 3 std and 1 unit ---
limits = {f: 1.5 * train[f].quantile(0.999) + 3 * train[f].std() + 1 for f in RULE_FEATURES}


def model_flags(df):
    raw = pd.Series(model.predict(scaler.transform(df[FEATURES])) == -1, index=df.index)
    return raw.astype(int).rolling(CONSECUTIVE).min().fillna(0).astype(bool)


def rule_flags(df):
    over = pd.DataFrame({f: df[f] > limits[f] for f in RULE_FEATURES}).any(axis=1)
    return over.astype(int).rolling(CONSECUTIVE).min().fillna(0).astype(bool)


def report(name, df, note):
    m, r = model_flags(df), rule_flags(df)
    print(f"{name:<14}{len(df):>8}{100 * m.mean():>10.1f}%{100 * r.mean():>9.1f}%"
          f"{100 * (m | r).mean():>10.1f}%   {note}")


print(f"Trained on {len(train)} normal samples\n")
print(f"{'dataset':<14}{'samples':>8}{'model':>11}{'rules':>10}{'hybrid':>11}")
print("-" * 66)
report("normal (test)", held_out, "<- false alarms, want LOW")
for path in sorted(glob.glob(os.path.join(DATA_DIR, "*.csv"))):
    name = os.path.splitext(os.path.basename(path))[0]
    if name != "normal":
        report(name, pd.read_csv(path), "<- detection, want HIGH")

print("\nRule limits learned from normal data:")
for f, v in limits.items():
    print(f"  {f:<18}{v:>12.1f}")
