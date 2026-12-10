import math

import pandas as pd
import pytest

from conftest import feature_frame, make_spec
from quantlab.backtest.engine import AccountRules, ExecModel, Stream, run_backtest
from quantlab.strategy.spec import validate_spec

X0 = ExecModel(spread=0.0, slippage=0.0, point_value=1.0, min_size=0.01, size_step=0.01, leverage=1000)


def run(rows, spec_kw=None, execm=X0, signal_at=(0,), m1=None, rules=None, **ff):
    f = feature_frame(rows, signal_at=signal_at, **ff)
    spec = validate_spec(make_spec(**(spec_kw or {})))
    return run_backtest([Stream(spec, "NAS100", f, execm, m1=m1)], rules or AccountRules(1000, 1.0, "compounding", 3, 3, 100))


def test_market_entry_next_open_and_take_profit(no_registry_check):
    # signal on bar0 close -> fill at bar1 open 100; stop 90 (10 pts), TP 120 (2R)
    sim = run([(100, 101, 99, 100), (100, 105, 99, 104), (104, 121, 103, 120)])
    t = sim.trades[0]
    assert t["entry_time"] == "2024-06-03T08:05:00+00:00"
    assert t["entry_price"] == 100 and t["stop_loss"] == 90 and t["take_profits"] == [120]
    assert t["size"] == 1.0                       # $10 risk / 10 pts
    assert t["net_pnl"] == pytest.approx(20.0) and t["realized_r"] == pytest.approx(2.0)
    assert t["exit_reason"] == "take_profit" and sim.balance == pytest.approx(1020)


def test_stop_loss_and_no_lookahead_on_signal_bar(no_registry_check):
    # signal bar itself dips low: must NOT affect the position (entered next bar)
    sim = run([(100, 101, 50, 100), (100, 101, 95, 96), (96, 97, 89, 90)])
    t = sim.trades[0]
    assert t["exit_reason"] == "stop_loss" and t["net_pnl"] == pytest.approx(-10.0)
    assert t["exit_time"] == "2024-06-03T08:10:00+00:00"


def test_spread_slippage_long_and_cost_accounting(no_registry_check):
    x = ExecModel(spread=1.0, slippage=0.5, point_value=1.0, leverage=1000)
    sim = run([(100, 101, 99, 100), (100, 101, 99, 100), (100, 101, 80, 85)], execm=x)
    t = sim.trades[0]
    assert t["entry_price"] == pytest.approx(101.5)           # ask + slippage
    # risk per unit = 10 + 0.5 expected stop slippage -> floor(10/10.5, 0.01) = 0.95
    assert t["size"] == pytest.approx(0.95)
    assert t["exit_price"] == pytest.approx(91.5 - 0.5)       # stop at 91.5, slipped
    assert t["net_pnl"] == pytest.approx((91.0 - 101.5) * 0.95)
    assert t["gross_pnl"] - t["net_pnl"] == pytest.approx(t["spread_cost"] + t["slippage_cost"] + t["fees"])
    assert abs(t["net_pnl"]) <= 1000 * 0.01 + 1e-9               # never more than 1% at risk (no gap)


def test_short_uses_ask_for_exits(no_registry_check):
    x = ExecModel(spread=2.0, slippage=0.0, point_value=1.0, leverage=1000)
    # short at bid 100, stop 110 (ask). Bid high 108.5 -> ask 110.5 >= 110 -> stopped
    sim = run([(100, 101, 99, 100), (100, 101, 99, 100), (100, 108.5, 99, 101)], {"direction": "short"}, execm=x)
    t = sim.trades[0]
    assert t["direction"] == "short" and t["exit_reason"] == "stop_loss"
    assert t["exit_price"] == pytest.approx(110)


def test_gap_through_stop_fills_at_open(no_registry_check):
    sim = run([(100, 101, 99, 100), (100, 101, 99, 100), (80, 82, 79, 81)])
    t = sim.trades[0]
    assert t["exit_price"] == pytest.approx(80) and t["realized_r"] == pytest.approx(-2.0)


def test_ambiguous_bar_is_conservative_without_lower_tf(no_registry_check):
    sim = run([(100, 101, 99, 100), (100, 101, 99, 100), (100, 125, 85, 100)])
    t = sim.trades[0]
    assert t["exit_reason"] == "stop_loss" and t["ambiguity"] == "conservative"


def test_ambiguous_bar_resolved_with_lower_tf(no_registry_check):
    rows = [(100, 101, 99, 100), (100, 101, 99, 100), (100, 125, 85, 100)]
    m1 = pd.DataFrame({"open": [100, 110, 121, 100, 90], "high": [110, 121, 122, 101, 91],
                       "low": [99, 109, 100, 89, 85], "close": [110, 121, 101, 90, 86]},
                      index=pd.date_range("2024-06-03 08:10", periods=5, freq="1min", tz="UTC"), dtype=float)
    sim = run(rows, m1=m1)
    t = sim.trades[0]
    assert t["exit_reason"] == "take_profit" and t["ambiguity"] == "lower_tf"


def test_partial_take_profit_then_breakeven(no_registry_check):
    sim = run([(100, 101, 99, 100), (100, 111, 99, 110), (110, 111, 99, 100)],
              {"targets": [{"r": 1.0, "frac": 0.5}, {"r": 3.0, "frac": 0.5}], "breakeven_after_tp1": True})
    t = sim.trades[0]
    assert [p["label"] for p in t["partials"]] == ["tp_1.0R", "breakeven_stop"]
    assert t["net_pnl"] == pytest.approx(5.0) and t["execution_outcome"].startswith("partial_take_profit")


def test_limit_order_fill_and_expiry(no_registry_check):
    spec = {"entry": {"type": "limit", "limit_ref": "lvl", "expiry_bars": 2,
                      "conditions": [{"f": "sig", "op": "==", "v": 1}]}}
    sim = run([(100, 101, 99, 100), (100, 101, 97, 99), (99, 100, 94, 95), (95, 120, 94, 119)], spec, lvl=95.0)
    t = sim.trades[0]
    assert t["entry_price"] == 95 and t["entry_type"] == "limit"
    sim2 = run([(100, 101, 99, 100), (100, 101, 97, 99), (99, 100, 97, 98), (98, 99, 90, 91)], spec, lvl=95.0)
    assert not sim2.trades and sim2.event_counts.get("unfilled") == 1


def test_min_size_rejection_and_max_positions(no_registry_check):
    # 1% of $1000 = $10; stop 10000 pts -> 0.001 units < 0.01 min
    sim = run([(100, 101, 99, 100)] * 3, {"stop": {"type": "points", "points": 10000}})
    assert not sim.trades and any(e.get("reason") == "below_min_size" for e in sim.events)


def test_risk_cap_enforced():
    with pytest.raises(ValueError):
        AccountRules(1000, 1.5)


def test_fixed_vs_compounding_sizing(no_registry_check):
    rows = [(100, 101, 99, 100), (100, 121, 99, 120), (120, 121, 119, 120), (120, 141, 119, 140)]
    comp = run(rows, signal_at=(0, 2), rules=AccountRules(1000, 1.0, "compounding", 3, 3, 100))
    fix = run(rows, signal_at=(0, 2), rules=AccountRules(1000, 1.0, "fixed", 3, 3, 100))
    assert comp.trades[1]["risk_amount"] == pytest.approx(10.2)   # 1% of 1020
    assert fix.trades[1]["risk_amount"] == pytest.approx(10.0)


def test_equity_consistency(no_registry_check):
    import numpy as np
    rng = np.random.default_rng(1)
    c = 100 + np.cumsum(rng.normal(0, 2, 400))
    rows = [(c[i - 1] if i else c[0], max(c[i - 1] if i else c[0], c[i]) + 1, min(c[i - 1] if i else c[0], c[i]) - 1, c[i]) for i in range(400)]
    sim = run(rows, signal_at=range(0, 400, 7))
    assert sim.balance == pytest.approx(1000 + sum(t["net_pnl"] for t in sim.trades))
    for t in sim.trades:
        assert t["net_pnl"] == pytest.approx(sum(p["pnl"] for p in t["partials"]), abs=1e-4)
