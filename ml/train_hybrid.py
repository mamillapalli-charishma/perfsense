
"""
PerfSense - Hybrid Anomaly Detection
Isolation Forest + Threshold Rules + Model Saving
"""

import glob
import os
import joblib
import pandas as pd

from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler

# System performance features
FEATURES = [
    "cpu_pct",
    "mem_pct",
    "ctx_per_sec",
    "pgfault_per_sec",
    "majfault_per_sec",
    "load1",
    "psi_cpu",
    "psi_mem",
    "psi_io",
    "disk_read_kbps",
    "disk_write_kbps",
]

# Features monitored by threshold rules
RULE_FEATURES = [
    "cpu_pct",
    "mem_pct",
    "pgfault_per_sec",
    "disk_read_kbps",
    "disk_write_kbps",
    "psi_cpu",
    "psi_mem",
    "psi_io",
]

CONSECUTIVE = 3

DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data")
MODEL_PATH = os.path.join(os.path.dirname(__file__), "hybrid_model.pkl")

normal_path = os.path.join(DATA_DIR, "normal.csv")

if not os.path.exists(normal_path):
    raise SystemExit(
        "data/normal.csv not found. Run ./scripts/collect.sh normal 300 first."
    )

# Load only numeric features
normal = pd.read_csv(normal_path, usecols=FEATURES)

# Split normal data into training and testing
cut = int(len(normal) * 0.7)

train = normal.iloc[:cut]
held_out = normal.iloc[cut:]

# ---------------- MODEL TRAINING ----------------

scaler = StandardScaler()
scaler.fit(train[FEATURES])

model = IsolationForest(
    n_estimators=200,
    contamination=0.02,
    random_state=42
)

model.fit(scaler.transform(train[FEATURES]))

# ---------------- THRESHOLD RULES ----------------

limits = {
    f: 1.5 * train[f].quantile(0.999) + 3 * train[f].std() + 1
    for f in RULE_FEATURES
}

# ---------------- SAVE TRAINED MODEL ----------------

joblib.dump(
    {
        "model": model,
        "scaler": scaler,
        "limits": limits,
        "features": FEATURES,
        "rule_features": RULE_FEATURES,
        "consecutive": CONSECUTIVE,
    },
    MODEL_PATH
)

print("Hybrid model saved successfully.")
print("Saved location:", MODEL_PATH)

# ---------------- ANOMALY DETECTION ----------------

def model_flags(df):
    raw = pd.Series(
        model.predict(scaler.transform(df[FEATURES])) == -1,
        index=df.index
    )

    return (
        raw.astype(int)
        .rolling(CONSECUTIVE)
        .min()
        .fillna(0)
        .astype(bool)
    )


def rule_flags(df):
    over = pd.DataFrame({
        f: df[f] > limits[f]
        for f in RULE_FEATURES
    }).any(axis=1)

    return (
        over.astype(int)
        .rolling(CONSECUTIVE)
        .min()
        .fillna(0)
        .astype(bool)
    )


def report(name, df, note):
    m = model_flags(df)
    r = rule_flags(df)
    hybrid = m | r

    print(
        f"{name:<14}"
        f"{len(df):>8}"
        f"{100 * m.mean():>10.1f}%"
        f"{100 * r.mean():>9.1f}%"
        f"{100 * hybrid.mean():>10.1f}%   "
        f"{note}"
    )


# ---------------- TEST RESULTS ----------------

print(f"\nTrained on {len(train)} normal samples\n")

print(
    f"{'dataset':<14}"
    f"{'samples':>8}"
    f"{'model':>11}"
    f"{'rules':>10}"
    f"{'hybrid':>11}"
)

print("-" * 66)

report("normal (test)", held_out, "<- false alarms, want LOW")

# Test fault datasets only
for path in sorted(glob.glob(os.path.join(DATA_DIR, "*.csv"))):

    name = os.path.splitext(os.path.basename(path))[0]

    # Skip normal datasets
    if name in ("normal", "normal_busy"):
        continue

    # Read only numeric features
    df = pd.read_csv(path, usecols=FEATURES)

    report(name, df, "<- detection, want HIGH")


# ---------------- DISPLAY RULE LIMITS ----------------

print("\nRule limits learned from normal data:")

for feature, value in limits.items():
    print(f"  {feature:<18}{value:>12.1f}")

print("\nPerfSense hybrid training completed.")
