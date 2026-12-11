"""SYNTHETIC candles for automated tests and the feature registry ONLY.

Never stored as market data and never used by the CLI; frames carry attrs["synthetic"] = True.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

_START = {"NAS100": 18000.0, "US30": 39000.0, "US500": 5200.0, "EURUSD": 1.08, "GBPUSD": 1.27, "XAUUSD": 2300.0}


def synthetic_m1(symbol: str = "NAS100", days: int = 10, seed: int = 0, start: str = "2024-03-04",
                 drift: float = 0.0, vol: float = 0.00025) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, periods=days * 1440, freq="1min", tz="UTC")
    # trading hours approx: Sun 23:00 - Fri 21:00 UTC, daily break 21:00-22:00 UTC
    wd, hr = idx.weekday, idx.hour
    open_ = ~((wd == 5) | ((wd == 6) & (hr < 23)) | ((wd == 4) & (hr >= 21)) | (hr == 21))
    idx = idx[open_]
    n = len(idx)
    ny_h = idx.tz_convert("America/New_York").hour
    sig = vol * np.where((ny_h >= 9) & (ny_h < 16), 1.6, np.where((ny_h >= 3) & (ny_h < 9), 1.1, 0.6))
    r = rng.standard_t(5, n) * sig / np.sqrt(5 / 3) + (drift(idx) if callable(drift) else drift)
    c = _START[symbol] * np.exp(np.cumsum(r))
    o = np.r_[c[0], c[:-1]]
    spread = np.abs(rng.normal(0, sig * c * 0.6, n))
    h = np.maximum(o, c) + spread * rng.random(n)
    l = np.minimum(o, c) - spread * rng.random(n)
    df = pd.DataFrame({"open": o, "high": h, "low": l, "close": c,
                       "volume": rng.integers(20, 400, n).astype(float)}, index=pd.DatetimeIndex(idx, name="ts"))
    from . import instruments
    df = df.round(instruments.get(symbol).decimals)
    df["high"] = df[["open", "high", "close"]].max(axis=1)
    df["low"] = df[["open", "low", "close"]].min(axis=1)
    df.attrs["synthetic"] = True
    return df
