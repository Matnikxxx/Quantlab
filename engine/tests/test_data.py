import io
import lzma
import struct
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest

from quantlab.cloud import LocalBackend
from quantlab.data import providers
from quantlab.data.collect import collect
from quantlab.data.providers import CsvProvider, DukascopyProvider, RateLimited, decode_candles, strip_filler
from quantlab.data.resample import resample
from quantlab.data.store import CandleStore
from quantlab.data.validate import is_fresh, validate_candles
from quantlab.synthetic import synthetic_m1


def bi5(records):
    raw = b"".join(struct.pack(">5if", *r) for r in records)
    return lzma.compress(raw, format=lzma.FORMAT_ALONE)


def test_decode_candles_and_strip_filler():
    day = datetime(2025, 1, 6, tzinfo=timezone.utc)
    raw = bi5([(0, 20000000, 20001000, 19999000, 20002000, 5.0),   # open, close, low, high
               (60, 20001000, 20001000, 20001000, 20001000, 0.0)])  # filler
    df = decode_candles(raw, day, 1000.0)
    assert df.iloc[0][["open", "high", "low", "close"]].tolist() == [20000.0, 20002.0, 19999.0, 20001.0]
    assert df.index[1] == pd.Timestamp("2025-01-06 00:01", tz="UTC")
    clean, n = strip_filler(df)
    assert n == 1 and len(clean) == 1


class FakeResp:
    def __init__(self, code, content=b""):
        self.status_code, self.content = code, content


class FakeSession:
    def __init__(self, codes):
        self.codes, self.calls = list(codes), 0

    def get(self, url, timeout):
        self.calls += 1
        return FakeResp(self.codes.pop(0), bi5([(0, 1, 1, 1, 1, 1.0)]) if True else b"")


def test_provider_backoff_on_429_then_success():
    s = FakeSession([429, 429, 200])
    p = DukascopyProvider(session=s, sleep=lambda x: None, min_interval=0)
    p.fetch_day("NAS100", date(2025, 1, 6))
    assert s.calls == 3 and p.stats.rate_limited == 2


def test_provider_gives_up_and_raises():
    p = DukascopyProvider(session=FakeSession([429] * 10), sleep=lambda x: None, min_interval=0, max_retries=2)
    with pytest.raises(RateLimited):
        p.fetch_day("NAS100", date(2025, 1, 6))


def test_url_months_are_zero_based():
    u = DukascopyProvider().url_day("NAS100", date(2025, 1, 6))
    assert u.endswith("/USATECHIDXUSD/2025/00/06/BID_candles_min_1.bi5")


def test_csv_import_formats():
    mt4 = "2024.06.03,13:30,18000.1,18010.0,17995.5,18005.2,120\n2024.06.03,13:31,18005.2,18006,18001,18002,80\n"
    df = CsvProvider(tz="Europe/London").load(io.StringIO(mt4))
    assert df.index[0] == pd.Timestamp("2024-06-03 12:30", tz="UTC")  # BST -> UTC
    hdr = "Gmt time,Open,High,Low,Close,Volume\n03.06.2024 13:30:00.000,1,2,0.5,1.5,10\n"
    df2 = CsvProvider().load(io.StringIO(hdr))
    assert df2["high"].iloc[0] == 2.0


def test_validation_flags_problems():
    m = synthetic_m1(days=3)
    dup = m.iloc[[10]].copy()
    dup["close"] += 5
    bad = m.iloc[[20]].copy()
    bad.index = bad.index + pd.Timedelta(seconds=1)
    df = pd.concat([m, dup, bad])
    df.iloc[30, df.columns.get_loc("high")] = df.iloc[30]["low"] - 1   # invalid OHLC
    gap = df.drop(df.index[100:110])                                      # in-session gap
    clean, rep = validate_candles(gap, "NAS100")
    assert rep.duplicates == 1 and rep.conflicting_duplicates == 1
    assert rep.misaligned_timestamps == 1 and rep.invalid_ohlc == 1
    assert rep.missing_minutes_in_session >= 10
    assert clean.index.is_unique and clean.index.is_monotonic_increasing


def test_weekend_gap_not_reported_missing():
    m = synthetic_m1(days=8)
    _, rep = validate_candles(m, "NAS100")
    assert rep.missing_minutes_in_session == 0


def test_incomplete_candle_dropped_and_freshness():
    m = synthetic_m1(days=1)
    now = m.index[-1] + pd.Timedelta(seconds=30)  # last minute still forming
    clean, rep = validate_candles(m, "NAS100", now=now)
    assert rep.future_or_incomplete == 1 and clean.index[-1] == m.index[-2]
    assert not is_fresh(pd.Timestamp("2024-06-04 10:00", tz="UTC"), pd.Timestamp("2024-06-04 11:00", tz="UTC"))
    assert is_fresh(pd.Timestamp("2024-06-07 20:00", tz="UTC"), pd.Timestamp("2024-06-08 12:00", tz="UTC"))  # Saturday


def test_resample_values_and_close_time():
    m = synthetic_m1(days=2)
    r5 = resample(m, "5m")
    first = m.iloc[:5]
    row = r5.iloc[0]
    assert row["open"] == first["open"].iloc[0] and row["close"] == first["close"].iloc[-1]
    assert row["high"] == first["high"].max() and row["low"] == first["low"].min()
    assert row["close_time"] == r5.index[0] + pd.Timedelta(minutes=5)


def test_daily_bars_anchor_17_ny_across_dst():
    winter = synthetic_m1(days=3, start="2024-01-08")
    summer = synthetic_m1(days=3, start="2024-07-08")
    dw, ds = resample(winter, "1d"), resample(summer, "1d")
    # a full trading day closes at 17:00 New York = 22:00 UTC (winter) / 21:00 UTC (summer)
    assert (dw["close_time"].dt.hour == 22).all()
    assert (ds["close_time"].dt.hour == 21).all()
    h4 = resample(summer, "4h")
    assert (h4["close_time"].dt.hour % 4 == 1).all()  # 17:00 NY anchor -> 21,1,5,... UTC in summer


def test_store_roundtrip_and_incremental_collect(tmp_path):
    backend = LocalBackend(tmp_path / "b")
    calls = []

    class Fake:
        name, volume_type = "dukascopy", "tick"

        def fetch_day(self, sym, d):
            calls.append(d)
            m = synthetic_m1(days=1, start=str(d))
            return m

    rep = collect(backend, ["NAS100"], date(2024, 1, 1), date(2024, 2, 5), provider=Fake(), cache_dir=tmp_path / "c")
    jan = [c for c in calls if c.month == 1]
    assert len(jan) == 27  # 31 days minus 4 Saturdays
    st = CandleStore(backend, tmp_path / "c")
    man = st.manifest("NAS100")
    assert man["months"]["2024-01"]["complete"] is True
    calls.clear()
    collect(backend, ["NAS100"], date(2024, 1, 1), date(2024, 2, 5), provider=Fake(), cache_dir=tmp_path / "c")
    assert all(c.month == 2 for c in calls)  # January is never downloaded again
    df = st.load("NAS100", date(2024, 1, 1), date(2024, 1, 31))
    assert df.index.is_unique and len(df) > 20000
    assert rep["symbols"]["NAS100"]["coverage"]["rows_1m"] > 0


def test_collect_outage_does_not_mark_complete(tmp_path):
    backend = LocalBackend(tmp_path)

    class Flaky:
        name, volume_type = "dukascopy", "tick"
        n = 0

        def fetch_day(self, sym, d):
            Flaky.n += 1
            if Flaky.n == 5:
                raise providers.ProviderError("HTTP 503")
            return synthetic_m1(days=1, start=str(d))

    rep = collect(backend, ["US30"], date(2024, 1, 1), date(2024, 1, 31), provider=Flaky(), cache_dir=tmp_path / "c")
    assert rep["outage"] is True
    man = CandleStore(backend, tmp_path / "c").manifest("US30")
    assert man["months"]["2024-01"]["complete"] is False
