"""
Tiny web app for the PerfSense demo (the 'protected application').
Each request does a little CPU work so slowdowns are easy to measure.

Run:  python3 app/app.py        then open http://localhost:8080
"""
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        start = time.perf_counter()
        total = 0
        for i in range(300_000):      # about 10-20 ms of CPU work
            total += i * i
        body = json.dumps({"ok": True, "work_ms": round((time.perf_counter() - start) * 1000, 1)})
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):  # keep the terminal quiet
        pass


if __name__ == "__main__":
    print("App running at http://localhost:8080  (Ctrl+C to stop)")
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
