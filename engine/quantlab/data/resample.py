"""Derive higher timeframes from validated 1-minute candles.

Daily and 4H bars are anchored to the 17:00 America/New_York roll (the usual
CFD/FX trading-day boundary); this moves with US daylight saving, so a UTC
anchor would be wrong for half the year. Each bar carries `close_time`
(exclusive end of its period) so multi-timeframe joins only use closed bars.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

TF_MINUTES = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440}
NY = "America/New_York"
_SHIFT = pd.Timedelta(hours=7)  # 17:00 NY + 7h = midnight


def trading_day_key(idx: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """Naive timestamps shifted so that 17:00 New York becomes midnight."""
    return idx.tz_convert(NY).tz_localize(None) + _SHIFT


def _shifted_to_utc(naive: pd.DatetimeIndex) -> pd.DatetimeIndex:
    local = naive - _SHIFT
    # ambiguous (DST fall-back) -> standard time = later instant = conservative close
    amb = np.zeros(len(local), dtype=bool)
    return local.tz_localize(NY, ambiguous=amb, nonexistent="shift_forward").tz_convert("UTC")


def resample(m1: pd.DataFrame, tf: str) -> pd.DataFrame:
    if tf not in TF_MINUTES:
        raise ValueError(f"unknown timeframe {tf}")
    cols = ["open", "high", "low", "close", "volume"]
    if tf == "1m":
        out = m1[cols].copy()
        out["close_time"] = out.index + pd.Timedelta(minutes=1)
        return out
    if TF_MINUTES[tf] <= 60:
        key = m1.index.floor(f"{TF_MINUTES[tf]}min")
    else:
        key = trading_day_key(m1.index).floor("1D" if tf == "1d" else "4h")
    g = m1[cols].groupby(key)
    out = g.agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
    first_ts = pd.Series(m1.index, index=m1.index).groupby(key).first()
    if TF_MINUTES[tf] <= 60:
        out["close_time"] = pd.DatetimeIndex(out.index) + pd.Timedelta(minutes=TF_MINUTES[tf])
    else:
        out["close_time"] = _shifted_to_utc(pd.DatetimeIndex(out.index) + pd.Timedelta(minutes=TF_MINUTES[tf])).values
    out.index = pd.DatetimeIndex(first_ts.values, name="ts")
    if out.index.tz is None:
        out.index = out.index.tz_localize("UTC")
    out["close_time"] = pd.to_datetime(out["close_time"], utc=True)
    return out


def drop_incomplete(df: pd.DataFrame, now: pd.Timestamp) -> pd.DataFrame:
    """Remove the still-forming bar (close_time in the future)."""
    return df[df["close_time"] <= now]
