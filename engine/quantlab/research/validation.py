"""Strategy validation: in-sample / out-of-sample, walk-forward, regime, session, instrument,
execution-cost sensitivity, parameter stability and multiple-testing control.

A strategy is marked `validated` only when ALL gates pass; otherwise `rejected` with reasons.
Gates are research preferences, not guarantees; the system is allowed to conclude
that nothing qualifies.
"""
from __future__ import annotations

import copy
import math

import numpy as np
import pandas as pd

from ..analytics.metrics import summary
from ..backtest.engine import AccountRules, ExecModel, Stream, run_backtest

GATES = {
    "min_oos_trades": 20,
    "min_oos_expectancy_r": 0.0,      # strictly positive net expectancy after costs
    "min_oos_profit_factor": 1.1,
    "min_wf_positive_fraction": 0.5,
    "min_cost_x1_5_expectancy_r": 0.0,
    "min_param_stability": 0.6,
    "max_adjusted_p": 0.05,
    "preferred_profit_factor": 1.5,   # reported, not required
}


def _t_pvalue(r: np.ndarray) -> float:
    """One-sided p-value that mean R > 0 (normal approximation to the t distribution)."""
    n = len(r)
    if n < 3 or r.std(ddof=1) == 0:
        return 1.0
    t = r.mean() / (r.std(ddof=1) / math.sqrt(n))
    return 0.5 * math.erfc(t / math.sqrt(2))


def benjamini_hochberg(pvals: list[float]) -> list[float]:
    n = len(pvals)
    if not n:
        return []
    order = np.argsort(pvals)
    adj = np.empty(n)
    prev = 1.0
    for rank, idx in reversed(list(enumerate(order, start=1))):
        prev = min(prev, pvals[idx] * n / rank)
        adj[idx] = prev
    return adj.tolist()


class Validator:
    def __init__(self, data: dict, cfg: dict, m1: dict | None = None):
        """data: {symbol: features DataFrame on the execution timeframe}"""
        self.data, self.cfg, self.m1 = data, cfg, m1 or {}
        self.rules = AccountRules.from_config(cfg)

    def backtest(self, spec, start=None, end=None, cost_mult=1.0, symbols=None):
        streams = []
        for sym in symbols or spec["instruments"]:
            if sym not in self.data:
                continue
            f = self.data[sym]
            if start is not None:
                f = f[f.index >= start]
            if end is not None:
                f = f[f.index < end]
            if len(f) < 50:
                continue
            streams.append(Stream(spec, sym, f, ExecModel.from_config(self.cfg, sym, cost_mult), m1=self.m1.get(sym),
                                  session_times=self.cfg["session_times"]))
        if not streams:
            return None
        # research backtests ignore the account drawdown halt so the full sample is measured
        rules = copy.copy(self.rules)
        rules.max_drawdown_pct = 100.0
        return run_backtest(streams, rules, record_mtm=False)

    def split_point(self, spec):
        idx = [self.data[s].index for s in spec["instruments"] if s in self.data]
        lo = min(i[0] for i in idx)
        hi = max(i[-1] for i in idx)
        return lo + (hi - lo) * (1 - self.cfg["research"]["oos_fraction"]), lo, hi

    def evaluate(self, spec, n_trials: int = 1, neighbours: list | None = None) -> dict:
        cut, lo, hi = self.split_point(spec)
        cap = self.cfg["capital"]["starting_capital"]
        full = self.backtest(spec)
        if full is None:
            return {"status": "rejected", "reasons": ["no data for instruments"], "metrics": {}}
        trades = pd.DataFrame(full.trades)
        res = {"split": cut.isoformat(), "period": [lo.isoformat(), hi.isoformat()]}
        if trades.empty:
            res.update(status="rejected", reasons=["no trades"], metrics=summary([], cap))
            return res
        trades["period"] = np.where(pd.to_datetime(trades["entry_time"], utc=True) < cut, "in_sample", "out_of_sample")
        is_t, oos_t = trades[trades.period == "in_sample"], trades[trades.period == "out_of_sample"]
        res["metrics"] = summary(trades, cap)
        res["in_sample"] = summary(is_t, cap)
        res["out_of_sample"] = summary(oos_t, cap)
        # regimes at entry: volatility & trend regime of the execution timeframe
        reg = {}
        for sym in trades["instrument"].unique():
            f = self.data[sym]
            sub = trades[trades.instrument == sym]
            sig = pd.to_datetime(sub["signal_time"], utc=True)
            vr = f["vol_regime"].reindex(sig).to_numpy()
            tr = f["trend_regime"].reindex(sig).to_numpy()
            for lab, vals in (("vol", vr), ("trend", tr)):
                for v, r in zip(vals, sub["realized_r"]):
                    reg.setdefault(f"{lab}_{'na' if v != v else int(v)}", []).append(r)
        res["regimes"] = {k2: {"trades": len(v), "expectancy_r": round(float(np.mean(v)), 4)} for k2, v in sorted(reg.items())}
        res["sessions"] = {k2: {"trades": int(len(g)), "expectancy_r": round(float(g.realized_r.mean()), 4)}
                           for k2, g in trades.groupby("session")}
        res["instruments"] = {k2: {"trades": int(len(g)), "expectancy_r": round(float(g.realized_r.mean()), 4)}
                              for k2, g in trades.groupby("instrument")}
        # cost sensitivity on the out-of-sample window
        cs = {}
        for m in (1.5, 2.0):
            b = self.backtest(spec, start=cut, cost_mult=m)
            r = [t["realized_r"] for t in b.trades] if b else []
            cs[f"x{m}"] = {"trades": len(r), "expectancy_r": round(float(np.mean(r)), 4) if r else None}
        res["cost_sensitivity"] = cs
        # parameter stability: neighbouring stop/target variants on the full sample
        nbs = neighbours if neighbours is not None else perturb(spec)
        variant_trades = [trades]
        stab = []
        for nb in nbs:
            b = self.backtest(nb)
            vt = pd.DataFrame(b.trades) if b and b.trades else pd.DataFrame(columns=trades.columns)
            variant_trades.append(vt)
            stab.append(round(float(vt["realized_r"].mean()), 4) if len(vt) else None)
        okn = [x for x in stab if x is not None]
        res["param_stability"] = {"neighbour_expectancy_r": stab,
                                  "positive_fraction": round(sum(x > 0 for x in okn) / len(okn), 4) if okn else 0.0}
        res["walk_forward"] = walk_forward(variant_trades, lo, hi, self.cfg["research"]["walk_forward_folds"])
        # multiple testing: one-sided t-test on OOS R, Bonferroni-adjusted by number of trials this cycle
        p = _t_pvalue(oos_t["realized_r"].to_numpy(float))
        res["multiple_testing"] = {"oos_p_value": round(p, 6), "n_trials": n_trials,
                                   "bonferroni_p": round(min(1.0, p * max(1, n_trials)), 6)}
        oos = res["out_of_sample"]
        reasons = []
        if oos["total_trades"] < max(GATES["min_oos_trades"], 1):
            reasons.append(f"only {oos['total_trades']} out-of-sample trades (< {GATES['min_oos_trades']})")
        if (oos.get("expectancy_r") or -1) <= GATES["min_oos_expectancy_r"]:
            reasons.append(f"out-of-sample expectancy {oos.get('expectancy_r')}R is not positive")
        pf = oos.get("profit_factor")
        if pf is None or pf < GATES["min_oos_profit_factor"]:
            reasons.append(f"out-of-sample profit factor {pf} < {GATES['min_oos_profit_factor']}")
        if res["walk_forward"]["positive_fraction"] < GATES["min_wf_positive_fraction"]:
            reasons.append(f"walk-forward: only {res['walk_forward']['positive_fraction']:.0%} of windows positive")
        c15 = cs["x1.5"]["expectancy_r"]
        if c15 is None or c15 <= GATES["min_cost_x1_5_expectancy_r"]:
            reasons.append(f"not robust to 1.5x execution costs (expectancy {c15}R)")
        if res["param_stability"]["positive_fraction"] < GATES["min_param_stability"]:
            reasons.append(f"parameter instability: {res['param_stability']['positive_fraction']:.0%} of neighbours positive")
        if res["multiple_testing"]["bonferroni_p"] > GATES["max_adjusted_p"]:
            reasons.append(f"not significant after multiple-testing correction (adj p={res['multiple_testing']['bonferroni_p']})")
        res["status"] = "validated" if not reasons else "rejected"
        res["reasons"] = reasons
        res["gates"] = GATES
        res["meets_preferred_profit_factor"] = bool(pf is not None and pf >= GATES["preferred_profit_factor"])
        res["oos_trades"] = oos_t.to_dict("records")
        res["all_trades"] = trades.to_dict("records")
        return res


def perturb(spec: dict) -> list[dict]:
    """+-20% stop multiplier and target distance variants."""
    out = []
    for sm in (0.8, 1.2):
        for tm in (0.8, 1.2):
            s = copy.deepcopy(spec)
            if s["stop"]["type"] == "atr":
                s["stop"]["mult"] = round(s["stop"]["mult"] * sm, 3)
            elif s["stop"]["type"] == "points":
                s["stop"]["points"] = round(s["stop"]["points"] * sm, 3)
            else:
                s["stop"]["buffer_atr"] = round(s["stop"].get("buffer_atr", 0.1) * sm + 0.05 * (sm - 1), 3)
            for t in s["targets"]:
                t["r"] = round(max(0.2, t["r"] * tm), 3)
            out.append(s)
    return out


def walk_forward(variant_trades: list[pd.DataFrame], lo, hi, k: int, min_train_trades: int = 10) -> dict:
    """Anchored walk-forward with re-selection: for each fold, pick the variant (original + neighbours)
    with the best TRAINING expectancy using only trades that entered before the fold, then record that
    variant's trades inside the fold.  R multiples are size-independent, so slicing full-run trades by
    entry time is equivalent to re-running each window."""
    span = (hi - lo) / (k + 1)
    folds, oos_r = [], []
    for j in range(k):
        a, b = lo + span * (j + 1), lo + span * (j + 2)
        best, best_exp = None, -np.inf
        for vi, vt in enumerate(variant_trades):
            if vt.empty:
                continue
            et = pd.to_datetime(vt["entry_time"], utc=True)
            tr = vt[et < a]
            if len(tr) >= min_train_trades and tr["realized_r"].mean() > best_exp:
                best, best_exp = vi, float(tr["realized_r"].mean())
        if best is None:
            folds.append({"start": a.isoformat(), "end": b.isoformat(), "variant": None, "trades": 0,
                          "train_expectancy_r": None, "expectancy_r": None, "note": "insufficient training trades"})
            continue
        vt = variant_trades[best]
        et = pd.to_datetime(vt["entry_time"], utc=True)
        g = vt[(et >= a) & (et < b)]
        oos_r.extend(g["realized_r"].tolist())
        folds.append({"start": a.isoformat(), "end": b.isoformat(), "variant": best, "trades": int(len(g)),
                      "train_expectancy_r": round(best_exp, 4),
                      "expectancy_r": round(float(g["realized_r"].mean()), 4) if len(g) else None})
    valid = [f for f in folds if f["expectancy_r"] is not None]
    tr_exp = [f["train_expectancy_r"] for f in valid]
    return {"folds": folds,
            "positive_fraction": round(sum(f["expectancy_r"] > 0 for f in valid) / len(valid), 4) if valid else 0.0,
            "oos_trades": len(oos_r), "oos_expectancy_r": round(float(np.mean(oos_r)), 4) if oos_r else None,
            "efficiency": round(float(np.mean(oos_r)) / float(np.mean(tr_exp)), 4)
            if oos_r and tr_exp and np.mean(tr_exp) > 0 else None}
