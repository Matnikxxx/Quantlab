import json
import re
from datetime import date
from pathlib import Path

import pytest

from quantlab import cli
from quantlab.cloud import LocalBackend
from quantlab.data.store import CandleStore
from quantlab.data.validate import validate_candles
from quantlab.synthetic import synthetic_m1

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def seeded(tmp_path, monkeypatch):
    b = LocalBackend(tmp_path / "b")
    b.set_config({"instruments": ["NAS100"], "research_type": "independent", "research": {"history_start": "2024-03-01",
                  "history_end": "2024-06-30", "max_candidates_per_category": 3}})
    st = CandleStore(b, tmp_path / "c")
    m1 = synthetic_m1(days=120, seed=31, start="2024-03-01")
    for (y, m), g in m1.groupby([m1.index.year, m1.index.month]):
        clean, q = validate_candles(g, "NAS100")
        st.save_month("NAS100", y, m, clean, True, q.to_dict())
    monkeypatch.setenv("QUANTLAB_LOCAL_DIR", str(tmp_path / "b"))
    monkeypatch.delenv("QUANTLAB_API_URL", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return b, tmp_path / "c"


def test_cli_research_backtest_replay_report(seeded):
    b, cache = seeded
    assert cli.main(["research", "--no-llm", "--request-id", "req-1", "--cache-dir", str(cache)]) == 0
    wf = json.loads((Path(b.root) / "workflows.json").read_text())["req-1"]
    assert wf["status"] == "completed" and wf["config_version"] == 1 and wf["workflow"] == "research"
    sid = b.query("strategies")[0]["id"]
    assert cli.main(["backtest", "--strategies", sid, "--request-id", "req-2", "--cache-dir", str(cache)]) == 0
    assert cli.main(["replay", "--strategy", sid, "--instrument", "NAS100", "--date", "2024-05-15", "--session", "london",
                     "--request-id", "req-3", "--cache-dir", str(cache)]) == 0
    assert b.query("replays")[0]["status"] in ("traded", "no_trade", "signals_without_fills")
    assert cli.main(["report", "--strategies", sid, "--request-id", "req-4", "--cache-dir", str(cache)]) == 0
    kinds = {r["kind"] for r in b.query("reports")}
    assert {"research", "trades", "strategy", "backtest", "comparison", "simulation"} <= kinds


def test_cli_override_not_persisted_and_invalid_rejected(seeded):
    b, cache = seeded
    assert cli.main(["research", "--no-llm", "--risk-pct", "3", "--request-id", "bad", "--cache-dir", str(cache)]) == 2
    wf = json.loads((Path(b.root) / "workflows.json").read_text())["bad"]
    assert wf["status"] == "failed" and "risk_per_trade_pct" in wf["error"]
    assert b.get_config()["config"].get("capital") is None  # saved config untouched


def test_cli_research_without_data_fails_cleanly(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANTLAB_LOCAL_DIR", str(tmp_path))
    assert cli.main(["research", "--no-llm", "--request-id", "nodata", "--cache-dir", str(tmp_path / "c")]) == 1
    wf = json.loads((tmp_path / "workflows.json").read_text())["nodata"]
    assert wf["status"] == "failed" and "No historical candles" in wf["error"]


# ----------------------------------------------------------------------------- paper-only guarantees
FORBIDDEN = [r"place_?order", r"submit_?order", r"create_?order", r"order_send", r"market_order\(", r"/v3/accounts/.+/orders",
             r"api\.alpaca", r"ib_insync", r"\bccxt\b", r"oanda", r"fxcm", r"binance", r"import metatrader5",
             r"live_trading", r"real_money", r"broker_api"]
CODE = [p for d in ("engine/quantlab", "worker/src", "dashboard", ".github/workflows") if (ROOT / d).exists()
        for p in (ROOT / d).rglob("*") if p.suffix in (".py", ".js", ".html", ".yml", ".yaml", ".toml")]


def test_no_order_placement_code_anywhere():
    assert CODE, "no code scanned"
    hits = []
    for p in CODE:
        txt = p.read_text(errors="ignore")
        for pat in FORBIDDEN:
            for m in re.finditer(pat, txt, re.I):
                hits.append(f"{p.relative_to(ROOT)}: {m.group(0)}")
    assert not hits, hits


def test_only_known_external_hosts():
    allowed = {"datafeed.dukascopy.com", "api.twelvedata.com", "api.github.com", "github.com", "api.anthropic.com", "api.cloudflare.com",
               "www.w3.org", "localhost", "127.0.0.1", "example.com", "example.workers.dev", "claude.com"}
    hosts = set()
    for p in CODE:
        hosts |= set(re.findall(r"https?://([a-zA-Z0-9.\-]+)", p.read_text(errors="ignore")))
    unknown = {h for h in hosts if h not in allowed and not h.endswith(".workers.dev") and not h.endswith(".pages.dev")}
    assert not unknown, unknown


def test_engine_execution_paths_have_no_network():
    for mod in ("backtest/engine.py", "paper.py", "replay.py", "analytics/simulator.py"):
        txt = (ROOT / "engine/quantlab" / mod).read_text()
        assert not re.search(r"^\s*(import requests|from requests|import urllib|import http)", txt, re.M), mod
    from quantlab import PAPER_ONLY
    assert PAPER_ONLY is True
