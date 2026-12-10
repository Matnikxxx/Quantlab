"""Persistence backends used by the engine.

ApiBackend   -> the Cloudflare Worker (D1 for records and objects). Used in GitHub Actions.
LocalBackend -> a directory on disk. Used for tests and offline development.

Both expose the same methods. All record writes are idempotent upserts keyed by `id`.
The engine token only grants the /api/engine/* routes; it cannot change user config.
"""
from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from urllib.parse import quote

import requests

RECORD_KINDS = {"strategies", "trades", "experiments", "research_runs", "replays", "reports",
                "coverage", "equity", "events", "orders"}


class BackendError(RuntimeError):
    pass


class StateConflict(BackendError):
    pass


class LocalBackend:
    def __init__(self, root):
        self.root = Path(root)
        (self.root / "objects").mkdir(parents=True, exist_ok=True)
        (self.root / "records").mkdir(parents=True, exist_ok=True)

    # --- config
    def get_config(self) -> dict:
        p = self.root / "config.json"
        return json.loads(p.read_text()) if p.exists() else {"version": 0, "config": {}}

    def set_config(self, cfg: dict):  # test/dev helper; production config is edited in the dashboard
        cur = self.get_config()
        (self.root / "config.json").write_text(json.dumps({"version": cur["version"] + 1, "config": cfg}))

    # --- objects (D1 via the Worker)
    def put_object(self, key: str, data: bytes, content_type: str = "application/octet-stream"):
        p = self.root / "objects" / key
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def get_object(self, key: str) -> bytes | None:
        p = self.root / "objects" / key
        return p.read_bytes() if p.exists() else None

    # --- records (D1)
    def _load(self, kind):
        p = self.root / "records" / f"{kind}.json"
        return json.loads(p.read_text()) if p.exists() else {}

    def upsert(self, kind: str, records: list[dict]):
        if kind not in RECORD_KINDS:
            raise BackendError(f"unknown record kind {kind}")
        cur = self._load(kind)
        for r in records:
            cur[str(r["id"])] = r
        (self.root / "records" / f"{kind}.json").write_text(json.dumps(cur, default=str))

    def query(self, kind: str, **filters) -> list[dict]:
        rows = list(self._load(kind).values())
        return [r for r in rows if all(r.get(k) == v for k, v in filters.items())]

    # --- workflow progress
    def workflow_update(self, run_key: str, **fields):
        self.upsert("events", [{"id": f"wf:{run_key}:{time.time_ns()}", "run_key": run_key, **fields}])
        p = self.root / "workflows.json"
        cur = json.loads(p.read_text()) if p.exists() else {}
        cur.setdefault(run_key, {}).update(fields)
        p.write_text(json.dumps(cur, default=str))

    # --- paper state with optimistic concurrency
    def get_paper_state(self) -> dict:
        p = self.root / "paper_state.json"
        return json.loads(p.read_text()) if p.exists() else {"version": 0, "state": None}

    def put_paper_state(self, state: dict, expected_version: int) -> int:
        cur = self.get_paper_state()
        if cur["version"] != expected_version:
            raise StateConflict(f"paper state version {cur['version']} != expected {expected_version}")
        (self.root / "paper_state.json").write_text(json.dumps({"version": expected_version + 1, "state": state}, default=str))
        return expected_version + 1


class ApiBackend:
    def __init__(self, base_url: str, token: str, timeout: float = 60, retries: int = 4):
        self.base = base_url.rstrip("/")
        self.http = requests.Session()
        self.http.headers["Authorization"] = f"Bearer {token}"
        self.timeout, self.retries = timeout, retries

    def _req(self, method, path, ok=(200,), **kw):
        last = None
        for attempt in range(self.retries + 1):
            try:
                r = self.http.request(method, self.base + path, timeout=self.timeout, **kw)
                if r.status_code < 500 and r.status_code != 429:  # retry only transient errors
                    return r
                last = BackendError(f"{method} {path} -> HTTP {r.status_code}: {r.text[:300]}")
            except requests.RequestException as ex:
                last = ex
            time.sleep(min(30, 2 ** attempt))
        raise BackendError(str(last))

    def get_config(self) -> dict:
        r = self._req("GET", "/api/engine/config")
        if r.status_code != 200:
            raise BackendError(f"config fetch failed: HTTP {r.status_code} {r.text[:200]}")
        return r.json()

    def put_object(self, key, data, content_type="application/octet-stream"):
        # objects live in D1 as text: binary payloads (Parquet) travel base64-encoded
        text = content_type.startswith("text/") or content_type == "application/json"
        r = self._req("PUT", "/api/engine/objects/" + quote(key), data=data if text else base64.b64encode(data),
                      headers={"content-type": "text/plain; charset=utf-8", "x-content-type": content_type,
                               "x-encoding": "utf8" if text else "base64"})
        if r.status_code != 200:
            raise BackendError(f"object put failed {key}: HTTP {r.status_code} {r.text[:200]}")

    def get_object(self, key):
        r = self._req("GET", "/api/engine/objects/" + quote(key))
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise BackendError(f"object get failed {key}: HTTP {r.status_code}")
        return base64.b64decode(r.content) if r.headers.get("x-encoding") == "base64" else r.content

    def upsert(self, kind, records):
        # small batches: the Worker free plan has a 10 ms CPU budget per request
        for i in range(0, len(records), 50):
            body = json.dumps({"kind": kind, "records": records[i:i + 50]}, default=str)
            r = self._req("POST", "/api/engine/records", data=body, headers={"content-type": "application/json"})
            if r.status_code != 200:
                raise BackendError(f"upsert {kind} failed: HTTP {r.status_code} {r.text[:300]}")

    def query(self, kind, **filters):
        out, offset = [], 0
        while True:
            r = self._req("GET", "/api/engine/records", params={"kind": kind, **filters, "limit": 1000, "offset": offset})
            if r.status_code != 200:
                raise BackendError(f"query {kind} failed: HTTP {r.status_code}")
            d = r.json()
            out += d["records"]
            offset += len(d["records"])
            if not d["records"] or offset >= d["total"]:
                return out

    def workflow_update(self, run_key, **fields):
        r = self._req("POST", "/api/engine/workflow", data=json.dumps({"run_key": run_key, **fields}, default=str),
                      headers={"content-type": "application/json"})
        if r.status_code != 200:
            raise BackendError(f"workflow update failed: HTTP {r.status_code} {r.text[:200]}")

    def get_paper_state(self):
        r = self._req("GET", "/api/engine/paper-state")
        if r.status_code != 200:
            raise BackendError(f"paper state fetch failed: HTTP {r.status_code}")
        return r.json()

    def put_paper_state(self, state, expected_version):
        r = self._req("PUT", "/api/engine/paper-state", ok=(200, 409),
                      data=json.dumps({"expected_version": expected_version, "state": state}, default=str),
                      headers={"content-type": "application/json"})
        if r.status_code == 409:
            raise StateConflict(r.text)
        if r.status_code != 200:
            raise BackendError(f"paper state put failed: HTTP {r.status_code} {r.text[:200]}")
        return r.json()["version"]


def from_env():
    import os
    url, tok = os.environ.get("QUANTLAB_API_URL"), os.environ.get("QUANTLAB_ENGINE_TOKEN")
    if url and tok:
        return ApiBackend(url, tok)
    return LocalBackend(os.environ.get("QUANTLAB_LOCAL_DIR", ".quantlab"))
