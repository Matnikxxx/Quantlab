import numpy as np
import pandas as pd
import pytest

from conftest import bars
from quantlab.config import DEFAULTS
from quantlab.features.core import core_features
from quantlab.features.ict import session_levels, structure
from quantlab.features.pipeline import FORWARD_PREFIX, add_forward_labels, build, feature_registry
from quantlab.sessions import in_window, session_label
from quantlab.synthetic import synthetic_m1

ST = DEFAULTS["session_times"]


def test_features_are_causal():
    """Appending/altering FUTURE candles must not change any feature value in the past."""
    m1 = synthetic_m1(days=20, seed=7)
    cut = m1.index[len(m1) * 2 // 3]
    full = build(m1, "5m", ["15m", "1h", "4h", "1d"])
    future = m1[m1.index >= cut].copy()
    future[["open", "high", "low", "close"]] *= 1.07  # very different future
    alt = build(pd.concat([m1[m1.index < cut], future]), "5m", ["15m", "1h", "4h", "1d"])
    # compare bars whose 5m bar AND every HTF context closed before the cut
    past = full.index[full["close_time"] <= cut]
    a, b = full.loc[past], alt.loc[past]
    num = [c for c in a.columns if a[c].dtype != object and c != "close_time"]
    diff = (a[num] - b[num]).abs().max()
    leaking = diff[diff > 1e-9]
    assert leaking.empty, f"look-ahead leakage in {list(leaking.index)[:10]}"


def test_forward_labels_not_in_registry():
    assert not any(c.startswith(FORWARD_PREFIX) for c in feature_registry())


def test_fvg_detection_and_first_touch():
    rows = [(100, 101, 99, 100)] * 20 + [(100, 102, 99, 101.5), (101.5, 110, 101.5, 109), (109, 112, 105, 111),
                                         (111, 111.5, 104, 106), (106, 108, 103.9, 107)]
    df = bars(rows)
    core = core_features(df)
    s = structure(df, core["atr"].fillna(2.0))
    i = 22  # low[22]=105 > high[20]=102 -> bullish FVG [102, 105]
    assert s["fvg_bull_new"].iloc[i] == 1
    assert (s["fvg_bull_bot"].iloc[i], s["fvg_bull_top"].iloc[i]) == (102, 105)
    assert s["in_fvg_bull"].iloc[23] == 1 and s["fvg_bull_first_touch"].iloc[23] == 1
    assert s["fvg_bull_first_touch"].iloc[24] == 0


def test_swing_confirmation_lag_sweep_and_choch():
    # swing low at bar 5 (90), confirmed at bar 7
    rows = [(100, 101, 99, 100), (100, 100, 97, 98), (98, 98, 95, 96), (96, 96, 93, 94), (94, 94, 92, 93),
            (93, 93, 90, 91), (91, 95, 91, 94), (94, 97, 93, 96), (96, 98, 95, 97), (97, 97, 89, 92)]
    df = bars(rows)
    s = structure(df, pd.Series(2.0, index=df.index))
    assert np.isnan(s["swing_low"].iloc[6]) and s["swing_low"].iloc[7] == 90
    assert s["sweep_ssl"].iloc[9] == 1      # wick below 90, close back above


def test_bos_and_choch():
    up = [(100 + i, 101 + i, 99 + i, 100.5 + i) for i in range(6)]
    pull = [(105, 105.5, 102, 102.5), (102.5, 103, 101, 101.5), (101.5, 104, 101.2, 103.5), (103.5, 104.5, 103, 104)]
    rally = [(104, 108, 103.8, 107.8)]
    df = bars(up + pull + rally)
    s = structure(df, pd.Series(1.0, index=df.index))
    assert s["bos_bull"].sum() + s["choch_bull"].sum() >= 1


def test_london_session_dst():
    summer = pd.DatetimeIndex([pd.Timestamp("2024-07-01 07:00", tz="UTC")])
    winter = pd.DatetimeIndex([pd.Timestamp("2024-01-08 07:00", tz="UTC")])
    assert in_window(summer, "Europe/London", "08:00", "16:30").iloc[0]
    assert not in_window(winter, "Europe/London", "08:00", "16:30").iloc[0]
    ny = pd.DatetimeIndex([pd.Timestamp("2024-07-01 13:45", tz="UTC")])
    assert session_label(ny, ST).iloc[0] == "overlap"


def test_asian_range_only_after_completion_and_pdh():
    m1 = synthetic_m1(days=6, seed=2, start="2024-06-03")
    f = build(m1, "5m", ["1h"])
    ny = f.index.tz_convert("America/New_York")
    # during an Asian session (NY 19:00-24:00) asia_high must equal the PREVIOUS completed range
    lv = f[(ny.hour == 21) & (ny.day == 5)]
    prev = m1[(m1.index.tz_convert("America/New_York").hour >= 19) & (m1.index.tz_convert("America/New_York").day == 4)]
    assert lv["asia_high"].iloc[0] == pytest.approx(prev["high"].max())
    # previous day high from the 17:00 NY roll
    assert f["pdh"].notna().any()


def test_mtf_join_uses_only_closed_htf_bars():
    m1 = synthetic_m1(days=10, seed=5)
    f = build(m1, "5m", ["1h"])
    from quantlab.data.resample import resample
    h1 = resample(m1, "1h")
    from quantlab.features.core import core_features as cf
    h1f = cf(h1)
    row = f.iloc[500]
    closed = h1[h1["close_time"] <= row["close_time"]]
    assert row["h1_trend"] == h1f.loc[closed.index[-1], "trend"]


def test_news_calendar_official_dates_and_window():
    from quantlab.news import events, news_features
    ev = events()
    days = {(str(t.tz_convert("America/New_York").date()), e) for t, e in zip(ev["ts"], ev["event"])}
    assert ("2024-11-07", "FOMC") in days and ("2025-10-24", "CPI") in days and ("2025-11-20", "NFP") in days
    assert ("2025-10-03", "NFP") not in days  # cancelled in the 2025 shutdown: the first-Friday rule must not re-add it
    assert ("2028-01-07", "NFP") in days       # years without official dates fall back to the rule
    idx = pd.date_range("2024-11-07 13:00", "2024-11-07 21:00", freq="5min", tz="America/New_York").tz_convert("UTC")
    f = news_features(idx)
    ny = idx.tz_convert("America/New_York")
    win = set(ny[f["news_window"].to_numpy() == 1].strftime("%H:%M"))
    assert f["news_day"].all() and win == {f"{h}:{m:02d}" for h, m in [(13, 45), (13, 50), (13, 55)] + [(14, x) for x in range(0, 30, 5)]}
