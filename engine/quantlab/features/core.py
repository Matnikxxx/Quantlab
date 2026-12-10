"""Causal technical features. Every value at bar t uses only bars <= t."""
from __future__ import annotations

import numpy as np
import pandas as pd


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def rsi(c: pd.Series, n: int = 14) -> pd.Series:
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def _streak(sign: np.ndarray, want: int) -> np.ndarray:
    out = np.zeros(len(sign), dtype=np.int32)
    run = 0
    for i, s in enumerate(sign):
        run = run + 1 if s == want else 0
        out[i] = run
    return out


def core_features(df: pd.DataFrame) -> pd.DataFrame:
    o, h, l, c = df["open"], df["high"], df["low"], df["close"]
    f = pd.DataFrame(index=df.index)
    a = atr(df)
    f["atr"] = a
    rng = (h - l).replace(0, np.nan)
    f["ret1_atr"] = (c - c.shift(1)) / a
    f["ret3_atr"] = (c - c.shift(3)) / a
    f["ret12_atr"] = (c - c.shift(12)) / a
    f["range_atr"] = (h - l) / a
    f["body_atr"] = (c - o).abs() / a
    f["body_ratio"] = ((c - o).abs() / rng).fillna(0)
    f["upper_wick_ratio"] = ((h - np.maximum(o, c)) / rng).fillna(0)
    f["lower_wick_ratio"] = ((np.minimum(o, c) - l) / rng).fillna(0)
    f["close_pos"] = ((c - l) / rng).fillna(0.5)
    f["dir"] = np.sign(c - o)
    e20, e50 = c.ewm(span=20, adjust=False).mean(), c.ewm(span=50, adjust=False).mean()
    f["ema20"], f["ema50"] = e20, e50
    f["trend"] = np.sign(e20 - e50)
    f["ema_slope_atr"] = (e20 - e20.shift(5)) / a
    f["dist_ema50_atr"] = (c - e50) / a
    f["rsi14"] = rsi(c)
    sma, sd = c.rolling(20).mean(), c.rolling(20).std()
    f["z20"] = (c - sma) / sd.replace(0, np.nan)
    f["atr_rank"] = a.rolling(500, min_periods=100).rank(pct=True)
    f["vol_regime"] = pd.cut(f["atr_rank"], [-0.01, 0.33, 0.66, 1.01], labels=[0, 1, 2]).astype("float")
    f["compression12"] = (h.rolling(12).max() - l.rolling(12).min()) / a
    f["breakout_up20"] = (c > h.shift(1).rolling(20).max()).astype("int8")
    f["breakout_dn20"] = (c < l.shift(1).rolling(20).min()).astype("int8")
    s = np.sign((c - c.shift(1)).fillna(0).values)
    f["up_streak"] = _streak(s, 1)
    f["down_streak"] = _streak(s, -1)
    ny = df.index.tz_convert("America/New_York")
    f["ny_hour"] = ny.hour
    f["ny_minute_of_day"] = ny.hour * 60 + ny.minute
    f["dow"] = ny.dayofweek
    f["month"] = ny.month
    # trend regime: efficiency ratio over 48 bars (1 = straight line, 0 = noise)
    net = (c - c.shift(48)).abs()
    path = c.diff().abs().rolling(48).sum()
    f["efficiency48"] = net / path.replace(0, np.nan)
    f["trend_regime"] = (f["efficiency48"] > 0.3).astype("int8")
    return f
