
"""
PerfSense: Smart OS Monitoring and Auto-Healing

Hybrid ML anomaly detection + CPU-specific auto-healing.
ML anomalies are reported but never independently trigger throttling.

Safety features:
- Docker/systemd cgroups are excluded.
- Only explicitly allowed WSL user processes are eligible.
- Original cgroups are saved persistently.
- PID identity is verified using process start time.
- Recovery fails closed when the original cgroup is unknown.
- Dry-run never changes cgroups or reads stale usage statistics.
"""

import os
import sys
import json
import time
import tempfile
import urllib.request
from collections import deque

import joblib
import pandas as pd
import psutil


# ---------------- CONFIGURATION ----------------

CG_ROOT = "/sys/fs/cgroup"
CG = os.path.join(CG_ROOT, "perfsense_ctl")

METRICS_URL = "http://localhost:9100/metrics"

HOT_PCT = float(os.environ.get("PERFSENSE_HOT_PCT", "80"))
HOT_SECONDS = 3

# 20% of one CPU core
LIMIT = "20000 100000"

# Conservative WSL safety policy.
# Processes outside this cgroup are never throttled.
ALLOWED_CGROUP = "/non-systemd"

PROTECTED = {
    # Core system processes
    "systemd", "init", "sshd", "bash", "sh",
    "sudo", "login",

    # Python and application services
    "python", "python3", "node",
    "perfsense-agent",

    # Docker infrastructure
    "dockerd", "containerd",
    "containerd-shim",
    "containerd-shim-runc-v2",
    "docker-proxy",

    # Monitoring services
    "grafana", "prometheus",

    # WSL services
    "wsl", "wslservice"
}

DRY = "--dry-run" in sys.argv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

MODEL_PATH = os.path.abspath(
    os.path.join(BASE_DIR, "..", "ml", "hybrid_model.pkl")
)

STATE_DIR = os.path.join(BASE_DIR, "state")
STATE_FILE = os.path.join(STATE_DIR, "original_cgroups.json")


if not os.path.exists(MODEL_PATH):
    sys.exit("Hybrid model missing. Run ml/train_hybrid.py first.")


# ---------------- LOAD ML MODEL ----------------

bundle = joblib.load(MODEL_PATH)

model = bundle["model"]
scaler = bundle["scaler"]
limits = bundle["limits"]

FEATURES = bundle["features"]
RULE_FEATURES = bundle["rule_features"]
CONSECUTIVE = bundle["consecutive"]

print("Hybrid ML model loaded successfully.", flush=True)


# ---------------- METRIC MAPPING ----------------

METRIC_MAP = {
    "perfsense_cpu_percent": "cpu_pct",
    "perfsense_mem_percent": "mem_pct",
    "perfsense_ctx_switches_per_sec": "ctx_per_sec",
    "perfsense_page_faults_per_sec": "pgfault_per_sec",
    "perfsense_major_faults_per_sec": "majfault_per_sec",
    "perfsense_load1": "load1",
    "perfsense_psi_cpu_avg10": "psi_cpu",
    "perfsense_psi_memory_avg10": "psi_mem",
    "perfsense_psi_io_avg10": "psi_io",
    "perfsense_disk_read_kbps": "disk_read_kbps",
    "perfsense_disk_write_kbps": "disk_write_kbps",
}

model_history = deque(maxlen=CONSECUTIVE)
rule_history = deque(maxlen=CONSECUTIVE)


# PID -> {starttime, name, cgroup}
original_cgroups = {}


# ---------------- LOGGING ----------------

def log(message):
    print(time.strftime("%H:%M:%S"), message, flush=True)


# ---------------- PROCESS IDENTITY ----------------

def read_process_starttime(pid):
    """
    Read Linux process start time from /proc/PID/stat.

    This prevents a reused PID from being mistaken
    for the process originally recorded.
    """

    try:
        with open(f"/proc/{pid}/stat") as file:
            content = file.read()

        end = content.rfind(")")

        if end < 0:
            return None

        fields = content[end + 2:].split()

        # Field 22 in proc stat; index 19 after field 2.
        return fields[19]

    except (OSError, IndexError):
        return None


def read_process_name(pid):

    try:
        return psutil.Process(pid).name()
    except (psutil.Error, OSError):
        return None


def valid_record(pid, record):
    """Verify that a saved record belongs to this exact process."""

    if not isinstance(record, dict):
        return False

    saved_start = record.get("starttime")
    current_start = read_process_starttime(pid)

    return (
        saved_start is not None
        and current_start is not None
        and str(saved_start) == str(current_start)
    )


# ---------------- PERSISTENT STATE ----------------

def load_state():

    global original_cgroups

    if not os.path.exists(STATE_FILE):
        original_cgroups = {}
        return

    try:
        with open(STATE_FILE) as file:
            data = json.load(file)

        if not isinstance(data, dict):
            raise ValueError("Invalid recovery state format")

        original_cgroups = data

        log(
            f"Loaded {len(original_cgroups)} "
            "persistent recovery record(s)."
        )

    except (OSError, ValueError, json.JSONDecodeError) as error:

        original_cgroups = {}

        log(
            f"WARNING: Could not load recovery state: {error}. "
            "Unknown processes will not be moved."
        )


def save_state():

    if DRY:
        return True

    try:

        os.makedirs(STATE_DIR, exist_ok=True)

        fd, temporary = tempfile.mkstemp(
            prefix="cgroup_state_",
            dir=STATE_DIR
        )

        try:

            with os.fdopen(fd, "w") as file:

                json.dump(
                    original_cgroups,
                    file,
                    indent=4
                )

                file.flush()
                os.fsync(file.fileno())

            os.replace(temporary, STATE_FILE)

        finally:

            if os.path.exists(temporary):
                os.unlink(temporary)

        return True

    except OSError as error:

        log(f"Could not save recovery state: {error}")
        return False


load_state()


# ---------------- READ LIVE METRICS ----------------

def read_live_metrics():

    request = urllib.request.Request(
        METRICS_URL,
        headers={"User-Agent": "PerfSense-Controller"}
    )

    with urllib.request.urlopen(request, timeout=3) as response:
        content = response.read().decode("utf-8")

    values = {}

    for line in content.splitlines():

        if not line or line.startswith("#"):
            continue

        parts = line.split()

        if len(parts) < 2:
            continue

        metric_name = parts[0]

        if metric_name in METRIC_MAP:
            values[METRIC_MAP[metric_name]] = float(parts[1])

    missing = set(FEATURES) - set(values)

    if missing:
        raise ValueError(
            "Missing metrics: " + ", ".join(sorted(missing))
        )

    return pd.DataFrame(
        [[values[f] for f in FEATURES]],
        columns=FEATURES
    )


# ---------------- HYBRID ANOMALY DETECTION ----------------

def check_anomaly():

    df = read_live_metrics()

    prediction = model.predict(
        scaler.transform(df)
    )[0]

    model_anomaly = prediction == -1

    rule_anomaly = any(
        float(df.iloc[0][feature]) > limits[feature]
        for feature in RULE_FEATURES
    )

    model_history.append(model_anomaly)
    rule_history.append(rule_anomaly)

    model_alarm = (
        len(model_history) == CONSECUTIVE
        and all(model_history)
    )

    rule_alarm = (
        len(rule_history) == CONSECUTIVE
        and all(rule_history)
    )

    return (
        model_alarm or rule_alarm,
        df.iloc[0].to_dict()
    )


# ---------------- CGROUP HELPERS ----------------

def read_cgroup_path(pid):

    try:
        with open(f"/proc/{pid}/cgroup") as file:

            for line in file:

                parts = line.strip().split(":", 2)

                if len(parts) == 3 and parts[0] == "0":
                    return parts[2]

    except OSError:
        return None

    return None


def read_parent_pid(pid):

    try:
        with open(f"/proc/{pid}/status") as file:

            for line in file:

                if line.startswith("PPid:"):
                    return int(line.split()[1])

    except (OSError, ValueError):
        return None

    return None


def allowed_original_cgroup(path):

    if not path:
        return False

    return (
        path == ALLOWED_CGROUP
        or path.startswith(ALLOWED_CGROUP + "/")
    )


def process_is_protected(pid, name=None):

    if pid == os.getpid():
        return True

    if name is None:
        name = read_process_name(pid)

    if not name:
        return True

    if name.lower() in PROTECTED:
        return True

    path = read_cgroup_path(pid)

    # Never throttle Docker, systemd or other cgroups.
    if path == CG.replace(CG_ROOT, ""):
        return False

    if not allowed_original_cgroup(path):
        return True

    return False


# ---------------- ORIGINAL CGROUP TRACKING ----------------

def get_record(pid):

    record = original_cgroups.get(str(pid))

    if not record:
        return None

    if not valid_record(pid, record):

        log(
            f"Discarding stale recovery record for PID {pid}."
        )

        original_cgroups.pop(str(pid), None)
        save_state()

        return None

    return record


def original_cgroup_for(pid):

    record = get_record(pid)

    if record:
        return record.get("cgroup")

    current = read_cgroup_path(pid)

    if current is None:
        return None

    # A process already in the PerfSense group must inherit
    # its original location from a recorded parent.
    if current == "/perfsense_ctl":

        parent = read_parent_pid(pid)

        for _ in range(20):

            if not parent or parent <= 1:
                break

            parent_record = get_record(parent)

            if parent_record:
                return parent_record.get("cgroup")

            parent_path = read_cgroup_path(parent)

            if parent_path and parent_path != "/perfsense_ctl":
                if allowed_original_cgroup(parent_path):
                    return parent_path

                return None

            parent = read_parent_pid(parent)

        return None

    if allowed_original_cgroup(current):
        return current

    return None


def record_original_cgroup(pid, name, original):

    starttime = read_process_starttime(pid)

    if starttime is None:
        return False

    original_cgroups[str(pid)] = {
        "starttime": str(starttime),
        "name": name,
        "cgroup": original
    }

    return save_state()


# ---------------- PROCESS MONITORING ----------------

def top_process():

    best_cpu = 0.0
    best_name = ""

    for process in psutil.process_iter(["pid", "name"]):

        try:

            pid = process.info["pid"]
            name = process.info["name"] or ""

            if process_is_protected(pid, name):
                continue

            cpu = process.cpu_percent(None)

            if cpu > best_cpu:
                best_cpu = cpu
                best_name = name

        except (psutil.Error, OSError):
            continue

    return best_cpu, best_name


def pids_named(name):

    result = []

    if not name or name.lower() in PROTECTED:
        return result

    for process in psutil.process_iter(["pid", "name"]):

        try:

            pid = process.info["pid"]

            if process.info["name"] != name:
                continue

            current = read_cgroup_path(pid)

            if current == "/perfsense_ctl":

                # Only recognize processes with valid
                # persistent recovery information.
                if get_record(pid):
                    result.append(pid)

                continue

            if process_is_protected(pid, name):
                continue

            if allowed_original_cgroup(current):
                result.append(pid)

        except (psutil.Error, OSError):
            continue

    return result


# ---------------- CGROUP WRITES ----------------

def write(path, value):

    if DRY:
        log(f"(dry-run) would write '{value}' to {path}")
        return True

    try:

        with open(path, "w") as file:
            file.write(value)

        return True

    except OSError as error:

        log(f"Could not write to {path}: {error}")
        return False


# ---------------- CGROUP OPERATIONS ----------------

def ensure_cgroup():

    try:

        with open(
            os.path.join(CG_ROOT, "cgroup.subtree_control")
        ) as file:

            controllers = file.read().split()

        if "cpu" not in controllers:

            log(
                "CPU controller is not enabled in the "
                "parent cgroup. Refusing live throttling."
            )

            return False

        os.makedirs(CG, exist_ok=True)

        # Do not reuse a cgroup containing unknown processes.
        with open(os.path.join(CG, "cgroup.procs")) as file:
            existing = file.read().split()

        if existing:

            log(
                "PerfSense cgroup already contains processes. "
                "Recover or inspect them before new throttling: "
                + ", ".join(existing)
            )

            return False

        return write(os.path.join(CG, "cpu.max"), LIMIT)

    except OSError as error:

        log(f"Cannot prepare PerfSense cgroup: {error}")
        return False


def move_pid_into_cgroup(pid):

    name = read_process_name(pid)

    if process_is_protected(pid, name):
        return False

    current = read_cgroup_path(pid)

    if current == "/perfsense_ctl":
        return get_record(pid) is not None

    if not allowed_original_cgroup(current):
        log(
            f"Skipping PID {pid}: cgroup is not allowed "
            f"for PerfSense: {current}"
        )
        return False

    original = original_cgroup_for(pid)

    if not original or not allowed_original_cgroup(original):
        log(
            f"Cannot establish safe original cgroup for PID {pid}."
        )
        return False

    target = os.path.normpath(
        os.path.join(CG_ROOT, original.lstrip("/"))
    )

    if not target.startswith(CG_ROOT + "/"):
        log(f"Unsafe original cgroup path for PID {pid}.")
        return False

    if not os.path.isdir(target):
        log(
            f"Original cgroup no longer exists for PID {pid}: "
            f"{target}"
        )
        return False

    # Save recovery information before moving the process.
    if not record_original_cgroup(pid, name, original):
        log(
            f"Cannot safely move PID {pid}: "
            "recovery record could not be saved."
        )
        return False

    if write(os.path.join(CG, "cgroup.procs"), str(pid)):
        return True

    original_cgroups.pop(str(pid), None)
    save_state()

    return False


def throttle(name):

    candidates = pids_named(name)

    if not candidates:
        return 0

    if DRY:

        log(
            f"(dry-run) eligible processes for '{name}': "
            f"{len(candidates)}"
        )

        for pid in candidates:
            log(
                f"(dry-run) would move PID {pid} "
                f"to {CG}"
            )

        log(
            f"(dry-run) would apply CPU quota {LIMIT}"
        )

        return len(candidates)

    if not ensure_cgroup():
        return 0

    moved = 0

    for pid in candidates:

        if move_pid_into_cgroup(pid):
            moved += 1

    return moved


# ---------------- GROUP USAGE ----------------

def group_usage():

    if DRY:
        return None

    try:

        with open(os.path.join(CG, "cpu.stat")) as file:

            for line in file:

                if line.startswith("usage_usec"):
                    return int(line.split()[1])

    except OSError:
        pass

    return None


# ---------------- RECOVERY ----------------

def release():

    """Restore only processes with verified recovery records."""

    if DRY:
        log("(dry-run) recovery is simulated; no cgroups changed.")
        return

    if not os.path.isdir(CG):
        return

    try:

        with open(os.path.join(CG, "cgroup.procs")) as file:
            pids = file.read().split()

    except OSError as error:

        log(f"Could not read PerfSense cgroup: {error}")
        return

    failed = []

    for pid_text in pids:

        pid = int(pid_text)

        record = get_record(pid)

        if not record:
            # Recover only when the parent chain proves the original cgroup.
            inferred_original = original_cgroup_for(pid)
            process_name = read_process_name(pid)

            if (
                inferred_original
                and allowed_original_cgroup(inferred_original)
                and process_name
            ):
                if record_original_cgroup(
                    pid, process_name, inferred_original
                ):
                    record = get_record(pid)

                    if record:
                        log(
                            f"Recovered original cgroup for PID {pid}: "
                            f"{inferred_original}"
                        )

            if not record:
                log(
                    f"Cannot restore PID {pid}: "
                    "no verified recovery record or parent mapping."
                )
                failed.append(pid)
                continue

        original = record.get("cgroup")

        if not allowed_original_cgroup(original):

            log(
                f"Refusing unsafe restore destination for PID {pid}."
            )

            failed.append(pid)
            continue

        target = os.path.normpath(
            os.path.join(CG_ROOT, original.lstrip("/"))
        )

        if not target.startswith(CG_ROOT + "/"):
            failed.append(pid)
            continue

        if not os.path.isdir(target):

            log(
                f"Original cgroup does not exist for PID {pid}: "
                f"{target}"
            )

            failed.append(pid)
            continue

        if not write(
            os.path.join(target, "cgroup.procs"),
            str(pid)
        ):

            failed.append(pid)
            continue

        original_cgroups.pop(str(pid), None)
        save_state()

        log(
            f"RESTORED: PID {pid} to original cgroup "
            f"{original}"
        )

    try:

        with open(os.path.join(CG, "cgroup.procs")) as file:
            remaining = file.read().split()

        if remaining:

            log(
                "Cleanup postponed. Processes remain in "
                f"PerfSense cgroup: {', '.join(remaining)}"
            )

            return

        os.rmdir(CG)

        log("All verified processes restored. PerfSense cgroup removed.")

    except OSError as error:

        log(f"Cleanup note: {error}")

    if failed:
        log(
            f"WARNING: {len(failed)} process(es) require "
            "manual recovery inspection."
        )


# ---------------- MAIN CONTROLLER ----------------

def main():

    if not DRY and os.geteuid() != 0:
        sys.exit("Please run with sudo or use --dry-run.")

    if not DRY and os.path.isdir(CG):

        log("Checking for processes left by an earlier controller run.")
        release()

    log("PerfSense hybrid auto-healing controller started.")
    log(f"CPU threshold: {HOT_PCT}% for {HOT_SECONDS} seconds.")
    log(f"CPU quota: {LIMIT}")
    log(f"Eligible cgroup: {ALLOWED_CGROUP}")
    log("ML anomalies are monitored separately from CPU healing.")
    log("Waiting for live metrics and anomaly detection...")

    hot = 0
    hot_name = ""

    throttled = ""

    tick = 0
    last_use = None
    last_t = 0.0

    ml_alarm_active = False
    last_metric_error = None

    psutil.cpu_percent(None)

    try:

        while True:

            time.sleep(1)

            # ML anomaly detection.
            try:

                hybrid_alarm, metrics = check_anomaly()
                last_metric_error = None

            except Exception as error:

                hybrid_alarm = False

                if str(error) != last_metric_error:

                    log(f"ML metrics unavailable: {error}")
                    last_metric_error = str(error)

            if hybrid_alarm and not ml_alarm_active:

                log(
                    "ML ANOMALY: Persistent abnormal system "
                    "behaviour detected. ML does not trigger throttling."
                )

            ml_alarm_active = hybrid_alarm

            # Identify the busiest eligible process.
            cpu, name = top_process()

            # Monitor an active throttled group.
            if throttled:

                for pid in pids_named(throttled):
                    move_pid_into_cgroup(pid)

                if not pids_named(throttled):

                    log(
                        f"RECOVERED: '{throttled}' finished. "
                        "Restoring original cgroups."
                    )

                    release()

                    throttled = ""
                    hot = 0
                    hot_name = ""
                    tick = 0

                    continue

                tick += 1

                use = group_usage()
                now = time.time()

                if tick % 5 == 0:

                    if use is not None and last_use is not None:

                        elapsed = now - last_t

                        if elapsed > 0:

                            percentage = (
                                (use - last_use)
                                / (elapsed * 10000)
                            )

                            log(
                                f"Throttled group CPU usage: "
                                f"{percentage:.1f}% of one core."
                            )

                    last_use = use
                    last_t = now

                continue

            # CPU-specific overload detection.
            cpu_hot = cpu > HOT_PCT and name != ""

            if cpu_hot and (
                name == hot_name or hot == 0
            ):

                hot += 1
                hot_name = name

            elif cpu_hot:

                hot = 1
                hot_name = name

            else:

                hot = 0
                hot_name = ""

            # Sustained CPU overload triggers healing.
            if hot >= HOT_SECONDS:

                moved = throttle(name)

                if moved > 0:

                    if DRY:

                        log(
                            f"(dry-run) CPU overload detected for "
                            f"'{name}' at {cpu:.1f}%. "
                            f"Would throttle {moved} process(es)."
                        )

                    else:

                        log(
                            f"AUTO-HEALING: '{name}' identified by "
                            f"CPU overload. CPU: {cpu:.1f}%. "
                            f"Throttled {moved} process(es) to 20%."
                        )

                        throttled = name

                        tick = 0
                        last_use = group_usage()
                        last_t = time.time()

                else:

                    log(
                        f"No eligible processes could be throttled "
                        f"for '{name}'."
                    )

                hot = 0
                hot_name = ""

    except KeyboardInterrupt:

        log("Stopping controller...")

    finally:

        release()
        log("Controller stopped.")


if __name__ == "__main__":
    main()
