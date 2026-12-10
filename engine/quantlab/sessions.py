"""DST-aware trading sessions and ICT time windows.

Session windows are defined in local exchange time (Europe/London, America/New_York)
and evaluated per bar via zoneinfo, so daylight-saving shifts are handled
(e.g. London 08:00 is 07:00 UTC in summer and 08:00 UTC in winter).
"""
from __future__ import annotations

import pandas as pd

# ICT kill zones, New York local time (commonly cited definitions).
KILL_ZONES = {
    "asian_kz": ("20:00", "00:00"),
    "london_kz": ("02:00", "05:00"),
    "ny_am_kz": ("07:00", "10:00"),
    "london_close_kz": ("10:00", "12:00"),
}


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def in_window(idx: pd.DatetimeIndex, tz: str, start: str, end: str) -> pd.Series:
    local = idx.tz_convert(tz)
    mins = local.hour * 60 + local.minute
    a, b = _minutes(start), _minutes(end)
    mask = (mins >= a) & (mins < b) if a < b else ((mins >= a) | (mins < b))
    return pd.Series(mask, index=idx)


def session_flags(idx: pd.DatetimeIndex, session_times: dict) -> pd.DataFrame:
    out = pd.DataFrame(index=idx)
    for name, t in session_times.items():
        out[f"sess_{name}"] = in_window(idx, t["tz"], t["start"], t["end"]).astype("int8")
    for name, (a, b) in KILL_ZONES.items():
        out[f"kz_{name.removesuffix('_kz')}"] = in_window(idx, "America/New_York", a, b).astype("int8")
    return out


def session_label(idx: pd.DatetimeIndex, session_times: dict) -> pd.Series:
    lon = in_window(idx, **_kw(session_times["london"]))
    ny = in_window(idx, **_kw(session_times["newyork"]))
    lab = pd.Series("off", index=idx, dtype=object)
    lab[lon.values] = "london"
    lab[ny.values] = "newyork"
    lab[(lon & ny).values] = "overlap"
    return lab


def _kw(t):
    return {"tz": t["tz"], "start": t["start"], "end": t["end"]}


def session_mask(idx: pd.DatetimeIndex, sessions: list, session_times: dict) -> pd.Series:
    m = pd.Series(False, index=idx)
    for s in sessions:
        m |= in_window(idx, **_kw(session_times[s]))
    return m
