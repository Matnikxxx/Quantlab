"""Scheduled high-impact US economic releases ("red folder" news).

Sources, in order:
  1. shared/news_calendar.csv  (date,time_ny,event) - official dates you add, e.g. FOMC / CPI.
  2. Non-Farm Payrolls by rule: first Friday of the month, 08:30 New York. BLS occasionally moves it
     (holidays, shutdowns); the rule is labelled approximate and can be overridden by the CSV.
No calendar is fetched from the internet: the official calendar hosts are not reachable from the
research runners, and no dates are invented here.
"""
from __future__ import annotations

import csv
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

CSV = Path(__file__).resolve().parents[2] / "shared" / "news_calendar.csv"
# US data release clock times (New York); used for the date-independent release_window feature
RELEASE_TIMES = ("08:30", "10:00", "14:00")


def _first_fridays(y0: int, y1: int):
    for y in range(y0, y1 + 1):
        for m in range(1, 13):
            d = date(y, m, 1)
            yield d + timedelta(days=(4 - d.weekday()) % 7)


@lru_cache(maxsize=4)
def events(y0: int = 2015, y1: int = 2035, path: str = str(CSV)) -> pd.DataFrame:
    """DataFrame[ts (UTC), event, source]."""
    rows = []
    listed = set()
    p = Path(path)
    if p.exists():
        with p.open(encoding="utf-8") as fh:
            for r in csv.DictReader(line for line in fh if not line.startswith("#")):
                if not r.get("date"):
                    continue
                d = date.fromisoformat(r["date"].strip())
                ev = (r.get("event") or "").strip().upper()
                rows.append((d, (r.get("time_ny") or "08:30").strip(), ev, "calendar"))
                listed.add((d.year, d.month, ev))
    for d in _first_fridays(y0, y1):
        if (d.year, d.month, "NFP") not in listed:
            rows.append((d, "08:30", "NFP", "rule:first-friday (approximate)"))
    if not rows:
        return pd.DataFrame(columns=["ts", "event", "source"])
    df = pd.DataFrame(rows, columns=["date", "time", "event", "source"])
    ts = pd.to_datetime(df["date"].astype(str) + " " + df["time"]).dt.tz_localize("America/New_York").dt.tz_convert("UTC")
    return pd.DataFrame({"ts": ts, "event": df["event"], "source": df["source"]}).sort_values("ts").reset_index(drop=True)


def news_features(idx: pd.DatetimeIndex, before_min: int = 15, after_min: int = 30) -> pd.DataFrame:
    """news_day: a listed high-impact release falls on this New York calendar day (known in advance).
    news_window: bar starts within [release - before_min, release + after_min).
    release_window: same window around the standard 08:30/10:00/14:00 NY release times, every weekday."""
    ev = events()
    ny = idx.tz_convert("America/New_York")
    out = pd.DataFrame(index=idx)
    days = set(ev["ts"].dt.tz_convert("America/New_York").dt.date) if len(ev) else set()
    out["news_day"] = np.isin(np.array(ny.date, dtype=object), list(days)).astype(np.int8) if days else np.int8(0)
    win = np.zeros(len(idx), bool)
    if len(ev):
        t = idx.as_unit("ns").asi8
        rel = ev["ts"].dt.as_unit("ns").astype("int64").to_numpy()
        j = np.searchsorted(rel, t + before_min * 60_000_000_000, side="right") - 1  # latest release <= t + before
        ok = j >= 0
        win[ok] = t[ok] < rel[j[ok]] + after_min * 60_000_000_000
    out["news_window"] = win.astype(np.int8)
    mins = ny.hour * 60 + ny.minute
    rw = np.zeros(len(idx), bool)
    for hhmm in RELEASE_TIMES:
        m = int(hhmm[:2]) * 60 + int(hhmm[3:])
        rw |= (mins >= m - before_min) & (mins < m + after_min)
    out["release_window"] = (rw & (ny.dayofweek < 5)).astype(np.int8)
    return out
