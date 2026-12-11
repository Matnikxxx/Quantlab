"""Market-data providers (read-only).

DukascopyProvider
    Public Dukascopy datafeed (datafeed.dukascopy.com). Daily files of 1-minute
    BID/ASK candles: /datafeed/{CODE}/{YYYY}/{MM-1:02d}/{DD:02d}/{SIDE}_candles_min_1.bi5
    and hourly tick files .../{HH:02d}h_ticks.bi5 (LZMA, big-endian records).
    Volume is Dukascopy tick volume -> volume_type="tick".
    Dukascopy pads closed-market minutes with flat zero-volume candles; those are
    removed here and counted, never treated as real prices.
    The feed rate-limits (HTTP 429); we back off and report an outage rather than
    returning partial data as complete.

TwelveDataProvider
    Twelve Data REST API (api.twelvedata.com), free Basic plan: 1-minute bars for US ETFs during
    regular US hours only (09:30-16:00 New York), real exchange volume. The ETFs QQQ, DIA and SPY
    stand in for NAS100, US30 and US500; prices are multiplied by a fixed factor so they sit at
    index-like levels (instrument limits and point-based costs stay valid). Proxy data, not CFD quotes.

CsvProvider
    User-supplied exports (MT4/MT5/Dukascopy JForex/HistData style). Columns are
    auto-detected; timezone of the export must be declared.

Neither provider has any order/trading endpoint: market data only.
"""
from __future__ import annotations

import io
import lzma
import os
import struct
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import requests

from .. import instruments

COLUMNS = ["open", "high", "low", "close", "volume"]


class ProviderError(RuntimeError):
    pass


class RateLimited(ProviderError):
    pass


@dataclass
class FetchStats:
    requests: int = 0
    failures: int = 0
    rate_limited: int = 0
    empty_days: int = 0
    filler_removed: int = 0
    errors: list = field(default_factory=list)


def decode_candles(raw: bytes, day_start: datetime, divisor: float) -> pd.DataFrame:
    """Decode a Dukascopy *_candles_min_1.bi5 payload (24-byte records)."""
    if not raw:
        return pd.DataFrame(columns=COLUMNS, index=pd.DatetimeIndex([], tz="UTC", name="ts"))
    data = lzma.decompress(raw)
    if len(data) % 24:
        raise ProviderError("corrupt candle file: size not multiple of 24")
    rec = np.frombuffer(data, dtype=">i4,>i4,>i4,>i4,>i4,>f4")
    secs, o, c, lo, hi, v = (rec[f"f{i}"] for i in range(6))
    ts = pd.to_datetime(day_start.timestamp() + secs.astype("int64"), unit="s", utc=True)
    df = pd.DataFrame({"open": o / divisor, "high": hi / divisor, "low": lo / divisor,
                       "close": c / divisor, "volume": v.astype("float64")},
                      index=pd.DatetimeIndex(ts, name="ts"))
    return df


def decode_ticks(raw: bytes, hour_start: datetime, divisor: float) -> pd.DataFrame:
    """Decode a Dukascopy HHh_ticks.bi5 payload (20-byte records: ms, ask, bid, askvol, bidvol)."""
    if not raw:
        return pd.DataFrame(columns=["ask", "bid", "ask_vol", "bid_vol"])
    data = lzma.decompress(raw)
    rec = np.frombuffer(data, dtype=">i4,>i4,>i4,>f4,>f4")
    ts = pd.to_datetime(int(hour_start.timestamp() * 1000) + rec["f0"].astype("int64"), unit="ms", utc=True)
    return pd.DataFrame({"ask": rec["f1"] / divisor, "bid": rec["f2"] / divisor,
                         "ask_vol": rec["f3"], "bid_vol": rec["f4"]}, index=pd.DatetimeIndex(ts, name="ts"))


def ticks_to_minutes(ticks: pd.DataFrame) -> pd.DataFrame:
    """Aggregate BID ticks to 1-minute candles (volume = tick count)."""
    if ticks.empty:
        return pd.DataFrame(columns=COLUMNS)
    g = ticks["bid"].resample("1min", label="left", closed="left")
    df = pd.DataFrame({"open": g.first(), "high": g.max(), "low": g.min(), "close": g.last(),
                       "volume": g.count().astype("float64")})
    return df.dropna(subset=["open"])


def strip_filler(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Remove Dukascopy closed-market padding: flat candle with zero volume."""
    flat = (df["open"] == df["high"]) & (df["high"] == df["low"]) & (df["low"] == df["close"]) & (df["volume"] <= 0)
    return df[~flat], int(flat.sum())


class DukascopyProvider:
    name = "dukascopy"
    volume_type = "tick"
    price_side = "bid"
    BASE = "https://datafeed.dukascopy.com/datafeed"

    def __init__(self, session: requests.Session | None = None, min_interval: float = 0.35,
                 max_retries: int = 4, timeout: float = 30.0, sleep=time.sleep):
        self.http = session or requests.Session()
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.timeout = timeout
        self.sleep = sleep
        self._last = 0.0
        self.stats = FetchStats()

    def _get(self, url: str) -> bytes:
        for attempt in range(self.max_retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                self.sleep(wait)
            self._last = time.monotonic()
            self.stats.requests += 1
            try:
                r = self.http.get(url, timeout=self.timeout)
            except requests.RequestException as ex:
                self.stats.failures += 1
                err = ex
            else:
                if r.status_code == 200:
                    return r.content
                if r.status_code == 404:
                    return b""
                if r.status_code == 429:
                    self.stats.rate_limited += 1
                    err = RateLimited(f"HTTP 429 from provider for {url}")
                else:
                    self.stats.failures += 1
                    err = ProviderError(f"HTTP {r.status_code} for {url}")
            if attempt < self.max_retries:
                self.sleep(min(60.0, 2.0 * 2 ** attempt))
        self.stats.errors.append(str(err))
        raise err

    def url_day(self, symbol: str, d: date, side: str = "BID") -> str:
        code = instruments.get(symbol).dukascopy_code
        return f"{self.BASE}/{code}/{d.year}/{d.month - 1:02d}/{d.day:02d}/{side}_candles_min_1.bi5"

    def url_hour(self, symbol: str, d: date, hour: int) -> str:
        code = instruments.get(symbol).dukascopy_code
        return f"{self.BASE}/{code}/{d.year}/{d.month - 1:02d}/{d.day:02d}/{hour:02d}h_ticks.bi5"

    def fetch_day(self, symbol: str, d: date) -> pd.DataFrame:
        inst = instruments.get(symbol)
        start = datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
        df = decode_candles(self._get(self.url_day(symbol, d)), start, inst.price_divisor)
        df, n = strip_filler(df)
        self.stats.filler_removed += n
        if df.empty:
            self.stats.empty_days += 1
        return df

    def fetch_recent(self, symbol: str, now: datetime, hours: int = 6) -> pd.DataFrame:
        """Today's data is not yet in the daily candle file; build it from hourly ticks."""
        inst = instruments.get(symbol)
        frames = []
        for h in range(hours, 0, -1):
            hs = (now - timedelta(hours=h)).replace(minute=0, second=0, microsecond=0)
            raw = self._get(self.url_hour(symbol, hs.date(), hs.hour))
            frames.append(ticks_to_minutes(decode_ticks(raw, hs, inst.price_divisor)))
        frames = [f for f in frames if not f.empty]
        if not frames:
            return pd.DataFrame(columns=COLUMNS)
        df = pd.concat(frames)
        # Incomplete candle handling: drop the minute that has not closed yet.
        return df[df.index + pd.Timedelta(minutes=1) <= pd.Timestamp(now)]

    def fetch_range(self, symbol: str, start: date, end: date, skip=frozenset(), progress=None) -> pd.DataFrame:
        frames, d = [], start
        while d <= end:
            if d.weekday() != 5 and d not in skip:  # Saturday has no index CFD trading
                frames.append(self.fetch_day(symbol, d))
                if progress:
                    progress(d)
            d += timedelta(days=1)
        frames = [f for f in frames if not f.empty]
        return pd.concat(frames).sort_index() if frames else pd.DataFrame(columns=COLUMNS)


class TwelveDataProvider:
    name = "twelvedata"
    volume_type = "actual"
    price_side = "last"
    session_hours = "rth"  # index ETF proxies: regular US hours only on the free plan
    BASE = "https://api.twelvedata.com"
    # (Twelve Data symbol, price scale). Index CFDs use ETF proxies; FX and gold are the spot pairs (24h/5d).
    PROXY = {"NAS100": ("QQQ", 41.0), "US30": ("DIA", 100.0), "US500": ("SPY", 10.0),
             "EURUSD": ("EUR/USD", 1.0), "GBPUSD": ("GBP/USD", 1.0), "XAUUSD": ("XAU/USD", 1.0)}

    def hours_for(self, symbol: str) -> str:
        return "rth" if self.PROXY[symbol][1] != 1.0 else "24h"
    PAGE = 5000  # max bars per request

    def __init__(self, api_key: str | None = None, session: requests.Session | None = None, min_interval: float = 7.6,
                 max_retries: int = 4, timeout: float = 30.0, sleep=time.sleep):
        self.key = api_key or os.environ.get("TWELVEDATA_API_KEY")
        if not self.key:
            raise ProviderError("TWELVEDATA_API_KEY is not set")
        self.http = session or requests.Session()
        self.min_interval, self.max_retries, self.timeout, self.sleep = min_interval, max_retries, timeout, sleep
        self._last = 0.0
        self._months = {}
        self.stats = FetchStats()

    def _get(self, params: dict) -> list:
        for attempt in range(self.max_retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                self.sleep(wait)
            self._last = time.monotonic()
            self.stats.requests += 1
            try:
                r = self.http.get(f"{self.BASE}/time_series", params=params, timeout=self.timeout,
                                  headers={"Authorization": f"apikey {self.key}"})
                d = r.json()
            except (requests.RequestException, ValueError) as ex:
                self.stats.failures += 1
                err = ProviderError(f"Twelve Data request failed: {ex}")
            else:
                if d.get("status") != "error":
                    return d.get("values") or []
                code, msg = d.get("code"), str(d.get("message", ""))[:200]
                if code == 400 and "No data is available" in msg:
                    return []
                if code == 429 and "for the day" in msg:
                    self.stats.rate_limited += 1
                    err = RateLimited(f"Twelve Data daily credits exhausted: {msg}")
                    break  # resets at 00:00 UTC; the next collection run resumes
                if code == 429:
                    self.stats.rate_limited += 1
                    err = RateLimited(f"Twelve Data rate limit: {msg}")
                    if attempt < self.max_retries:
                        self.sleep(61.0)  # credits reset each minute
                        continue
                else:
                    self.stats.failures += 1
                    err = ProviderError(f"Twelve Data error {code}: {msg}")
                    if code in (400, 401, 403, 404):
                        break  # not transient
            if attempt < self.max_retries:
                self.sleep(min(60.0, 2.0 * 2 ** attempt))
        self.stats.errors.append(str(err))
        raise err

    def _series(self, symbol: str, start: datetime, end: datetime) -> pd.DataFrame:
        """1-minute bars with start <= ts < end (UTC), paginated, scaled to the index-like level."""
        etf, k = self.PROXY[instruments.get(symbol).symbol]
        # a capped response holds the NEWEST bars of the range, so page backwards from `end`
        rows, cur = [], end
        while cur > start:
            vals = self._get({"symbol": etf, "interval": "1min", "timezone": "UTC", "order": "asc", "outputsize": self.PAGE,
                              "start_date": start.strftime("%Y-%m-%d %H:%M:%S"), "end_date": cur.strftime("%Y-%m-%d %H:%M:%S")})
            rows = vals + rows
            if len(vals) < self.PAGE:
                break
            cur = datetime.fromisoformat(vals[0]["datetime"]).replace(tzinfo=timezone.utc)
        if not rows:
            return pd.DataFrame(columns=COLUMNS, index=pd.DatetimeIndex([], tz="UTC", name="ts"))
        df = pd.DataFrame(rows)
        df.index = pd.DatetimeIndex(pd.to_datetime(df.pop("datetime")).dt.tz_localize("UTC"), name="ts")
        if "volume" not in df:
            df["volume"] = 0.0  # FX/metals: Twelve Data returns no volume
        df = df[COLUMNS].astype(float)
        df[["open", "high", "low", "close"]] *= k
        df = df[~df.index.duplicated(keep="last")].sort_index()
        return df[(df.index >= pd.Timestamp(start)) & (df.index < pd.Timestamp(end))]

    def fetch_day(self, symbol: str, d: date) -> pd.DataFrame:
        # one series per month (~8,200 bars / 2 pages for ETFs, ~31,000 / 7 pages for 24h FX) instead of one per day:
        # the free plan allows 800 requests/day
        key = (symbol, d.year, d.month)
        if key not in self._months:
            ms = datetime(d.year, d.month, 1, tzinfo=timezone.utc)
            me = datetime(d.year + (d.month == 12), d.month % 12 + 1, 1, tzinfo=timezone.utc)
            self._months[key] = self._series(symbol, ms, min(me, datetime.now(timezone.utc)))
        m = self._months[key]
        df = m[m.index.date == d]
        if df.empty:
            self.stats.empty_days += 1
        return df

    def fetch_recent(self, symbol: str, now: datetime, hours: int = 6) -> pd.DataFrame:
        df = self._series(symbol, now - timedelta(hours=hours), now)
        return df[df.index + pd.Timedelta(minutes=1) <= pd.Timestamp(now)]  # drop the minute still forming

    def fetch_range(self, symbol: str, start: date, end: date, skip=frozenset(), progress=None) -> pd.DataFrame:
        df = self._series(symbol, datetime(start.year, start.month, start.day, tzinfo=timezone.utc),
                          datetime(end.year, end.month, end.day, tzinfo=timezone.utc) + timedelta(days=1))
        return df[~pd.Index(df.index.date).isin(skip)] if skip else df


def get_provider(name: str):
    """Provider used for automatic collection and paper passes (csv_import has no live source)."""
    if name == "twelvedata":
        return TwelveDataProvider()
    if name == "dukascopy":
        return DukascopyProvider()
    raise ProviderError(f"provider {name!r} cannot download data; use import-csv")


class CsvProvider:
    """Load a user-provided OHLC(V) export."""
    name = "csv_import"

    def __init__(self, tz: str = "UTC", volume_type: str = "tick", price_side: str = "bid"):
        if volume_type not in ("actual", "tick", "unavailable"):
            raise ValueError("volume_type must be actual|tick|unavailable")
        self.tz, self.volume_type, self.price_side = tz, volume_type, price_side

    def load(self, src) -> pd.DataFrame:
        text = src.read() if hasattr(src, "read") else open(src, encoding="utf-8").read()
        sample = text.splitlines()[0] if text else ""
        sep = "\t" if "\t" in sample else (";" if sample.count(";") > sample.count(",") else ",")
        has_header = any(ch.isalpha() for ch in sample.replace("T", "").replace("Z", ""))
        df = pd.read_csv(io.StringIO(text), sep=sep, header=0 if has_header else None)
        df.columns = [str(c).strip("<> ").lower() for c in df.columns]
        if not has_header:  # MT4 style: date,time,o,h,l,c,v
            names = ["date", "time", "open", "high", "low", "close", "volume"][: len(df.columns)]
            df.columns = names
        alias = {"o": "open", "h": "high", "l": "low", "c": "close", "v": "volume", "tickvol": "volume",
                 "tick_volume": "volume", "vol": "volume", "gmt time": "datetime", "local time": "datetime",
                 "timestamp": "datetime", "time (utc)": "datetime"}
        df = df.rename(columns={k: v for k, v in alias.items() if k in df.columns})
        if "datetime" not in df.columns:
            if "date" in df.columns and "time" in df.columns:
                df["datetime"] = df["date"].astype(str) + " " + df["time"].astype(str)
            elif "date" in df.columns:
                df["datetime"] = df["date"]
            elif "time" in df.columns:
                df["datetime"] = df["time"]
            else:
                raise ProviderError("CSV has no recognisable timestamp column")
        missing = [c for c in ("open", "high", "low", "close") if c not in df.columns]
        if missing:
            raise ProviderError(f"CSV missing columns {missing}")
        ts = pd.to_datetime(df["datetime"].astype(str).str.replace(r"\s+GMT[+-]\d{4}$", "", regex=True),
                            dayfirst=False, format="mixed")
        ts = ts.dt.tz_localize(self.tz) if ts.dt.tz is None else ts
        out = pd.DataFrame({c: pd.to_numeric(df[c], errors="coerce") for c in ("open", "high", "low", "close")})
        out["volume"] = pd.to_numeric(df["volume"], errors="coerce") if "volume" in df.columns and self.volume_type != "unavailable" else np.nan
        out.index = pd.DatetimeIndex(ts.dt.tz_convert("UTC"), name="ts")
        return out.sort_index()
