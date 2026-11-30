"""
Sends requests to the demo app one after another and prints latency numbers.

Run:  python3 app/loadtest.py 15        (15 = seconds to run, default 15)
"""
import sys
import time
import urllib.request

URL = "http://localhost:8080"
seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 15.0

lat = []
end = time.time() + seconds
while time.time() < end:
    t = time.perf_counter()
    try:
        urllib.request.urlopen(URL, timeout=10).read()
    except Exception as e:
        sys.exit(f"Could not reach {URL}: {e}\nIs 'python3 app/app.py' running?")
    lat.append((time.perf_counter() - t) * 1000)

lat.sort()


def pct(p):
    return lat[min(len(lat) - 1, int(len(lat) * p / 100))]


print(f"requests: {len(lat)}")
print(f"p50: {pct(50):.1f} ms   p95: {pct(95):.1f} ms   p99: {pct(99):.1f} ms   max: {lat[-1]:.1f} ms")
