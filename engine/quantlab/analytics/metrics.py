"""Performance statistics computed ONLY from stored trade records.

Two different "R:R" numbers are reported and labelled separately:
  avg_realized_r       mean of each trade's realised R multiple (net P&L / risk at entry)
  payoff_ratio         average winning $ / |average losing $|   (NOT the same thing)
  avg_planned_rr       mean of the strategy's planned reward:risk at entry
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def _runs(signs: np.ndarray, want: int):
    runs, cur = [], 0
    for s in signs:
        if s == want:
            cur += 1
        else:
            if cur:
                runs.append(cur)
            cur = 0
    if cur:
        runs.append(cur)
    return runs


def drawdown(balance: pd.Series) -> dict:
    if balance.empty:
        return {"max_drawdown": 0.0, "max_drawdown_pct": 0.0}
    peak = balance.cummax()
    dd = balance - peak
    pct = dd / peak
    return {"max_drawdown": round(float(-dd.min()), 4), "max_drawdown_pct": round(float(-pct.min() * 100), 4)}


def summary(trades: pd.DataFrame | list, starting_capital: float, equity: pd.DataFrame | None = None) -> dict:
    t = pd.DataFrame(trades) if not isinstance(trades, pd.DataFrame) else trades
    n = len(t)
    out = {"total_trades": n, "starting_capital": starting_capital}
    if n == 0:
        out.update({"win_rate": None, "net_profit": 0.0, "roi_pct": 0.0, "profit_factor": None, "expectancy": None,
                    "max_drawdown_pct": 0.0, "note": "no trades"})
        return out
    t = t.sort_values("exit_time")
    pnl = t["net_pnl"].astype(float).to_numpy()
    r = t["realized_r"].astype(float).to_numpy()
    wins, losses = pnl > 0, pnl < 0
    gp, gl = float(pnl[wins].sum()), float(pnl[losses].sum())
    signs = np.sign(pnl).astype(int)
    wr, lr = _runs(signs, 1), _runs(signs, -1)
    bal = starting_capital + np.cumsum(pnl)
    bal_s = pd.Series(np.r_[starting_capital, bal])
    std_r = float(r.std(ddof=1)) if n > 1 else float("nan")
    out.update({
        "winning_trades": int(wins.sum()), "losing_trades": int(losses.sum()), "breakeven_trades": int((pnl == 0).sum()),
        "win_rate": round(float(wins.mean()), 4), "loss_rate": round(float(losses.mean()), 4),
        "avg_planned_rr": round(float(t["planned_rr"].mean()), 4),
        "avg_realized_r": round(float(r.mean()), 4),
        "avg_win_r": round(float(r[wins].mean()), 4) if wins.any() else None,
        "avg_loss_r": round(float(r[losses].mean()), 4) if losses.any() else None,
        "avg_win": round(float(pnl[wins].mean()), 4) if wins.any() else None,
        "avg_loss": round(float(pnl[losses].mean()), 4) if losses.any() else None,
        "payoff_ratio": round(float(pnl[wins].mean() / -pnl[losses].mean()), 4) if wins.any() and losses.any() else None,
        "avg_pnl_per_trade": round(float(pnl.mean()), 4),
        "gross_profit": round(gp, 4), "gross_loss": round(gl, 4), "net_profit": round(float(pnl.sum()), 4),
        "total_costs": round(float(t[["spread_cost", "slippage_cost", "fees"]].sum().sum()), 4) if "fees" in t else None,
        "profit_factor": round(gp / -gl, 4) if gl < 0 else (math.inf if gp > 0 else None),
        "expectancy": round(float(pnl.mean()), 4), "expectancy_r": round(float(r.mean()), 4),
        "roi_pct": round(float(pnl.sum() / starting_capital * 100), 4),
        "ending_balance": round(float(bal[-1]), 4),
        "max_consecutive_wins": max(wr) if wr else 0, "max_consecutive_losses": max(lr) if lr else 0,
        "avg_consecutive_wins": round(float(np.mean(wr)), 3) if wr else 0,
        "avg_consecutive_losses": round(float(np.mean(lr)), 3) if lr else 0,
        "avg_holding_minutes": round(float(t["holding_minutes"].mean()), 2),
        "r_std": round(std_r, 4) if std_r == std_r else None,
        "r_tstat": round(float(r.mean() / std_r * math.sqrt(n)), 4) if n > 1 and std_r > 0 else None,
        "sqn": round(float(r.mean() / std_r * math.sqrt(min(n, 100))), 4) if n > 1 and std_r > 0 else None,
    })
    out.update(drawdown(bal_s))
    if equity is not None and len(equity):
        dd = drawdown(equity["equity"])
        out["max_drawdown_mtm_pct"] = dd["max_drawdown_pct"]
    # risk-adjusted: daily returns of closed balance
    daily = pd.Series(bal, index=pd.to_datetime(t["exit_time"], utc=True)).resample("1D").last().ffill()
    dr = daily.pct_change().dropna()
    out["sharpe_daily_annualised"] = round(float(dr.mean() / dr.std() * math.sqrt(252)), 4) if len(dr) > 5 and dr.std() > 0 else None
    return out


def breakdown(trades: pd.DataFrame | list, starting_capital: float) -> dict:
    t = pd.DataFrame(trades) if not isinstance(trades, pd.DataFrame) else trades.copy()
    if t.empty:
        return {}
    et = pd.to_datetime(t["entry_time"], utc=True).dt.tz_convert("America/New_York")
    t["weekday"] = et.dt.day_name()
    t["month"] = et.dt.strftime("%Y-%m")
    dims = {"instrument": "instrument", "timeframe": "execution_tf", "session": "session", "weekday": "weekday",
            "month": "month", "direction": "direction", "exit_reason": "exit_reason"}
    if "period" in t:
        dims["period"] = "period"
    out = {}
    for name, col in dims.items():
        out[name] = {}
        for k, g in t.groupby(col):
            pnl = g["net_pnl"].astype(float)
            gl = pnl[pnl < 0].sum()
            out[name][str(k)] = {"trades": int(len(g)), "win_rate": round(float((pnl > 0).mean()), 4),
                                 "net_profit": round(float(pnl.sum()), 4), "expectancy_r": round(float(g["realized_r"].mean()), 4),
                                 "profit_factor": round(float(pnl[pnl > 0].sum() / -gl), 4) if gl < 0 else None}
    return out


def monthly_returns(trades, starting_capital) -> dict:
    t = pd.DataFrame(trades)
    if t.empty:
        return {}
    t = t.sort_values("exit_time")
    bal = starting_capital + t["net_pnl"].astype(float).cumsum()
    s = pd.Series(bal.to_numpy(), index=pd.to_datetime(t["exit_time"], utc=True).dt.tz_localize(None))
    m = s.resample("ME").last().ffill()
    prev = m.shift(1).fillna(starting_capital)
    return {k.strftime("%Y-%m"): round(float(v), 4) for k, v in ((m / prev - 1) * 100).items()}
