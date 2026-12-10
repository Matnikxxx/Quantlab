"""Persistent candle storage: monthly Parquet partitions in object storage (D1, via backend) + local cache.

Layout:  candles/{provider}/{symbol}/1m/{YYYY}-{MM}.parquet
         candles/{provider}/{symbol}/manifest.json
Each month file is the deduplicated, validated 1m series. A month is marked
`complete` only once it has ended and been fully fetched, so it is never
downloaded again; the current month is updated incrementally by day.
"""
from __future__ import annotations

import io
import json
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd


class CandleStore:
    def __init__(self, backend, cache_dir: str | Path = ".cache", provider: str = "twelvedata"):
        self.backend = backend
        self.cache = Path(cache_dir)
        self.provider = provider

    def _key(self, symbol, y, m):
        return f"candles/{self.provider}/{symbol}/1m/{y:04d}-{m:02d}.parquet"

    def _mkey(self, symbol):
        return f"candles/{self.provider}/{symbol}/manifest.json"

    def manifest(self, symbol) -> dict:
        raw = self.backend.get_object(self._mkey(symbol))
        return json.loads(raw) if raw else {"symbol": symbol, "provider": self.provider, "months": {}}

    def save_manifest(self, symbol, man):
        self.backend.put_object(self._mkey(symbol), json.dumps(man, indent=1).encode(), "application/json")

    def load_month(self, symbol, y, m) -> pd.DataFrame:
        key = self._key(symbol, y, m)
        local = self.cache / key
        if local.exists():
            return pd.read_parquet(local)
        raw = self.backend.get_object(key)
        if not raw:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume", "outlier"])
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(raw)
        return pd.read_parquet(io.BytesIO(raw))

    def save_month(self, symbol, y, m, df: pd.DataFrame, complete: bool, quality: dict | None = None,
                   volume_type: str = "tick", fetched_days: list | None = None):
        df = df[~df.index.duplicated(keep="last")].sort_index()
        buf = io.BytesIO()
        df.to_parquet(buf, compression="zstd")
        key = self._key(symbol, y, m)
        self.backend.put_object(key, buf.getvalue(), "application/vnd.apache.parquet")
        local = self.cache / key
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(buf.getvalue())
        man = self.manifest(symbol)
        man["volume_type"] = volume_type
        man["months"][f"{y:04d}-{m:02d}"] = {
            "rows": int(len(df)), "complete": bool(complete),
            "first": df.index[0].isoformat() if len(df) else None,
            "last": df.index[-1].isoformat() if len(df) else None,
            "fetched_days": sorted(set(fetched_days or [])),
            "quality": quality or {}, "updated": datetime.now(timezone.utc).isoformat(),
        }
        self.save_manifest(symbol, man)
        return man

    def load(self, symbol, start: date, end: date) -> pd.DataFrame:
        frames = []
        y, m = start.year, start.month
        while (y, m) <= (end.year, end.month):
            f = self.load_month(symbol, y, m)
            if len(f):
                frames.append(f)
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        if not frames:
            return pd.DataFrame(columns=["open", "high", "low", "close", "volume", "outlier"])
        df = pd.concat(frames).sort_index()
        df = df[~df.index.duplicated(keep="last")]
        lo = pd.Timestamp(start, tz="UTC")
        hi = pd.Timestamp(end, tz="UTC") + pd.Timedelta(days=1)
        return df[(df.index >= lo) & (df.index < hi)]

    def coverage(self, symbol) -> dict:
        man = self.manifest(symbol)
        months = man.get("months", {})
        rows = sum(v["rows"] for v in months.values())
        firsts = [v["first"] for v in months.values() if v.get("first")]
        lasts = [v["last"] for v in months.values() if v.get("last")]
        return {"symbol": symbol, "provider": self.provider, "volume_type": man.get("volume_type"),
                "rows_1m": rows, "first": min(firsts) if firsts else None, "last": max(lasts) if lasts else None,
                "months": len(months), "complete_months": sum(1 for v in months.values() if v["complete"]),
                "missing_minutes_in_session": sum(v.get("quality", {}).get("missing_minutes_in_session", 0) for v in months.values())}
