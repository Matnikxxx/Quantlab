"""Reproducible ICT concept detectors. All causal (no future bars).

Definitions (k = SWING_K):
  swing high      h[i] >= h[i-k..i-1] and h[i] > h[i+1..i+k]; CONFIRMED (usable) at bar i+k.
  BSL / SSL       buy-side liquidity = last confirmed swing high; sell-side = last confirmed swing low.
  equal highs     last two swing highs within EQ_TOL*ATR (resting liquidity pool).
  sweep           wick beyond a liquidity level with close back inside:
                  BSL sweep: high > level and close < level;  SSL sweep: low < level and close > level.
  BOS / CHOCH     close beyond the last unbroken confirmed swing. In the direction of the
                  prevailing structure -> BOS; against it -> CHOCH (structure flips).
  displacement    body >= DISP_BODY_ATR * ATR and body/range >= DISP_BODY_RATIO.
  MSS             CHOCH with a displacement candle on this bar or the previous MSS_LOOKBACK-1 bars.
  FVG (bull)      low[i] > high[i-2]; zone [high[i-2], low[i]], min size FVG_MIN_ATR*ATR; known at close of i.
                  Mitigated/invalidated when a later close < zone bottom -> becomes a bearish iFVG.
  iFVG            invalidated FVG acting from the other side (bear iFVG retest: high >= bottom, close < bottom).
  order block     on a bullish break (BOS/CHOCH) the last bearish candle in the previous OB_LOOKBACK
                  bars; zone [low, high]. Broken (close < low) -> bearish breaker block.
  mitigation blk  bearish CHOCH whose preceding swing high was LOWER than the one before
                  (failure swing, no sweep): last bullish candle before the break; mirrored for bulls.
  premium/discount position of close inside the swing dealing range (0 = swing low, 1 = swing high).
  session levels  previous trading day H/L (17:00 NY roll), previous week H/L, most recent COMPLETED
                  Asian / London / New York session H/L, NY opening range (09:30-10:00 NY), NY midnight open.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..data.resample import trading_day_key
from ..sessions import in_window

SWING_K = 2
EQ_TOL = 0.1
DISP_BODY_ATR = 1.2
DISP_BODY_RATIO = 0.6
MSS_LOOKBACK = 3
FVG_MIN_ATR = 0.1
OB_LOOKBACK = 10
RECENT = 12


def swings(h: np.ndarray, l: np.ndarray, k: int = SWING_K):
    n = len(h)
    is_sh = np.zeros(n, bool)
    is_sl = np.zeros(n, bool)
    for i in range(k, n - k):
        if h[i] >= h[i - k:i].max() and h[i] > h[i + 1:i + k + 1].max():
            is_sh[i] = True
        if l[i] <= l[i - k:i].min() and l[i] < l[i + 1:i + k + 1].min():
            is_sl[i] = True
    return is_sh, is_sl


def structure(df: pd.DataFrame, a: pd.Series) -> pd.DataFrame:
    o, h, l, c = (df[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    atr_ = a.to_numpy(float)
    n = len(c)
    is_sh, is_sl = swings(h, l)
    body = np.abs(c - o)
    rng = np.where(h - l > 0, h - l, np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        disp = (body >= DISP_BODY_ATR * atr_) & (body / rng >= DISP_BODY_RATIO)
    disp_bull = disp & (c > o)
    disp_bear = disp & (c < o)

    cols = {k: np.full(n, np.nan) for k in (
        "swing_high", "swing_low", "prev_swing_high", "prev_swing_low",
        "fvg_bull_top", "fvg_bull_bot", "fvg_bear_top", "fvg_bear_bot",
        "ifvg_bear_top", "ifvg_bear_bot", "ifvg_bull_top", "ifvg_bull_bot",
        "ob_bull_top", "ob_bull_bot", "ob_bear_top", "ob_bear_bot",
        "breaker_bear_top", "breaker_bear_bot", "breaker_bull_top", "breaker_bull_bot",
        "mitig_bear_top", "mitig_bear_bot", "mitig_bull_top", "mitig_bull_bot")}
    flags = {k: np.zeros(n, np.int8) for k in (
        "sweep_bsl", "sweep_ssl", "bos_bull", "bos_bear", "choch_bull", "choch_bear", "mss_bull", "mss_bear",
        "fvg_bull_new", "fvg_bear_new", "in_fvg_bull", "in_fvg_bear", "fvg_bull_first_touch", "fvg_bear_first_touch",
        "ifvg_bear_retest", "ifvg_bull_retest", "in_ob_bull", "in_ob_bear",
        "breaker_bear_retest", "breaker_bull_retest", "mitig_bear_retest", "mitig_bull_retest", "eq_highs", "eq_lows")}
    ms_trend = np.zeros(n, np.int8)

    sh = sl = psh = psl = np.nan
    sh_broken = sl_broken = True
    trend = 0
    fb = fs = None           # active FVG zones [bot, top, touched]
    ifb = ifs = None         # inverse FVG zones
    obb = obs = None         # order blocks [bot, top]
    brb = brs = None         # breakers
    mtb = mts = None         # mitigation blocks
    k = SWING_K
    for i in range(n):
        # swings confirmed at i (pivot at i-k)
        j = i - k
        if j >= 0 and is_sh[j]:
            psh, sh, sh_broken = sh, h[j], False
        if j >= 0 and is_sl[j]:
            psl, sl, sl_broken = sl, l[j], False
        # sweeps of the standing liquidity (level must pre-date this bar)
        if not np.isnan(sh) and h[i] > sh and c[i] < sh:
            flags["sweep_bsl"][i] = 1
        if not np.isnan(sl) and l[i] < sl and c[i] > sl:
            flags["sweep_ssl"][i] = 1
        a_i = atr_[i] if not np.isnan(atr_[i]) else 0.0
        if not np.isnan(sh) and not np.isnan(psh) and abs(sh - psh) <= EQ_TOL * a_i:
            flags["eq_highs"][i] = 1
        if not np.isnan(sl) and not np.isnan(psl) and abs(sl - psl) <= EQ_TOL * a_i:
            flags["eq_lows"][i] = 1
        # structure breaks
        if not sh_broken and c[i] > sh:
            sh_broken = True
            if trend == -1:
                flags["choch_bull"][i] = 1
                if disp_bull[max(0, i - MSS_LOOKBACK + 1):i + 1].any():
                    flags["mss_bull"][i] = 1
                if not np.isnan(psl) and not np.isnan(sl) and sl > psl:  # higher low: failure swing
                    for t in range(i - 1, max(-1, i - OB_LOOKBACK - 1), -1):
                        if c[t] < o[t]:
                            mtb = [l[t], h[t]]
                            break
            else:
                flags["bos_bull"][i] = 1
            trend = 1
            for t in range(i - 1, max(-1, i - OB_LOOKBACK - 1), -1):
                if c[t] < o[t]:
                    obb = [l[t], h[t]]
                    break
        if not sl_broken and c[i] < sl:
            sl_broken = True
            if trend == 1:
                flags["choch_bear"][i] = 1
                if disp_bear[max(0, i - MSS_LOOKBACK + 1):i + 1].any():
                    flags["mss_bear"][i] = 1
                if not np.isnan(psh) and not np.isnan(sh) and sh < psh:  # lower high: failure swing
                    for t in range(i - 1, max(-1, i - OB_LOOKBACK - 1), -1):
                        if c[t] > o[t]:
                            mts = [l[t], h[t]]
                            break
            else:
                flags["bos_bear"][i] = 1
            trend = -1
            for t in range(i - 1, max(-1, i - OB_LOOKBACK - 1), -1):
                if c[t] > o[t]:
                    obs = [l[t], h[t]]
                    break
        ms_trend[i] = trend
        # zone interactions (zones created on earlier bars only)
        # retests of zones that existed before this bar are checked first
        if ifs is not None:
            if c[i] > ifs[1]:
                ifs = None
            elif h[i] >= ifs[0] and c[i] < ifs[0]:
                flags["ifvg_bear_retest"][i] = 1
        if ifb is not None:
            if c[i] < ifb[0]:
                ifb = None
            elif l[i] <= ifb[1] and c[i] > ifb[1]:
                flags["ifvg_bull_retest"][i] = 1
        if brs is not None:
            if c[i] > brs[1]:
                brs = None
            elif h[i] >= brs[0] and c[i] < brs[0]:
                flags["breaker_bear_retest"][i] = 1
        if brb is not None:
            if c[i] < brb[0]:
                brb = None
            elif l[i] <= brb[1] and c[i] > brb[1]:
                flags["breaker_bull_retest"][i] = 1
        if fb is not None:
            if c[i] < fb[0]:
                ifs, fb = [fb[0], fb[1]], None      # bull FVG fails -> bearish iFVG
            elif l[i] <= fb[1]:
                flags["in_fvg_bull"][i] = 1
                if not fb[2]:
                    flags["fvg_bull_first_touch"][i] = 1
                    fb[2] = True
        if fs is not None:
            if c[i] > fs[1]:
                ifb, fs = [fs[0], fs[1]], None
            elif h[i] >= fs[0]:
                flags["in_fvg_bear"][i] = 1
                if not fs[2]:
                    flags["fvg_bear_first_touch"][i] = 1
                    fs[2] = True
        if obb is not None and not flags["bos_bull"][i] and not flags["choch_bull"][i]:
            if c[i] < obb[0]:
                brs, obb = [obb[0], obb[1]], None   # failed bullish OB -> bearish breaker
            elif l[i] <= obb[1]:
                flags["in_ob_bull"][i] = 1
        if obs is not None and not flags["bos_bear"][i] and not flags["choch_bear"][i]:
            if c[i] > obs[1]:
                brb, obs = [obs[0], obs[1]], None
            elif h[i] >= obs[0]:
                flags["in_ob_bear"][i] = 1
        if mts is not None:
            if c[i] > mts[1]:
                mts = None
            elif h[i] >= mts[0] and c[i] < mts[1] and not flags["choch_bear"][i]:
                flags["mitig_bear_retest"][i] = 1
        if mtb is not None:
            if c[i] < mtb[0]:
                mtb = None
            elif l[i] <= mtb[1] and c[i] > mtb[0] and not flags["choch_bull"][i]:
                flags["mitig_bull_retest"][i] = 1
        # new FVGs at close of i (usable from next bar)
        if i >= 2 and l[i] > h[i - 2] and (l[i] - h[i - 2]) >= FVG_MIN_ATR * a_i:
            fb = [h[i - 2], l[i], False]
            flags["fvg_bull_new"][i] = 1
        if i >= 2 and h[i] < l[i - 2] and (l[i - 2] - h[i]) >= FVG_MIN_ATR * a_i:
            fs = [h[i], l[i - 2], False]
            flags["fvg_bear_new"][i] = 1
        # snapshot active levels/zones (state after bar i)
        cols["swing_high"][i], cols["swing_low"][i] = sh, sl
        cols["prev_swing_high"][i], cols["prev_swing_low"][i] = psh, psl
        for name, z in (("fvg_bull", fb), ("fvg_bear", fs), ("ifvg_bear", ifs), ("ifvg_bull", ifb),
                        ("ob_bull", obb), ("ob_bear", obs), ("breaker_bear", brs), ("breaker_bull", brb),
                        ("mitig_bear", mts), ("mitig_bull", mtb)):
            if z is not None:
                cols[f"{name}_bot"][i], cols[f"{name}_top"][i] = z[0], z[1]

    out = pd.DataFrame({**cols, **flags}, index=df.index)
    out["ms_trend"] = ms_trend
    out["displacement_bull"] = disp_bull.astype(np.int8)
    out["displacement_bear"] = disp_bear.astype(np.int8)
    rngsw = out["swing_high"] - out["swing_low"]
    out["pd_pos"] = ((df["close"] - out["swing_low"]) / rngsw.where(rngsw > 0)).clip(-0.5, 1.5)
    out["discount"] = (out["pd_pos"] < 0.5).astype(np.int8)
    out["premium"] = (out["pd_pos"] > 0.5).astype(np.int8)
    for ev in ("sweep_bsl", "sweep_ssl", "bos_bull", "bos_bear", "choch_bull", "choch_bear", "mss_bull",
               "mss_bear", "displacement_bull", "displacement_bear", "fvg_bull_new", "fvg_bear_new"):
        out[f"{ev}_r{RECENT}"] = out[ev].rolling(RECENT, min_periods=1).max().astype(np.int8)
    return out.copy()


def _completed_window_levels(df: pd.DataFrame, tz: str, start: str, end: str, prefix: str) -> pd.DataFrame:
    """H/L of the most recent COMPLETED occurrence of a daily time window."""
    mask = in_window(df.index, tz, start, end).to_numpy()
    if not mask.any():
        return pd.DataFrame({f"{prefix}_high": np.nan, f"{prefix}_low": np.nan}, index=df.index)
    # occurrence id: increments at each window start
    starts = mask & ~np.r_[False, mask[:-1]]
    occ = np.cumsum(starts)
    sub = df.loc[mask, ["high", "low", "close_time"]].copy()
    sub["occ"] = occ[mask]
    g = sub.groupby("occ").agg(high=("high", "max"), low=("low", "min"), end=("close_time", "max"))
    # window must be over: also the bar after the last in-window bar must exist -> use end time
    g["end"] = pd.to_datetime(g["end"], utc=True)
    g = g.sort_values("end")
    left = df[["close_time"]].reset_index()
    m = pd.merge_asof(left.sort_values("close_time"), g.rename(columns={"end": "close_time_w"}),
                      left_on="close_time", right_on="close_time_w", direction="backward")
    m = m.set_index("ts").reindex(df.index)
    # inside a running window, the "completed" value is the previous occurrence -> asof handles it,
    # except the window's final bar (its close == window end): that is complete at that bar's close. OK.
    return pd.DataFrame({f"{prefix}_high": m["high"].values, f"{prefix}_low": m["low"].values}, index=df.index)


def session_levels(df: pd.DataFrame, session_times: dict) -> pd.DataFrame:
    out = pd.DataFrame(index=df.index)
    day = trading_day_key(df.index).normalize()
    daily = df.groupby(day).agg(h=("high", "max"), l=("low", "min"))
    prev = daily.shift(1)
    out["pdh"] = prev["h"].reindex(day).to_numpy()
    out["pdl"] = prev["l"].reindex(day).to_numpy()
    week = pd.PeriodIndex(day, freq="W-SUN")
    weekly = df.groupby(week).agg(h=("high", "max"), l=("low", "min"))
    pw = weekly.shift(1)
    out["pwh"] = pw["h"].reindex(week).to_numpy()
    out["pwl"] = pw["l"].reindex(week).to_numpy()
    for name in ("asia", "london", "newyork"):
        t = session_times[name]
        lv = _completed_window_levels(df, t["tz"], t["start"], t["end"], name)
        out[f"{name}_high"], out[f"{name}_low"] = lv[f"{name}_high"], lv[f"{name}_low"]
    orl = _completed_window_levels(df, "America/New_York", "09:30", "10:00", "or")
    # opening range only meaningful for the same NY day
    ny = df.index.tz_convert("America/New_York")
    after_or = (ny.hour * 60 + ny.minute) >= 600
    out["or_high"] = orl["or_high"].where(after_or)
    out["or_low"] = orl["or_low"].where(after_or)
    nyd = pd.Series(ny.date, index=df.index)
    mo = df["open"].groupby(nyd.values).first()
    out["midnight_open"] = nyd.map(mo).to_numpy()
    c, h, l = df["close"], df["high"], df["low"]
    out["above_midnight_open"] = (c > out["midnight_open"]).astype(np.int8)
    for lvl in ("pdh", "pwh", "asia_high", "london_high", "newyork_high", "or_high"):
        out[f"sweep_{lvl}"] = ((h > out[lvl]) & (c < out[lvl])).astype(np.int8)
        out[f"above_{lvl}"] = (c > out[lvl]).astype(np.int8)
    for lvl in ("pdl", "pwl", "asia_low", "london_low", "newyork_low", "or_low"):
        out[f"sweep_{lvl}"] = ((l < out[lvl]) & (c > out[lvl])).astype(np.int8)
        out[f"below_{lvl}"] = (c < out[lvl]).astype(np.int8)
    for ev in ("sweep_pdh", "sweep_pdl", "sweep_asia_high", "sweep_asia_low", "sweep_london_high", "sweep_london_low"):
        out[f"{ev}_r{RECENT}"] = out[ev].rolling(RECENT, min_periods=1).max().astype(np.int8)
    dr = (out["pdh"] - out["pdl"]).where(lambda x: x > 0)
    out["daily_range_pos"] = ((c - out["pdl"]) / dr).clip(-1, 2)
    wr = (out["pwh"] - out["pwl"]).where(lambda x: x > 0)
    out["weekly_range_pos"] = ((c - out["pwl"]) / wr).clip(-1, 2)
    return out.copy()
