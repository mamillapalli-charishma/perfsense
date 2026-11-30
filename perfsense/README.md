# PerfSense - starter (weeks 1 to 6)

```
perfsense/
  agent/main.go          Go agent: reads /proc, serves /metrics, saves CSV
  agent/go.mod
  scripts/collect.sh     runs the agent + stress-ng and saves a labelled CSV
  ml/train_anomaly.py    Isolation Forest anomaly detector
  ml/make_fake_data.py   fake data, only to test the ML before real data
  data/                  CSV files go here
```

Use a real Ubuntu 24.04 machine or VM. WSL2 works for the Go and ML parts,
but `/proc/pressure` and `bpftrace` may be missing there.

## Step 0 - set up tools (once)

```bash
sudo apt update
sudo apt install -y golang-go stress-ng git curl bpftrace \
    linux-tools-common linux-tools-generic python3-pip python3-venv

go version              # should print go1.22 or newer
cat /proc/pressure/cpu  # if this file is missing, PSI columns will read 0
```

Python environment:

```bash
cd perfsense
python3 -m venv .venv
source .venv/bin/activate
pip install pandas numpy scikit-learn matplotlib
```

## Step 1 - build and run the agent

```bash
cd agent
go vet ./...                              # checks for mistakes
go build -o ../bin/perfsense-agent .
cd ..
./bin/perfsense-agent
```

In a second terminal:

```bash
curl -s localhost:9100/metrics | grep perfsense_cpu
```

You should see `perfsense_cpu_percent` with a small number.

## Step 2 - see it react to a real problem

Keep the agent running. In a third terminal:

```bash
stress-ng --cpu 4 --timeout 30s
watch -n 1 "curl -s localhost:9100/metrics | grep -E 'cpu_percent|psi_cpu|ctx_switches'"
```

CPU percent, context switches and CPU pressure (PSI) should all jump, then
fall back after 30 seconds. Take a screenshot: it is your first result.

Also try memory and disk:

```bash
stress-ng --vm 2 --vm-bytes 70% --timeout 30s
stress-ng --hdd 2 --timeout 30s
```

## Step 3 - collect a labelled dataset

Stop the agent (Ctrl+C), then:

```bash
chmod +x scripts/collect.sh
./scripts/collect.sh normal   300                 # 5 min, do nothing heavy
./scripts/collect.sh cpu_hog  120 --cpu 4
./scripts/collect.sh mem_hog  120 --vm 2 --vm-bytes 70%
./scripts/collect.sh disk_hog 120 --hdd 2
ls -l data/
head -3 data/cpu_hog.csv
```

Tip: collect `normal` while you browse or edit code, so "normal" includes
everyday activity. Collect it twice at different times if you can.

## Step 4 - detect anomalies with ML

```bash
python ml/train_anomaly.py
```

Output is a table: the share of samples flagged in each run. You want a low
number for `normal (test)` (false alarms) and high numbers for the faults.

No real data yet? Test the pipeline first:

```bash
python ml/make_fake_data.py
python ml/train_anomaly.py
rm data/*.csv      # delete the fake files before real collection
```

## Step 5 - save your work

```bash
git init
printf "bin/\n.venv/\ndata/\n" > .gitignore
git add . && git commit -m "PerfSense step 1: agent, dataset script, anomaly model"
```

## Preview of week 4: run-queue latency with bpftrace

How long a process waits to get a CPU after it is ready to run:

```bash
sudo bpftrace -e '
tracepoint:sched:sched_wakeup { @ts[args->pid] = nsecs; }
tracepoint:sched:sched_switch /@ts[args->next_pid]/ {
  @runq_us = hist((nsecs - @ts[args->next_pid]) / 1000);
  delete(@ts[args->next_pid]);
}'
```

Press Ctrl+C after 20 seconds to print the histogram. Run `stress-ng --cpu 8`
in another terminal and compare: the waits get longer under CPU pressure.

## Common problems

| Problem | Fix |
|---|---|
| `go: command not found` | Redo Step 0, then open a new terminal |
| PSI columns all 0 | `/proc/pressure` is missing on your kernel, use a real Ubuntu VM |
| `stress-ng: command not found` | `sudo apt install stress-ng` |
| `data/normal.csv not found` | Run `collect.sh normal 300` first |
| Port already in use | Run the agent with `-addr :9101` |
