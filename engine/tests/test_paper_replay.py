from datetime import date

import pandas as pd
import pytest

from quantlab.cloud import LocalBackend, StateConflict
from quantlab.config import validate
from quantlab.paper import run_paper
from quantlab.replay import replay
from quantlab.strategy.spec import validate_spec
from quantlab.synthetic import synthetic_m1

SPEC = {"id": "paper-test", "name": "paper test", "category": "independent", "direction": "long", "version": 1,
        "instruments": ["NAS100"], "execution_tf": "5m", "sessions": ["london", "newyork"],
        "entry": {"type": "market", "conditions": [{"f": "breakout_up20", "op": "==", "v": 1}]},
        "stop": {"type": "atr", "mult": 1.0}, "targets": [{"r": 1.0, "frac": 0.5}, {"r": 2.0, "frac": 0.5}],
        "breakeven_after_tp1": True, "max_hold_bars": 24}


def setup(tmp_path, enabled=True):
    b = LocalBackend(tmp_path)
    spec = validate_spec(SPEC)
    b.upsert("strategies", [{"id": "paper-test@v1", "strategy_id": "paper-test", "version": 1, "status": "approved", "spec": spec}])
    cfg = validate({"instruments": ["NAS100"], "trading": {"paper_enabled": enabled, "approved_strategies": ["paper-test@v1"]}})
    return b, cfg


M1 = synthetic_m1(days=20, seed=21, start="2024-06-03")


def expected_balance(b):
    st = b.get_paper_state()["state"]
    partial = sum(f["pnl"] for p in st["positions"] for f in p["fills"])  # realised partial exits of open positions
    return 1000 + sum(t["net_pnl"] for t in b.query("trades")) + partial


def window(end):
    return {"NAS100": M1[M1.index < end]}


def test_first_run_does_not_backfill_then_trades_forward(tmp_path):
    b, cfg = setup(tmp_path)
    t0 = pd.Timestamp("2024-06-10 12:00", tz="UTC")
    r1 = run_paper(b, cfg, 1, "r1", now=t0, m1=window(t0))
    assert r1["status"] == "ok" and r1["new_trades"] == 0 and r1["open_positions"] == 0
    t1 = pd.Timestamp("2024-06-14 20:00", tz="UTC")
    r2 = run_paper(b, cfg, 1, "r2", now=t1, m1=window(t1))
    trades = b.query("trades")
    assert r2["new_trades"] == len(trades) > 0
    assert all(pd.Timestamp(t["signal_time"]) >= t0 - pd.Timedelta(minutes=5) for t in trades)
    assert b.get_paper_state()["state"]["balance"] == pytest.approx(expected_balance(b), abs=1e-3)


def test_rerun_same_data_is_idempotent(tmp_path):
    b, cfg = setup(tmp_path)
    t0, t1 = pd.Timestamp("2024-06-10 12:00", tz="UTC"), pd.Timestamp("2024-06-14 20:00", tz="UTC")
    run_paper(b, cfg, 1, "a", now=t0, m1=window(t0))
    run_paper(b, cfg, 1, "b", now=t1, m1=window(t1))
    n, bal = len(b.query("trades")), b.get_paper_state()["state"]["balance"]
    r = run_paper(b, cfg, 1, "c", now=t1, m1=window(t1))
    assert r["new_trades"] == 0 and len(b.query("trades")) == n and b.get_paper_state()["state"]["balance"] == bal


def test_interrupted_run_recovers_without_duplicates(tmp_path, monkeypatch):
    b, cfg = setup(tmp_path)
    t0, t1 = pd.Timestamp("2024-06-10 12:00", tz="UTC"), pd.Timestamp("2024-06-14 20:00", tz="UTC")
    run_paper(b, cfg, 1, "a", now=t0, m1=window(t0))
    real_put = b.put_paper_state
    monkeypatch.setattr(b, "put_paper_state", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("runner killed")))
    with pytest.raises(RuntimeError):
        run_paper(b, cfg, 1, "b", now=t1, m1=window(t1))       # trades written, state NOT saved
    partial = {t["id"] for t in b.query("trades")}
    monkeypatch.setattr(b, "put_paper_state", real_put)
    run_paper(b, cfg, 1, "b2", now=t1, m1=window(t1))
    trades = b.query("trades")
    assert {t["id"] for t in trades} == partial                 # same ids, no duplicates
    assert b.get_paper_state()["state"]["balance"] == pytest.approx(expected_balance(b), abs=1e-3)


def test_concurrent_state_write_conflict(tmp_path):
    b = LocalBackend(tmp_path)
    b.put_paper_state({"x": 1}, 0)
    with pytest.raises(StateConflict):
        b.put_paper_state({"x": 2}, 0)


def test_stale_data_blocks_decisions(tmp_path):
    b, cfg = setup(tmp_path)
    now = pd.Timestamp("2024-06-12 15:00", tz="UTC")  # Wednesday, market open
    r = run_paper(b, cfg, 1, "s", now=now, m1=window(now - pd.Timedelta(hours=3)))
    assert r["status"] == "data_stale" and not b.query("trades")


def test_disabled_without_positions_is_noop(tmp_path):
    b, cfg = setup(tmp_path, enabled=False)
    r = run_paper(b, cfg, 1, "d", now=pd.Timestamp("2024-06-12 15:00", tz="UTC"), m1=window(pd.Timestamp("2024-06-12 15:00", tz="UTC")))
    assert r["status"] == "disabled"


def test_replay_no_future_leakage_and_explanations():
    cfg = validate({})
    spec = validate_spec(SPEC)
    d = date(2024, 6, 12)
    full = replay(cfg, spec, "NAS100", d, "newyork", "5m", M1)
    cut = pd.Timestamp("2024-06-12 20:00", tz="UTC")  # after NY session end
    trimmed = replay(cfg, spec, "NAS100", d, "newyork", "5m", M1[M1.index < cut])
    assert [e for e in full["events"]] == [e for e in trimmed["events"]]
    assert full["status"] in ("traded", "no_trade", "signals_without_fills") and full["explanation"]
    assert full["candles"] and full["window"][0].startswith("2024-06-12T13:30")
    sat = replay(cfg, spec, "NAS100", date(2024, 6, 15), "london", "5m", M1)
    assert sat["status"] == "no_data"
