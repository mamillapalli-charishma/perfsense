"""
PerfSense controller - Step 21.

Every second it looks at all running processes. If one (not on the
protected list) keeps using more than HOT_PCT of a CPU core for HOT_SECONDS
in a row, the controller moves every process with that name into a cgroup
limited to 20% of one core. When those processes finish, the group is removed.

Run (needs root to write to /sys/fs/cgroup):
    sudo .venv/bin/python controller/controller.py
Test the detection without touching cgroups:
    python controller/controller.py --dry-run
"""
import os
import sys
import time

import psutil

CG = "/sys/fs/cgroup/perfsense_ctl"
ROOT_PROCS = "/sys/fs/cgroup/cgroup.procs"
HOT_PCT = 80.0          # one process above this (percent of one core) = hot
HOT_SECONDS = 3         # ... for this many seconds in a row
LIMIT = "20000 100000"  # 20 ms of CPU in every 100 ms = 20% of one core
PROTECTED = {"systemd", "init", "sshd", "bash", "sh", "sudo", "python", "python3",
             "node", "perfsense-agent", "wsl", "wslservice", "login"}

DRY = "--dry-run" in sys.argv


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def write(path, text):
    if DRY:
        log(f"  (dry-run) would write '{text}' to {path}")
        return True
    try:
        with open(path, "w") as f:
            f.write(text)
        return True
    except OSError as e:
        log(f"  could not write to {path}: {e}")
        return False


def top_process():
    """Return (cpu_percent, name) of the busiest unprotected process."""
    best = (0.0, "")
    me = os.getpid()
    for p in psutil.process_iter(["pid", "name"]):
        name = p.info["name"] or ""
        if p.info["pid"] == me or name in PROTECTED:
            continue
        try:
            cpu = p.cpu_percent(None)  # first call per process returns 0, that is fine
        except psutil.Error:
            continue
        if cpu > best[0]:
            best = (cpu, name)
    return best


def pids_named(name):
    return [p.info["pid"] for p in psutil.process_iter(["pid", "name"])
            if p.info["name"] == name]


def group_usage():
    """Total CPU time (microseconds) used so far by our cgroup, or None."""
    try:
        with open(f"{CG}/cpu.stat") as f:
            for line in f:
                if line.startswith("usage_usec"):
                    return int(line.split()[1])
    except OSError:
        pass
    return None


def throttle(name):
    if not DRY:
        os.makedirs(CG, exist_ok=True)
    write(f"{CG}/cpu.max", LIMIT)
    moved = 0
    for pid in pids_named(name):
        if write(f"{CG}/cgroup.procs", str(pid)):
            moved += 1
    return moved


def release():
    """Move everything back to the root group and remove ours."""
    if DRY or not os.path.isdir(CG):
        return
    try:
        with open(f"{CG}/cgroup.procs") as f:
            for pid in f.read().split():
                write(ROOT_PROCS, pid)
        os.rmdir(CG)
    except OSError as e:
        log(f"  cleanup note: {e}")


def main():
    if not DRY and os.geteuid() != 0:
        sys.exit("Please run with sudo (or use --dry-run).")
    if not DRY:
        write("/sys/fs/cgroup/cgroup.subtree_control", "+cpu +memory")

    log(f"PerfSense controller running. Alarm: one process above {HOT_PCT:.0f}% of a core "
        f"for {HOT_SECONDS}s. Ctrl+C to stop.")
    hot, hot_name, throttled = 0, "", ""
    tick, last_use, last_t = 0, None, 0.0
    psutil.cpu_percent(None)
    try:
        while True:
            time.sleep(1)
            cpu, name = top_process()

            if throttled:
                if not pids_named(throttled):
                    log(f"RECOVERED: '{throttled}' has finished, removing the limit.")
                    release()
                    throttled = ""
                    continue
                if not DRY:
                    for pid in pids_named(throttled):  # also catch processes started later
                        write(f"{CG}/cgroup.procs", str(pid))
                tick += 1
                use, now = group_usage(), time.time()
                if tick % 5 == 0:
                    if use is not None and last_use is not None:
                        pct = (use - last_use) / ((now - last_t) * 10000)
                        log(f"  throttled group is using {pct:.0f}% of one core")
                    last_use, last_t = use, now
                continue

            if cpu > HOT_PCT and (name == hot_name or hot == 0):
                hot, hot_name = hot + 1, name
            else:
                hot, hot_name = (1, name) if cpu > HOT_PCT else (0, "")

            if hot >= HOT_SECONDS:
                n = throttle(hot_name)
                log(f"ALERT: '{hot_name}' used {cpu:.0f}% CPU for {hot}s. "
                    f"Throttled {n} process(es) to 20% of one core.")
                throttled, hot, hot_name = hot_name, 0, ""
                tick, last_use, last_t = 0, group_usage(), time.time()
    except KeyboardInterrupt:
        pass
    finally:
        release()
        log("Controller stopped.")


if __name__ == "__main__":
    main()
