"""Top-down context: higher-timeframe bias, day quality and intraday narrative.

Computed on the execution-timeframe frame AFTER the completed higher-timeframe features are joined,
so it works for any entry timeframe (1m..1h) under any higher-timeframe stack up to 1d. Causal:
running per-day values include the current bar only after it has closed.

  td_bias_score   sum of trend/structure signs on 1d, 4h, 1h (whichever are present): -6..+6
  td_bias         +1 / -1 when at least 3/4 of the available votes agree, else 0 (no clear bias)
  td_with_bias    execution-timeframe structure agrees with td_bias
  adr20           mean range of the previous 20 trading days (17:00 New York roll)
  adr_used        today's range so far / adr20 (how much of a normal day is already spent)
  prev_range_ratio  yesterday's range / adr20 (<0.7 = contraction day, >1.3 = expansion day)
  day_open_dir    close vs today's trading-day open; mo_dist_atr: distance from the NY midnight open in ATR
  mo_cross_up/dn  close crosses the NY midnight open on this bar
  took_*_today    today has already traded through the previous-day / Asian-session high or low
  asia_range_atr  size of the last completed Asian range (accumulation) in ATR
  news_day / news_window / release_window  see quantlab.news
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..data.resample import trading_day_key
from ..news import news_features


def _sign(f, col):
    return np.sign(f[col].fillna(0).to_numpy(float)) if col in f else None


def context_features(f: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(index=f.index)
    votes = [v for v in (_sign(f, f"{p}{c}") for p in ("d1_", "h4_", "h1_") for c in ("trend", "ms_trend")) if v is not None]
    if votes:
        score = np.sum(votes, axis=0)
        out["td_bias_score"] = score
        need = int(np.ceil(0.75 * len(votes)))
        out["td_bias"] = np.where(score >= need, 1, np.where(score <= -need, -1, 0)).astype(np.int8)
    else:
        out["td_bias_score"] = 0.0
        out["td_bias"] = np.int8(0)
    out["td_with_bias"] = ((out["td_bias"] != 0) & (np.sign(f["ms_trend"]) == out["td_bias"])).astype(np.int8)

    day = trading_day_key(f.index).normalize()
    g_hi = f["high"].groupby(day).cummax()
    g_lo = f["low"].groupby(day).cummin()
    d_open = f["open"].groupby(day).transform("first")
    daily = f.groupby(day).agg(h=("high", "max"), l=("low", "min"))
    rng = daily["h"] - daily["l"]
    adr = rng.shift(1).rolling(20, min_periods=5).mean()
    adr_bar = pd.Series(adr.reindex(day).to_numpy(), index=f.index)
    prev_rng = pd.Series(rng.shift(1).reindex(day).to_numpy(), index=f.index)
    out["adr20"] = adr_bar
    out["adr_used"] = ((g_hi - g_lo) / adr_bar).clip(0, 5)
    out["prev_range_ratio"] = (prev_rng / adr_bar).clip(0, 5)
    out["day_open_dir"] = np.sign(f["close"] - d_open).astype(np.int8)
    c = f["close"]
    if "midnight_open" in f:
        mo = f["midnight_open"]
        out["mo_dist_atr"] = ((c - mo) / f["atr"]).clip(-20, 20)
        prev_above = (c.shift(1) > mo).astype(bool)
        out["mo_cross_up"] = ((c > mo) & ~prev_above).astype(np.int8)
        out["mo_cross_dn"] = ((c < mo) & prev_above).astype(np.int8)
    for lvl, col, hi in (("pdh", "pdh", True), ("pdl", "pdl", False), ("asia_high", "asia_high", True),
                         ("asia_low", "asia_low", False)):
        if col not in f:
            continue
        hit = (f["high"] > f[col]) if hi else (f["low"] < f[col])
        if lvl.startswith("asia"):  # the day's Asian range completes at 00:00 New York
            hit &= f.index.tz_convert("America/New_York").hour < 17
        out[f"took_{lvl}_today"] = hit.astype(np.int8).groupby(day).cummax().astype(np.int8)
    if "asia_high" in f:
        out["asia_range_atr"] = ((f["asia_high"] - f["asia_low"]) / f["atr"]).clip(0, 50)
    out = pd.concat([out, news_features(f.index)], axis=1)
    return out
