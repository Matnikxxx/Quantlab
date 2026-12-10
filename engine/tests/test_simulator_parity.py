"""The dashboard's JavaScript simulator (dashboard/simulator.js) must match the Python simulator."""
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from quantlab.analytics.simulator import simulate
from conftest import feature_frame, make_spec
from quantlab.backtest.engine import AccountRules, ExecModel, Stream, run_backtest
from quantlab.config import validate

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
KEYS = ["ending_balance", "total_profit", "roi_pct", "trades_executed", "trades_skipped", "winning_trades", "losing_trades",
        "win_rate", "avg_profit_per_trade", "avg_realized_r", "avg_planned_rr", "profit_factor", "max_drawdown", "max_drawdown_pct",
        "capital_utilisation_avg_pct", "capital_utilisation_max_pct", "monthly_returns_pct", "annual_returns_pct", "net_contributions"]


def js_simulate(trades, *args):
    code = ("import {simulate} from %s; let d=''; process.stdin.on('data',c=>d+=c).on('end',()=>{const a=JSON.parse(d);"
            "console.log(JSON.stringify(simulate(a.trades,...a.args)))})" % json.dumps((ROOT / "dashboard/simulator.js").as_uri()))
    out = subprocess.run(["node", "--input-type=module", "-e", code], input=json.dumps({"trades": trades, "args": list(args)}),
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


@pytest.fixture(scope="module")
def trades():
    import quantlab.strategy.spec as sp
    from quantlab.features.pipeline import feature_registry
    orig = sp._features
    sp._features = lambda: set(feature_registry()) | {"sig"}
    rng = np.random.default_rng(7)
    c = 18000 + np.cumsum(rng.normal(0, 15, 2400))
    rows = [(c[i - 1] if i else c[0], max(c[i - 1] if i else c[0], c[i]) + 5, min(c[i - 1] if i else c[0], c[i]) - 5, c[i])
            for i in range(len(c))]
    f = feature_frame(rows, signal_at=range(3, 2390, 23), start="2024-01-02 00:00", freq="1h")
    spec = sp.validate_spec(make_spec(sessions=["london", "newyork"], targets=[{"r": 1.0, "frac": 0.5}, {"r": 2.0, "frac": 0.5}],
                     stop={"type": "points", "points": 25}, max_hold_bars=20))
    sp._features = orig
    sim = run_backtest([Stream(spec, "NAS100", f, ExecModel.from_config(validate({}), "NAS100"))],
                       AccountRules(1000, 1.0, "compounding", 3, 3, 100))
    tr = json.loads(json.dumps(sim.trades, default=str))
    assert len(tr) > 30
    return tr


@pytest.mark.parametrize("args", [
    (1000, 1.0, "compounding", [], None, None),
    (100, 0.5, "fixed", [], None, None),
    (5000, 1.0, "fixed", [{"date": "2024-02-01", "amount": 1000}, {"date": "2024-03-01", "amount": -500}], None, None),
    (500, 1.0, "compounding", [], "2024-02-01", None),
])
def test_js_matches_python(trades, args):
    py = json.loads(json.dumps(simulate(trades, *args), default=str))
    js = js_simulate(trades, *args)
    for k in KEYS:
        assert js[k] == pytest.approx(py[k], abs=2e-4), k
    assert [b for _, b in js["equity_curve"]] == pytest.approx([b for _, b in py["equity_curve"]], abs=2e-4)


def test_js_enforces_risk_cap():
    with pytest.raises(subprocess.CalledProcessError):
        js_simulate([], 1000, 1.5)
