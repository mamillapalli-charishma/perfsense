// PerfSense agent - Step 1
// Reads real OS metrics from /proc every second, keeps the latest snapshot
// in memory (protected by a mutex), serves it at /metrics for Prometheus,
// and can also save every sample to a CSV file for the ML step.
//
// Only the Go standard library is used, so there is nothing to download.
package main

import (
	"bufio"
	"encoding/csv"
	"flag"
	"fmt"
	"log"
	"net/http"
	"os"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
)

// Snapshot is one reading of the system's "vital signs".
type Snapshot struct {
	Time          time.Time
	CPUPct        float64 // CPU busy percentage
	MemPct        float64 // memory used percentage
	CtxPerSec     float64 // context switches per second
	PgFaultPerSec float64 // page faults per second
	MajFaultSec   float64 // major page faults (needed disk) per second
	Load1         float64 // 1-minute load average
	PSICPU        float64 // % of time tasks waited for CPU (last 10s)
	PSIMem        float64 // % of time tasks waited for memory (last 10s)
	PSIIO         float64 // % of time tasks waited for disk (last 10s)
	DiskReadKBps  float64
	DiskWriteKBps float64
}

// raw holds cumulative counters; subtracting two readings gives a rate.
type raw struct {
	cpuTotal, cpuIdle    float64
	ctxt                 float64
	pgfault, pgmajfault  float64
	sectorsRd, sectorsWr float64
}

var (
	mu     sync.RWMutex // protects latest
	latest Snapshot
)

func main() {
	addr := flag.String("addr", ":9100", "address for the /metrics endpoint")
	interval := flag.Duration("interval", time.Second, "sampling interval")
	csvPath := flag.String("csv", "", "optional CSV file to save samples to")
	label := flag.String("label", "normal", "label written in the CSV (normal, cpu_hog, ...)")
	duration := flag.Duration("duration", 0, "stop after this long (0 = run forever)")
	flag.Parse()

	var w *csv.Writer
	if *csvPath != "" {
		f, err := os.Create(*csvPath)
		if err != nil {
			log.Fatal(err)
		}
		defer f.Close()
		w = csv.NewWriter(f)
		w.Write([]string{"timestamp", "cpu_pct", "mem_pct", "ctx_per_sec",
			"pgfault_per_sec", "majfault_per_sec", "load1", "psi_cpu",
			"psi_mem", "psi_io", "disk_read_kbps", "disk_write_kbps", "label"})
		w.Flush()
	}

	// Collector goroutine: samples /proc on a timer.
	go func() {
		prev := readRaw()
		t := time.NewTicker(*interval)
		defer t.Stop()
		for range t.C {
			cur := readRaw()
			s := buildSnapshot(prev, cur, interval.Seconds())
			prev = cur

			mu.Lock()
			latest = s
			mu.Unlock()

			if w != nil {
				w.Write(s.csvRow(*label))
				w.Flush()
			}
		}
	}()

	// Metrics endpoint for Prometheus.
	http.HandleFunc("/metrics", metricsHandler)
	go func() {
		log.Printf("PerfSense agent running, metrics at http://localhost%s/metrics", *addr)
		if err := http.ListenAndServe(*addr, nil); err != nil {
			log.Fatal(err)
		}
	}()

	if *duration > 0 {
		time.Sleep(*duration)
		log.Println("duration reached, stopping")
		return
	}
	select {} // run forever
}

// ---------- reading /proc ----------

var diskRe = regexp.MustCompile(`^(sd[a-z]+|vd[a-z]+|xvd[a-z]+|nvme[0-9]+n[0-9]+|mmcblk[0-9]+)$`)

func readRaw() raw {
	var r raw

	// /proc/stat: first line "cpu user nice system idle iowait irq softirq steal ..."
	// and a line "ctxt <total context switches>"
	if f, err := os.Open("/proc/stat"); err == nil {
		sc := bufio.NewScanner(f)
		for sc.Scan() {
			fs := strings.Fields(sc.Text())
			if len(fs) < 2 {
				continue
			}
			if fs[0] == "cpu" && len(fs) > 5 {
				var total float64
				for _, v := range fs[1:] {
					n, _ := strconv.ParseFloat(v, 64)
					total += n
				}
				idle, _ := strconv.ParseFloat(fs[4], 64)
				iowait, _ := strconv.ParseFloat(fs[5], 64)
				r.cpuTotal = total
				r.cpuIdle = idle + iowait
			}
			if fs[0] == "ctxt" {
				r.ctxt, _ = strconv.ParseFloat(fs[1], 64)
			}
		}
		f.Close()
	}

	// /proc/vmstat: "pgfault N" and "pgmajfault N"
	if f, err := os.Open("/proc/vmstat"); err == nil {
		sc := bufio.NewScanner(f)
		for sc.Scan() {
			fs := strings.Fields(sc.Text())
			if len(fs) != 2 {
				continue
			}
			switch fs[0] {
			case "pgfault":
				r.pgfault, _ = strconv.ParseFloat(fs[1], 64)
			case "pgmajfault":
				r.pgmajfault, _ = strconv.ParseFloat(fs[1], 64)
			}
		}
		f.Close()
	}

	// /proc/diskstats: sectors read = field 6, sectors written = field 10
	if f, err := os.Open("/proc/diskstats"); err == nil {
		sc := bufio.NewScanner(f)
		for sc.Scan() {
			fs := strings.Fields(sc.Text())
			if len(fs) < 10 || !diskRe.MatchString(fs[2]) {
				continue
			}
			rd, _ := strconv.ParseFloat(fs[5], 64)
			wr, _ := strconv.ParseFloat(fs[9], 64)
			r.sectorsRd += rd
			r.sectorsWr += wr
		}
		f.Close()
	}
	return r
}

func buildSnapshot(prev, cur raw, secs float64) Snapshot {
	s := Snapshot{Time: time.Now()}

	dTotal := cur.cpuTotal - prev.cpuTotal
	dIdle := cur.cpuIdle - prev.cpuIdle
	if dTotal > 0 {
		s.CPUPct = 100 * (dTotal - dIdle) / dTotal
	}
	s.CtxPerSec = (cur.ctxt - prev.ctxt) / secs
	s.PgFaultPerSec = (cur.pgfault - prev.pgfault) / secs
	s.MajFaultSec = (cur.pgmajfault - prev.pgmajfault) / secs
	s.DiskReadKBps = (cur.sectorsRd - prev.sectorsRd) * 512 / 1024 / secs
	s.DiskWriteKBps = (cur.sectorsWr - prev.sectorsWr) * 512 / 1024 / secs

	s.MemPct = readMemPct()
	s.Load1 = readLoad1()
	s.PSICPU = readPSI("cpu")
	s.PSIMem = readPSI("memory")
	s.PSIIO = readPSI("io")
	return s
}

func readMemPct() float64 {
	f, err := os.Open("/proc/meminfo")
	if err != nil {
		return 0
	}
	defer f.Close()
	var total, avail float64
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		fs := strings.Fields(sc.Text())
		if len(fs) < 2 {
			continue
		}
		switch fs[0] {
		case "MemTotal:":
			total, _ = strconv.ParseFloat(fs[1], 64)
		case "MemAvailable:":
			avail, _ = strconv.ParseFloat(fs[1], 64)
		}
	}
	if total == 0 {
		return 0
	}
	return 100 * (total - avail) / total
}

func readLoad1() float64 {
	b, err := os.ReadFile("/proc/loadavg")
	if err != nil {
		return 0
	}
	fs := strings.Fields(string(b))
	if len(fs) == 0 {
		return 0
	}
	v, _ := strconv.ParseFloat(fs[0], 64)
	return v
}

// readPSI reads Pressure Stall Information from /proc/pressure/<name>.
// A line looks like: some avg10=1.23 avg60=0.50 avg300=0.10 total=12345
// It returns avg10 (percent of the last 10s that tasks were stalled),
// or 0 if the kernel does not expose PSI.
func readPSI(name string) float64 {
	f, err := os.Open("/proc/pressure/" + name)
	if err != nil {
		return 0
	}
	defer f.Close()
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		fs := strings.Fields(sc.Text())
		if len(fs) > 1 && fs[0] == "some" {
			for _, kv := range fs[1:] {
				if strings.HasPrefix(kv, "avg10=") {
					v, _ := strconv.ParseFloat(strings.TrimPrefix(kv, "avg10="), 64)
					return v
				}
			}
		}
	}
	return 0
}

// ---------- output ----------

func (s Snapshot) csvRow(label string) []string {
	f := func(v float64) string { return strconv.FormatFloat(v, 'f', 3, 64) }
	return []string{s.Time.Format(time.RFC3339), f(s.CPUPct), f(s.MemPct),
		f(s.CtxPerSec), f(s.PgFaultPerSec), f(s.MajFaultSec), f(s.Load1),
		f(s.PSICPU), f(s.PSIMem), f(s.PSIIO), f(s.DiskReadKBps),
		f(s.DiskWriteKBps), label}
}

// metricsHandler prints the latest snapshot in Prometheus text format.
func metricsHandler(w http.ResponseWriter, r *http.Request) {
	mu.RLock()
	s := latest
	mu.RUnlock()

	g := func(name, help string, v float64) {
		fmt.Fprintf(w, "# HELP %s %s\n# TYPE %s gauge\n%s %f\n", name, help, name, name, v)
	}
	g("perfsense_cpu_percent", "CPU busy percentage", s.CPUPct)
	g("perfsense_mem_percent", "Memory used percentage", s.MemPct)
	g("perfsense_ctx_switches_per_sec", "Context switches per second", s.CtxPerSec)
	g("perfsense_page_faults_per_sec", "Page faults per second", s.PgFaultPerSec)
	g("perfsense_major_faults_per_sec", "Major page faults per second", s.MajFaultSec)
	g("perfsense_load1", "1 minute load average", s.Load1)
	g("perfsense_psi_cpu_avg10", "CPU pressure stall percentage (10s)", s.PSICPU)
	g("perfsense_psi_memory_avg10", "Memory pressure stall percentage (10s)", s.PSIMem)
	g("perfsense_psi_io_avg10", "IO pressure stall percentage (10s)", s.PSIIO)
	g("perfsense_disk_read_kbps", "Disk read KB per second", s.DiskReadKBps)
	g("perfsense_disk_write_kbps", "Disk write KB per second", s.DiskWriteKBps)
}
