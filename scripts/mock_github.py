"""Minimal stand-in for the GitHub Actions REST API, used only by the local end-to-end test.

Implements: POST .../actions/workflows/{file}/dispatches (200 + run details), GET .../actions/runs/{id},
POST .../actions/runs/{id}/cancel. Records every request to $MOCK_GH_LOG (JSON lines).
"""
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RUNS = {}
LOG = os.environ.get("MOCK_GH_LOG", "mock_github.log")


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj=None):
        body = json.dumps(obj).encode() if obj is not None else b""
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _log(self, payload=None):
        with open(LOG, "a") as f:
            f.write(json.dumps({"method": self.command, "path": self.path, "auth": self.headers.get("Authorization"),
                                "body": payload}) + "\n")

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        payload = json.loads(self.rfile.read(n) or b"{}")
        self._log(payload)
        if self.headers.get("Authorization") != "Bearer test-gh-token":
            return self._send(401, {"message": "Bad credentials"})
        m = re.match(r"^/repos/o/r/actions/workflows/([\w.\-]+)/dispatches$", self.path)
        if m:
            rid = 1000 + len(RUNS)
            RUNS[rid] = {"id": rid, "status": "in_progress", "conclusion": None, "workflow": m.group(1),
                         "html_url": f"https://github.com/o/r/actions/runs/{rid}", "inputs": payload.get("inputs")}
            if payload.get("inputs", {}).get("instruments") == "US500":   # test hook: simulate a failing run
                RUNS[rid].update(status="completed", conclusion="failure")
            return self._send(200, {"workflow_run_id": rid, "run_url": f"https://api.github.com/repos/o/r/actions/runs/{rid}",
                                    "html_url": RUNS[rid]["html_url"]})
        m = re.match(r"^/repos/o/r/actions/runs/(\d+)/cancel$", self.path)
        if m and int(m.group(1)) in RUNS:
            RUNS[int(m.group(1))].update(status="completed", conclusion="cancelled")
            return self._send(202, {})
        self._send(404, {"message": "Not Found"})

    def do_GET(self):
        self._log()
        m = re.match(r"^/repos/o/r/actions/runs/(\d+)$", self.path)
        if m and int(m.group(1)) in RUNS:
            return self._send(200, RUNS[int(m.group(1))])
        self._send(404, {"message": "Not Found"})


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1] if len(sys.argv) > 1 else 8790)), H).serve_forever()
