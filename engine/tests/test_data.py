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
    st = CandleStore(backend, tmp_path / "c", "dukascopy")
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
    man = CandleStore(backend, tmp_path / "c", "dukascopy").manifest("US30")
    assert man["months"]["2024-01"]["complete"] is False


class _Resp:
    def __init__(self, d):
        self._d = d

    def json(self):
        return self._d


class _TDSession:
    """Fake Twelve Data: 1-minute bars 14:30-20:59 UTC on weekdays; a capped page holds the newest bars."""
    def __init__(self, page, fail_first_with=None):
        self.page, self.calls, self.fail = page, [], fail_first_with

    def get(self, url, params, timeout, headers):
        self.calls.append((params, headers))
        if self.fail:
            d, self.fail = self.fail, None
            return _Resp(d)
        s = pd.Timestamp(params["start_date"], tz="UTC")
        e = pd.Timestamp(params["end_date"], tz="UTC")
        idx = [t for t in pd.date_range(s, e - pd.Timedelta("1min"), freq="1min")
               if t.weekday() < 5 and (14, 30) <= (t.hour, t.minute) <= (20, 59)][-self.page:]  # newest bars, like the API
        if not idx:
            return _Resp({"code": 400, "message": "No data is available on the specified dates.", "status": "error"})
        return _Resp({"values": [{"datetime": t.strftime("%Y-%m-%d %H:%M:%S"), "open": "500", "high": "501", "low": "499",
                                  "close": "500.5", "volume": "1000"} for t in idx]})


def test_twelvedata_pages_scales_and_sends_key_in_header():
    from quantlab.data.providers import TwelveDataProvider
    sess = _TDSession(page=100)
    p = TwelveDataProvider("k", session=sess, sleep=lambda s: None)
    p.PAGE = 100
    df = p.fetch_range("US500", date(2024, 6, 3), date(2024, 6, 3))
    assert len(df) == 390 and len(sess.calls) == 4  # 390 bars in pages of 100
    assert df["close"].iloc[0] == 5005.0  # SPY x 10
    assert df.index.is_monotonic_increasing and not df.index.duplicated().any()
    assert all(h == {"Authorization": "apikey k"} for _, h in sess.calls) and all("apikey" not in pr for pr, _ in sess.calls)
    assert sess.calls[0][0]["symbol"] == "SPY"
    assert p.fetch_range("US500", date(2024, 6, 8), date(2024, 6, 8)).empty  # Saturday


def test_twelvedata_month_cache_and_rate_limit_retry():
    from quantlab.data.providers import TwelveDataProvider
    sess = _TDSession(page=5000, fail_first_with={"code": 429, "message": "credits used", "status": "error"})
    slept = []
    p = TwelveDataProvider("k", session=sess, sleep=slept.append)
    a = p.fetch_day("NAS100", date(2024, 6, 3))
    n = len(sess.calls)
    b = p.fetch_day("NAS100", date(2024, 6, 4))
    assert len(a) == len(b) == 390 and len(sess.calls) == n  # second day served from the month already fetched
    assert 61.0 in slept and p.stats.rate_limited == 1


def test_twelvedata_hard_error_not_retried():
    from quantlab.data.providers import ProviderError, TwelveDataProvider
    sess = _TDSession(page=10, fail_first_with={"code": 401, "message": "bad key", "status": "error"})
    with pytest.raises(ProviderError):
        TwelveDataProvider("k", session=sess, sleep=lambda s: None).fetch_range("US30", date(2024, 6, 3), date(2024, 6, 3))
    assert len(sess.calls) == 1


def test_rth_gaps_expected_and_freshness():
    from quantlab.data.validate import is_fresh
    days = pd.date_range("2024-06-03", "2024-06-07", freq="D", tz="UTC")
    idx = pd.DatetimeIndex([t for d in days for t in pd.date_range(d + pd.Timedelta("13h30min"), d + pd.Timedelta("19h59min"), freq="1min")], name="ts")
    df = pd.DataFrame({"open": 18000.0, "high": 18001.0, "low": 17999.0, "close": 18000.5, "volume": 10.0}, index=idx)
    _, q = validate_candles(df, "NAS100", now=pd.Timestamp("2024-06-10", tz="UTC"))
    assert q.missing_minutes_in_session == 0  # overnight gaps end at the 09:30 New York open
    open_ = pd.Timestamp("2024-06-04 15:00", tz="UTC")  # 11:00 New York
    assert not is_fresh(open_ - pd.Timedelta("2h"), open_, 30, rth_only=True)
    assert is_fresh(open_ - pd.Timedelta("10min"), open_, 30, rth_only=True)
    assert is_fresh(open_ - pd.Timedelta("20h"), pd.Timestamp("2024-06-04 03:00", tz="UTC"), 30, rth_only=True)  # closed


def test_twelvedata_fx_has_no_volume_and_is_24h():
    from quantlab.data.collect import provider_volume_type
    from quantlab.data.providers import TwelveDataProvider

    class FX:
        calls = []

        def get(self, url, params, timeout, headers):
            self.calls.append(params)
            idx = pd.date_range(pd.Timestamp(params["start_date"], tz="UTC"), pd.Timestamp(params["end_date"], tz="UTC")
                                - pd.Timedelta("1min"), freq="1min")
            return _Resp({"values": [{"datetime": t.strftime("%Y-%m-%d %H:%M:%S"), "open": "1.08", "high": "1.0802",
                                      "low": "1.0799", "close": "1.0801"} for t in idx]})
    sess = FX()
    p = TwelveDataProvider("k", session=sess, sleep=lambda s: None)
    df = p.fetch_range("EURUSD", date(2024, 6, 3), date(2024, 6, 3))
    assert len(df) == 1440 and (df["volume"] == 0).all() and df["close"].iloc[0] == 1.0801  # not scaled
    assert sess.calls[0]["symbol"] == "EUR/USD"
    assert p.hours_for("EURUSD") == "24h" and p.hours_for("NAS100") == "rth"
    assert provider_volume_type(p, "XAUUSD") == "unavailable" and provider_volume_type(p, "US30") == "actual"
    _, q = validate_candles(df, "EURUSD", now=pd.Timestamp("2024-06-10", tz="UTC"))
    assert q.rows_out == 1440 and q.out_of_sane_range == 0


def test_twelvedata_daily_credit_exhaustion_stops_without_retry():
    from quantlab.data.providers import RateLimited, TwelveDataProvider
    sess = _TDSession(page=10, fail_first_with={"code": 429, "status": "error",
                                                 "message": "You have run out of API credits for the day."})
    slept = []
    with pytest.raises(RateLimited):
        TwelveDataProvider("k", session=sess, sleep=slept.append).fetch_range("US30", date(2024, 6, 3), date(2024, 6, 3))
    assert len(sess.calls) == 1 and 61.0 not in slept
