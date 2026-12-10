"""Candle validation. Invalid rows are removed AND reported; nothing is silently accepted."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

from .. import instruments


@dataclass
class QualityReport:
    symbol: str
    rows_in: int = 0
    rows_out: int = 0
    duplicates: int = 0
    conflicting_duplicates: int = 0
    invalid_ohlc: int = 0
    non_positive_or_nan: int = 0
    out_of_sane_range: int = 0
    misaligned_timestamps: int = 0
    future_or_incomplete: int = 0
    outliers_flagged: int = 0
    missing_minutes_in_session: int = 0
    gaps: list = field(default_factory=list)  # largest unexpected gaps
    first: str | None = None
    last: str | None = None
    stale_minutes: float | None = None

    def to_dict(self):
        return asdict(self)


def _expected_break(start: pd.Timestamp, end: pd.Timestamp) -> bool:
    """Weekend closure, the daily CFD maintenance break (~21:00-23:15 UTC, DST dependent), or, for
    regular-hours-only data (ETF proxies), the overnight/holiday gap that ends at the 09:30 New York open."""
    ny = end.tz_convert("America/New_York")
    if (ny.hour, ny.minute) == (9, 30):
        return True
    if (end - start) >= pd.Timedelta(hours=30):
        return start.weekday() >= 4 and end.weekday() in (6, 0)  # Fri->Sun/Mon
    if (end - start) <= pd.Timedelta(minutes=135):
        return 19 <= start.hour <= 23
    # holiday early closes / weekend from Friday 20:00 UTC
    return start.weekday() == 4 and start.hour >= 19 and end.weekday() in (6, 0)


def validate_candles(df: pd.DataFrame, symbol: str, freq: str = "1min", now: pd.Timestamp | None = None,
                     outlier_k: float = 15.0) -> tuple[pd.DataFrame, QualityReport]:
    rep = QualityReport(symbol=symbol, rows_in=len(df))
    if df.empty:
        return df, rep
    inst = instruments.get(symbol)
    df = df.copy()
    if df.index.tz is None:
        raise ValueError("timestamps must be timezone-aware (UTC)")
    df.index = df.index.tz_convert("UTC")
    step = pd.Timedelta(freq)
    mis = df.index.floor(step) != df.index
    rep.misaligned_timestamps = int(mis.sum())
    df = df[~mis]
    dup = df.index.duplicated(keep="first")
    if dup.any():
        dups = df[df.index.duplicated(keep=False)]
        conflicting = dups.groupby(level=0)[["open", "high", "low", "close"]].nunique().max(axis=1) > 1
        rep.conflicting_duplicates = int(conflicting.sum())
    rep.duplicates = int(dup.sum())
    df = df[~dup].sort_index()
    px = df[["open", "high", "low", "close"]]
    bad = px.isna().any(axis=1) | (px <= 0).any(axis=1)
    rep.non_positive_or_nan = int(bad.sum())
    df = df[~bad]
    lo, hi = inst.sane_range
    oor = (df[["low", "high"]] < lo).any(axis=1) | (df[["low", "high"]] > hi).any(axis=1)
    rep.out_of_sane_range = int(oor.sum())
    df = df[~oor]
    inv = (df["high"] < df[["open", "close"]].max(axis=1)) | (df["low"] > df[["open", "close"]].min(axis=1)) | (df["high"] < df["low"])
    rep.invalid_ohlc = int(inv.sum())
    df = df[~inv]
    if now is not None:
        fut = df.index + step > now
        rep.future_or_incomplete = int(fut.sum())
        df = df[~fut]
    # Outliers: bar range or close-to-close jump far beyond robust scale. Flagged, kept.
    if len(df) > 50:
        r = np.log(df["close"]).diff().abs()
        rng = (df["high"] - df["low"]) / df["close"]
        mad_r = r.rolling(500, min_periods=50).median().bfill()
        mad_g = rng.rolling(500, min_periods=50).median().bfill()
        flag = (r > outlier_k * mad_r.clip(lower=1e-6)) | (rng > outlier_k * mad_g.clip(lower=1e-6))
        df["outlier"] = flag.fillna(False).astype(bool)
        rep.outliers_flagged = int(df["outlier"].sum())
    else:
        df["outlier"] = False
    # Missing-candle detection
    if len(df) > 1:
        idx = df.index
        gaps = idx[1:] - idx[:-1]
        gi = np.where(gaps > step)[0]
        unexpected = []
        for i in gi:
            a, b = idx[i], idx[i + 1]
            if not _expected_break(a, b):
                missing = int((b - a) / step) - 1
                rep.missing_minutes_in_session += missing
                unexpected.append((missing, a.isoformat(), b.isoformat()))
        rep.gaps = [{"missing": m, "after": a, "before": b} for m, a, b in sorted(unexpected, reverse=True)[:20]]
    rep.rows_out = len(df)
    rep.first, rep.last = df.index[0].isoformat(), df.index[-1].isoformat()
    if now is not None:
        rep.stale_minutes = round((now - df.index[-1]).total_seconds() / 60, 1)
    return df, rep


def is_fresh(last_ts: pd.Timestamp, now: pd.Timestamp, max_minutes: float = 30, rth_only: bool = False) -> bool:
    """Freshness only matters while the market is open: Sun 23:00 - Fri 21:00 UTC approx for CFDs,
    09:30-16:00 New York on weekdays for regular-hours data (holidays then read as stale: no decisions)."""
    wd, h = now.weekday(), now.hour
    market_closed = wd == 5 or (wd == 6 and h < 23) or (wd == 4 and h >= 21)
    if rth_only:
        ny = now.tz_convert("America/New_York")
        market_closed = ny.weekday() >= 5 or not (9 * 60 + 30 + max_minutes <= ny.hour * 60 + ny.minute <= 16 * 60)
    return market_closed or (now - last_ts) <= pd.Timedelta(minutes=max_minutes)
