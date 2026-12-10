"""End-to-end test against a running Worker (wrangler dev --local: real D1 + R2 emulation) and the
GitHub API mock. Run via scripts/e2e.sh; skipped when QUANTLAB_E2E_URL is not set."""
import json
import os
import time

import pytest
import requests

from quantlab.cloud import ApiBackend, StateConflict
from quantlab.data.store import CandleStore
from quantlab.data.validate import validate_candles
from quantlab.research.cycle import run_research
from quantlab.config import validate
from quantlab.synthetic import synthetic_m1

URL = os.environ.get("QUANTLAB_E2E_URL")
pytestmark = pytest.mark.skipif(not URL, reason="QUANTLAB_E2E_URL not set (run scripts/e2e.sh)")
ADMIN = {"Authorization": "Bearer test-admin-token"}


def api(method, path, **kw):
    return requests.request(method, URL + path, headers={**ADMIN, **kw.pop("headers", {})}, timeout=30, **kw)


def test_health_and_auth():
    assert requests.get(URL + "/api/health").json()["paper_only"] is True
    assert requests.get(URL + "/api/config").status_code == 401
    assert requests.get(URL + "/api/config", headers={"Authorization": "Bearer wrong"}).status_code == 401
    # engine token cannot use dashboard routes and vice versa
    assert requests.get(URL + "/api/config", headers={"Authorization": "Bearer test-engine-token"}).status_code == 401
    assert requests.get(URL + "/api/engine/config", headers=ADMIN).status_code == 401


def test_config_validation_versioning_restore():
    r = api("PUT", "/api/config", json={"config": {"capital": {"risk_per_trade_pct": 2}}})
    assert r.status_code == 422 and "risk_per_trade_pct" in r.json()["error"]
    r = api("PUT", "/api/config", json={"config": {"instruments": ["NAS100"]}, "note": "e2e"})
    assert r.status_code == 200
    v1 = r.json()["version"]
    v2 = api("PUT", "/api/config", json={"config": {"instruments": ["NAS100", "US30"]}}).json()["version"]
    assert v2 == v1 + 1
    hist = api("GET", "/api/config/history").json()["versions"]
    assert hist[0]["version"] == v2
    r = api("POST", "/api/config/restore", json={"version": v1}).json()
    assert r["version"] == v2 + 1 and r["config"]["instruments"] == ["NAS100"]
    eng = requests.get(URL + "/api/engine/config", headers={"Authorization": "Bearer test-engine-token"}).json()
    assert eng["version"] == r["version"]


def test_engine_pipeline_through_worker(tmp_path):
    b = ApiBackend(URL, "test-engine-token")
    cfg = validate(b.get_config()["config"])
    cfg["research"]["max_candidates_per_category"] = 3
    cfg["research_type"] = "independent"
    st = CandleStore(b, tmp_path / "cache")
    m1 = synthetic_m1(days=70, seed=5, start="2024-03-01")
    for (y, m), g in m1.groupby([m1.index.year, m1.index.month]):
        clean, q = validate_candles(g, "NAS100")
        st.save_month("NAS100", y, m, clean, True, q.to_dict())
    # R2 roundtrip from a cold cache
    st2 = CandleStore(b, tmp_path / "cold")
    assert len(st2.load_month("NAS100", 2024, 3)) == len(m1[m1.index.month == 3])
    run = run_research(b, cfg, 1, "e2e-research-1", m1={"NAS100": m1}, use_llm=False)
    assert api("GET", "/api/records/research_runs").json()["records"][0]["id"] == "e2e-research-1"
    strategies = api("GET", "/api/strategies").json()["records"]
    assert strategies and all(s["status"] in ("validated", "rejected") for s in strategies)
    wf = api("GET", "/api/workflows/e2e-research-1?").json()["run"]
    assert wf["status"] == "completed" and wf["progress_pct"] == 100.0
    # report download through the dashboard route
    r = api("GET", "/api/files/reports/research/e2e-research-1.md")
    assert r.status_code == 200 and r.text.startswith("# Research report")
    assert api("GET", "/api/files/candles/dukascopy/NAS100/manifest.json").status_code == 403  # not exposed
    # approval rules: rejected strategies need an explicit override
    s = strategies[0]
    if s["status"] == "rejected":
        assert api("POST", f"/api/strategies/{s['id']}/approve", json={}).status_code == 422
    r = api("POST", f"/api/strategies/{s['id']}/approve", json={"acknowledge_unvalidated": True, "note": "e2e"})
    assert r.status_code == 200 and s["id"] in api("GET", "/api/config").json()["config"]["trading"]["approved_strategies"]
    assert api("GET", f"/api/strategies/{s['id']}").json()["status"] == "approved"


def test_trades_filters_csv_and_paper_state():
    b = ApiBackend(URL, "test-engine-token")
    trades = [{"id": f"e2e-t{i}", "mode": "paper", "strategy_id": "s1", "instrument": "NAS100" if i % 2 else "US30",
               "entry_time": f"2024-05-{10 + i:02d}T10:00:00+00:00", "net_pnl": 5.0 if i % 3 else -4.0, "realized_r": 0.5,
               "entry_explanation": "=HYPERLINK(evil)"} for i in range(6)]
    b.upsert("trades", trades)
    b.upsert("trades", trades)  # idempotent
    allp = api("GET", "/api/trades?mode=paper&strategy_id=s1").json()
    assert allp["total"] == 6
    assert api("GET", "/api/trades?strategy_id=s1&outcome=loss").json()["total"] == 2
    assert api("GET", "/api/trades?strategy_id=s1&instrument=US30&from=2024-05-11").json()["total"] == 2
    csv = api("GET", "/api/trades.csv?strategy_id=s1").text
    assert csv.count("\n") == 6 and "'=HYPERLINK" in csv
    v = b.get_paper_state()["version"]
    v2 = b.put_paper_state({"balance": 1000}, v)
    with pytest.raises(StateConflict):
        b.put_paper_state({"balance": 999}, v)
    assert b.get_paper_state() == {"version": v2, "state": {"balance": 1000}}


def test_dispatch_status_duplicate_cancel_failure():
    bad = api("POST", "/api/workflows/research/dispatch", json={"inputs": {"risk_pct": "2"}})
    assert bad.status_code == 422
    assert api("POST", "/api/workflows/research/dispatch", json={"inputs": {"evil": "x"}}).status_code == 422
    assert api("POST", "/api/workflows/deploy/dispatch", json={"inputs": {}}).status_code == 404
    r = api("POST", "/api/workflows/research/dispatch", json={"inputs": {"instruments": "NAS100", "research_type": "ict"}})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["github_run_id"] and d["html_url"].startswith("https://github.com/") and d["request_id"].startswith("research-")
    dup = api("POST", "/api/workflows/research/dispatch", json={"inputs": {}})
    assert dup.status_code == 409
    log = [json.loads(x) for x in open(os.environ["MOCK_GH_LOG"]).read().splitlines()]
    sent = [x for x in log if x["path"].endswith("research.yml/dispatches")][-1]
    assert sent["auth"] == "Bearer test-gh-token" and sent["body"]["inputs"]["request_id"] == d["request_id"]
    assert sent["body"]["return_run_details"] is True
    runs = api("GET", "/api/workflows").json()["runs"]
    assert any(x["request_id"] == d["request_id"] and x["status"] == "running" for x in runs)
    c = api("POST", f"/api/workflows/{d['request_id']}/cancel")
    assert c.status_code == 200
    assert api("GET", f"/api/workflows/{d['request_id']}").json()["run"]["status"] == "cancelled"
    # failing run (mock hook) is surfaced as failed with an error
    f = api("POST", "/api/workflows/collect/dispatch", json={"inputs": {"instruments": "US500"}}).json()
    run = api("GET", f"/api/workflows/{f['request_id']}").json()["run"]
    assert run["status"] == "failed" and "failure" in run["error"]


def test_paper_start_stop_and_overview():
    r = api("POST", "/api/paper/start").json()
    assert r["paper_enabled"] is True and r["run"]["status"] == "dispatched"
    r2 = api("POST", "/api/paper/stop").json()
    assert r2["paper_enabled"] is False
    ov = api("GET", "/api/overview").json()
    assert {"paper", "recent_trades", "workflows", "latest_research", "coverage", "best_strategy", "equity"} <= set(ov)
    assert api("GET", "/api/audit").json()["entries"]


def test_cors_only_for_allowed_origin():
    ok = requests.options(URL + "/api/config", headers={"Origin": "http://localhost:8080"})
    assert ok.headers.get("Access-Control-Allow-Origin") == "http://localhost:8080"
    no = requests.options(URL + "/api/config", headers={"Origin": "https://evil.example.com"})
    assert "Access-Control-Allow-Origin" not in no.headers


def test_large_objects_chunked_in_d1():
    b = ApiBackend(URL, "test-engine-token")
    blob = os.urandom(1_300_000)  # base64 ~1.73 M chars -> 4 parts
    b.put_object("candles/test/big.parquet", blob)
    assert b.get_object("candles/test/big.parquet") == blob
    b.put_object("candles/test/big.parquet", blob[:1000])  # shrinking removes stale parts
    assert b.get_object("candles/test/big.parquet") == blob[:1000]
    text = json.dumps([{"i": i, "note": "é" * 20} for i in range(30000)]).encode()
    b.put_object("reports/test/big.json", text, "application/json")
    assert b.get_object("reports/test/big.json") == text
    r = api("GET", "/api/files/reports/test/big.json")
    assert r.status_code == 200 and r.content == text
