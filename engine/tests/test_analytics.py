import pytest

from quantlab.analytics.metrics import breakdown, monthly_returns, summary
from quantlab.analytics.simulator import simulate


def T(i, r, risk=10.0, size=1.0, month=1, rr=2.0, sym="NAS100"):
    return {"id": f"t{i}", "instrument": sym, "entry_time": f"2024-{month:02d}-{i % 27 + 1:02d}T10:00:00+00:00",
            "exit_time": f"2024-{month:02d}-{i % 27 + 1:02d}T11:00:00+00:00", "signal_time": f"2024-{month:02d}-{i % 27 + 1:02d}T09:55:00+00:00",
            "net_pnl": r * risk, "realized_r": r, "planned_rr": rr, "risk_amount": risk, "size": size, "entry_price": 100.0,
            "holding_minutes": 60, "spread_cost": 0.5, "slippage_cost": 0.5, "fees": 0.0, "session": "london",
            "execution_tf": "5m", "direction": "long", "exit_reason": "x"}


TR = [T(0, 2), T(1, -1), T(2, -1), T(3, 2), T(4, -1), T(5, 3)]


def test_core_metrics():
    m = summary(TR, 1000)
    assert m["total_trades"] == 6 and m["win_rate"] == 0.5
    assert m["gross_profit"] == 70 and m["gross_loss"] == -30 and m["net_profit"] == 40
    assert m["profit_factor"] == pytest.approx(70 / 30, rel=1e-3)
    assert m["expectancy"] == pytest.approx(40 / 6, rel=1e-3) and m["expectancy_r"] == pytest.approx(4 / 6, rel=1e-3)
    assert m["roi_pct"] == 4.0
    assert m["avg_realized_r"] == pytest.approx(0.6667, abs=1e-4)          # mean of R multiples
    assert m["payoff_ratio"] == pytest.approx((70 / 3) / 10, rel=1e-3)     # avg win $ / avg loss $
    assert m["avg_planned_rr"] == 2.0
    assert m["max_consecutive_losses"] == 2 and m["max_consecutive_wins"] == 1


def test_drawdown():
    m = summary([T(0, 5), T(1, -2), T(2, -2), T(3, 1)], 1000)
    # peak 1050 -> trough 1010 = 40 (3.81%)
    assert m["max_drawdown"] == 40 and m["max_drawdown_pct"] == pytest.approx(100 * 40 / 1050, rel=1e-3)


def test_breakdown_and_monthly():
    tr = [T(0, 1, month=1), T(1, -1, month=2, sym="US30")]
    b = breakdown(tr, 1000)
    assert set(b["instrument"]) == {"NAS100", "US30"} and b["month"]["2024-01"]["trades"] == 1
    mr = monthly_returns(tr, 1000)
    assert mr["2024-01"] == pytest.approx(1.0) and mr["2024-02"] == pytest.approx(-10 / 1010 * 100, rel=1e-3)


def test_simulator_fixed_risk_math():
    s = simulate(TR, 500, 1.0, "fixed")
    # $5 risk per trade with per-unit risk $10 -> 0.5 units, pnl = r * 5
    assert s["ending_balance"] == pytest.approx(500 + 4 * 5)
    assert s["roi_pct"] == pytest.approx(4.0)


def test_simulator_compounding_math():
    s = simulate([T(0, 2), T(1, -1)], 1000, 1.0, "compounding")
    # trade1: risk 10 -> +20 -> 1020; trade2: risk 10.2 -> floor to size step 0.01 units of $10/unit -> 1.02 units -> -10.2
    assert s["ending_balance"] == pytest.approx(1020 - 10.2)


def test_simulator_not_headline_scaling():
    # tiny account: per-unit risk $10, $100 * 1% = $1 -> 0.1 units, still above min size 0.01
    s = simulate(TR, 100, 1.0, "fixed")
    assert s["ending_balance"] == pytest.approx(104.0)
    # min size bites when per-unit risk is large
    big = [dict(t, risk_amount=1000.0, net_pnl=t["realized_r"] * 1000, size=1.0) for t in TR]
    s2 = simulate(big, 100, 1.0, "fixed")
    assert s2["trades_skipped"] == 6 and s2["ending_balance"] == 100


def test_simulator_risk_cap_and_cash_flows():
    with pytest.raises(ValueError):
        simulate(TR, 1000, 1.5)
    s = simulate(TR, 1000, 1.0, "fixed", cash_flows=[{"date": "2024-01-03", "amount": 500}])
    assert s["net_contributions"] == 500 and s["ending_balance"] == pytest.approx(1500 + 40)
    assert s["roi_pct"] == pytest.approx(100 * 40 / 1500, abs=1e-3)


def test_simulator_period_returns_exclude_deposits():
    s = simulate(TR, 1000, 1.0, "fixed", cash_flows=[{"date": "2024-01-03", "amount": 500}, {"date": "2024-03-01", "amount": 5000}])
    total = sum(s["monthly_returns_pct"].values())
    # all trades happen on ~1500 capital: deposits (even the later 5000) must not show up as returns
    assert 0 < total < 5
    assert s["annual_returns_pct"]["2024"] == pytest.approx(s["monthly_returns_pct"]["2024-01"]) and s["monthly_returns_pct"]["2024-03"] == 0
