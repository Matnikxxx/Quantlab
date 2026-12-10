"""Historical session replay.

Features are computed on history up to each bar (warm-up days before the session), but the
simulator only acts on bars inside the chosen session, starting with a fresh $ account.  Each
bar's decision uses only data available at that bar's close, so the replay is identical to what
live paper trading would have done.  Near-miss "rejected setups" (all but one entry condition true)
and a no-trade explanation are recorded.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

from .backtest.engine import AccountRules, ExecModel, Stream, Simulator
from .data.resample import resample
from .features.pipeline import build
from .data.resample import TF_MINUTES
from .sessions import in_window
from .strategy.spec import condition_matrix, describe_condition

WARMUP_DAYS = 12


def session_window(cfg, day: date, session: str):
    names = ["london", "newyork"] if session == "both" else [session]
    starts, ends = [], []
    for n in names:
        t = cfg["session_times"][n]
        tz = t["tz"]
        a = pd.Timestamp(f"{day} {t['start']}", tz=tz).tz_convert("UTC")
        b = pd.Timestamp(f"{day} {t['end']}", tz=tz).tz_convert("UTC")
        starts.append(a)
        ends.append(b)
    return min(starts), max(ends)


def replay(cfg, spec: dict, symbol: str, day: date, session: str, display_tf: str, m1: pd.DataFrame) -> dict:
    a, b = session_window(cfg, day, session)
    hist = m1[(m1.index >= a - pd.Timedelta(days=WARMUP_DAYS)) & (m1.index < b)]
    res = {"instrument": symbol, "date": day.isoformat(), "session": session, "strategy_id": spec["id"],
           "strategy_version": spec["version"], "window": [a.isoformat(), b.isoformat()], "display_tf": display_tf}
    day_bars = hist[(hist.index >= a) & (hist.index < b)]
    if day_bars.empty:
        res.update(status="no_data", explanation="No candles in this session (market closed, holiday or data missing).",
                   candles=[], events=[], trades=[])
        return res
    ex = spec["execution_tf"]
    htfs = [t for t in ("15m", "30m", "1h", "4h", "1d") if TF_MINUTES[t] > TF_MINUTES[ex]]
    f = build(hist, ex, htfs, cfg["session_times"])
    fw = f[(f.index >= a) & (f.index < b)]
    sess = ["london", "newyork"] if session == "both" else [session]
    spec_r = dict(spec, sessions=[s for s in spec["sessions"] if s in sess] or sess)
    stream = Stream(spec_r, symbol, fw, ExecModel.from_config(cfg, symbol), m1=hist, session_times=cfg["session_times"])
    sim = Simulator([stream], AccountRules.from_config(cfg), mode="replay").run()
    disp = resample(day_bars[["open", "high", "low", "close", "volume"]], display_tf)
    res["candles"] = [[t.isoformat(), r.open, r.high, r.low, r.close] for t, r in disp.iterrows()]
    res["events"] = sim.events
    res["trades"] = sim.trades
    # near misses: bars where exactly one entry condition failed
    conds = spec["entry"]["conditions"]
    cm = condition_matrix(fw, conds)
    near = []
    if len(conds) > 1:
        idx = np.where(cm.sum(axis=1) == len(conds) - 1)[0]
        for i in idx[:50]:
            miss = [describe_condition(c) for c, ok in zip(conds, cm[i]) if not ok]
            near.append({"time": fw.index[i].isoformat(), "failed_condition": miss[0],
                         "close": float(fw["close"].iloc[i])})
    res["rejected_setups"] = near
    counts = {describe_condition(c): int(cm[:, j].sum()) for j, c in enumerate(conds)}
    res["condition_true_counts"] = counts
    sig = [e for e in sim.events if e["kind"] == "signal"]
    if not sig:
        never = [k for k, v in counts.items() if v == 0]
        res["explanation"] = ("No qualifying setup: " + (f"condition(s) never true in this session: {', '.join(never)}. " if never else
                              "each condition was true at some point but never all on the same bar. ") +
                              f"{len(near)} near-miss bar(s) had all but one condition.")
        res["status"] = "no_trade"
    else:
        res["status"] = "traded" if sim.trades else "signals_without_fills"
        res["explanation"] = f"{len(sig)} signal(s), {len(sim.trades)} completed trade(s)."
    return res
