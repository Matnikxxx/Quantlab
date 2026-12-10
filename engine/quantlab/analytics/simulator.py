"""Investment simulator: re-runs a strategy's ACTUAL historical trade sequence with a different
starting capital / risk / sizing model / cash flows.

Each stored trade gives its per-unit risk (risk_amount / size) and per-unit net P&L
(net_pnl / size, already including spread, slippage and fees).  For every trade, in
chronological order of entries and exits, the simulator sizes the position from the balance
available AT ENTRY (compounding) or from starting capital (fixed), rounds down to the
instrument size step, skips trades that fall below the minimum size or exceed margin,
and books P&L at exit.  It does not scale a headline ROI.

This is a historical simulation, not actual financial performance.
"""
from __future__ import annotations

import math

import pandas as pd

from .. import instruments
from ..config import HARD_MAX_RISK_PCT
from .metrics import drawdown

PRESETS = [100, 500, 1000, 5000]


def simulate(trades: list[dict], starting_capital: float, risk_pct: float, sizing: str = "compounding",
             cash_flows: list[dict] | None = None, start: str | None = None, end: str | None = None,
             leverage: float = 20.0) -> dict:
    if not 0 < risk_pct <= HARD_MAX_RISK_PCT:
        raise ValueError(f"risk_pct must be in (0, {HARD_MAX_RISK_PCT}]")
    if sizing not in ("fixed", "compounding"):
        raise ValueError("sizing must be fixed or compounding")
    if starting_capital <= 0:
        raise ValueError("starting capital must be positive")
    tr = [t for t in trades if t.get("size") and t.get("risk_amount")]
    if start:
        tr = [t for t in tr if t["entry_time"] >= start]
    if end:
        tr = [t for t in tr if t["entry_time"] < end]
    ev = []
    for k, t in enumerate(tr):
        et, xt = pd.Timestamp(t["entry_time"]), pd.Timestamp(t["exit_time"])
        ev.append((et, 1, k, 1))
        # exits sort before other entries at the same time, but after their own entry (same-bar trades)
        ev.append((xt, 0, k, 2 if xt <= et else 0))
    for f in cash_flows or []:
        d = pd.Timestamp(f["date"])
        ev.append((d.tz_localize("UTC") if d.tz is None else d, -1, f, -1))
    ev.sort(key=lambda e: (e[0], e[3]))
    bal = float(starting_capital)
    contributed = float(starting_capital)
    open_units, open_margin = {}, {}
    curve = [(ev[0][0] if ev else pd.Timestamp.now(tz="UTC"), bal)]
    flows = []  # (ts, balance_before, pnl, cash_flow) for period returns that exclude deposits/withdrawals
    executed, skipped, util = [], [], []
    for ts, kind, ref, _ in ev:
        if kind == -1:
            amt = float(ref["amount"])
            if amt < 0 and -amt > bal - sum(open_margin.values()):
                skipped.append({"cash_flow": ref, "reason": "withdrawal exceeds free balance"})
                continue
            flows.append((ts, bal, 0.0, amt))
            bal += amt
            contributed += amt
            curve.append((ts, bal))
            continue
        t = tr[ref]
        inst = instruments.get(t["instrument"])
        if kind == 1:
            base = bal if sizing == "compounding" else starting_capital
            per_unit_risk = t["risk_amount"] / t["size"]
            units = math.floor((base * risk_pct / 100) / per_unit_risk / inst.size_step + 1e-9) * inst.size_step
            margin_per_unit = t["entry_price"] * inst.point_value / leverage
            free = bal - sum(open_margin.values())
            units = min(units, math.floor(max(free, 0) / margin_per_unit / inst.size_step + 1e-9) * inst.size_step)
            if units < inst.min_size:
                skipped.append({"id": t["id"], "reason": "below minimum size or insufficient margin"})
                continue
            open_units[ref] = units
            open_margin[ref] = units * margin_per_unit
            util.append(sum(open_margin.values()) / bal if bal > 0 else 0)
        else:
            if ref not in open_units:
                continue
            units = open_units.pop(ref)
            open_margin.pop(ref)
            pnl = t["net_pnl"] / t["size"] * units
            flows.append((ts, bal, pnl, 0.0))
            bal += pnl
            executed.append({"id": t["id"], "exit_time": t["exit_time"], "entry_time": t["entry_time"], "units": round(units, 4),
                             "pnl": round(pnl, 4), "r": t["realized_r"], "planned_rr": t["planned_rr"], "balance": round(bal, 4)})
            curve.append((ts, bal))
    eq = pd.Series([b for _, b in curve], index=pd.DatetimeIndex([c for c, _ in curve]))
    pnl = [e["pnl"] for e in executed]
    gp = sum(p for p in pnl if p > 0)
    gl = sum(p for p in pnl if p < 0)
    profit = bal - contributed

    def period_returns(key):
        # time-weighted: chain each trade's P&L / balance before it, so deposits/withdrawals are not returns
        out = {}
        for ts, before, p, _cf in flows:
            k = key(ts)
            out[k] = out.get(k, 1.0) * (1 + p / before if before > 0 else 1.0)
        return {k: round(100 * (g - 1), 4) for k, g in out.items()}

    return {
        "disclaimer": "Historical simulation using recorded backtest trades and modelled costs. Not actual or guaranteed performance.",
        "starting_balance": starting_capital, "ending_balance": round(bal, 4), "net_contributions": round(contributed - starting_capital, 4),
        "total_profit": round(profit, 4), "roi_pct": round(100 * profit / contributed, 4) if contributed else None,
        "trades_executed": len(executed), "trades_skipped": len(skipped), "skipped": skipped[:50],
        "winning_trades": sum(1 for p in pnl if p > 0), "losing_trades": sum(1 for p in pnl if p < 0),
        "win_rate": round(sum(1 for p in pnl if p > 0) / len(pnl), 4) if pnl else None,
        "avg_profit_per_trade": round(sum(pnl) / len(pnl), 4) if pnl else None,
        "avg_realized_r": round(sum(e["r"] for e in executed) / len(executed), 4) if executed else None,
        "avg_planned_rr": round(sum(e["planned_rr"] for e in executed) / len(executed), 4) if executed else None,
        "profit_factor": round(gp / -gl, 4) if gl < 0 else None,
        **drawdown(eq),
        "capital_utilisation_avg_pct": round(100 * sum(util) / len(util), 2) if util else 0.0,
        "capital_utilisation_max_pct": round(100 * max(util), 2) if util else 0.0,
        "monthly_returns_pct": period_returns(lambda ts: ts.strftime("%Y-%m")),
        "annual_returns_pct": period_returns(lambda ts: str(ts.year)),
        "equity_curve": [[ts.isoformat(), round(b, 4)] for ts, b in curve],
        "settings": {"risk_pct": risk_pct, "sizing": sizing, "cash_flows": cash_flows or [], "start": start, "end": end},
    }
