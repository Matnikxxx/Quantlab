"""Incremental historical collection: provider -> validation -> monthly Parquet in object storage (D1).

Months already marked complete are never downloaded again.  The current month only fetches
days not yet fetched (plus the most recent day, which may have been partial).  A provider failure
on any day stops that month WITHOUT marking it complete, and is reported as an outage.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pandas as pd

from .providers import DukascopyProvider, ProviderError
from .store import CandleStore
from .validate import validate_candles


def month_days(y, m):
    d = date(y, m, 1)
    while d.month == m:
        yield d
        d += timedelta(days=1)


def collect(backend, symbols, start: date, end: date | None = None, provider=None, cache_dir=".cache",
            progress=None, max_days: int | None = None) -> dict:
    provider = provider or DukascopyProvider()
    store = CandleStore(backend, cache_dir, provider.name)
    today = datetime.now(timezone.utc).date()
    end = min(end or today, today)
    report = {"provider": provider.name, "symbols": {}, "outage": False, "days_fetched": 0}
    budget = max_days
    for sym in symbols:
        man = store.manifest(sym)
        srep = {"months_updated": [], "errors": []}
        y, m = start.year, start.month
        while (y, m) <= (end.year, end.month):
            key = f"{y:04d}-{m:02d}"
            info = man["months"].get(key, {})
            if info.get("complete"):
                y, m = (y + 1, 1) if m == 12 else (y, m + 1)
                continue
            done = set(info.get("fetched_days", []))
            days = [d for d in month_days(y, m) if start <= d <= end and d.weekday() != 5]
            # refetch the last fetched day (could have been partial) and today's date is never final
            todo = [d for d in days if d.isoformat() not in done or d >= today - timedelta(days=1)]
            if budget is not None:
                todo = todo[:max(0, budget)]
            frames, fetched, failed = [], [], False
            for d in todo:
                try:
                    df = provider.fetch_day(sym, d)
                except ProviderError as ex:
                    srep["errors"].append(f"{d}: {ex}")
                    report["outage"] = True
                    failed = True
                    break
                frames.append(df)
                fetched.append(d.isoformat())
                report["days_fetched"] += 1
                if progress:
                    progress(sym, d)
            if budget is not None:
                budget -= len(fetched)
            if fetched:
                old = store.load_month(sym, y, m)
                new = pd.concat([f for f in [old.drop(columns=["outlier"], errors="ignore")] + frames if len(f)])
                clean, q = validate_candles(new, sym, now=pd.Timestamp.now(tz="UTC"))
                month_over = (y, m) < (today.year, today.month)
                all_days = sorted(done | set(fetched))
                complete = (not failed) and month_over and all(d.isoformat() in all_days for d in days)
                store.save_month(sym, y, m, clean, complete, q.to_dict(), provider_volume_type(provider, sym), all_days)
                srep["months_updated"].append({"month": key, "rows": len(clean), "complete": complete,
                                               "quality": {k: v for k, v in q.to_dict().items() if k != "gaps"}})
            if failed or (budget is not None and budget <= 0):
                break
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        srep["coverage"] = store.coverage(sym)
        report["symbols"][sym] = srep
    report["provider_stats"] = getattr(provider, "stats", None).__dict__ if hasattr(provider, "stats") else {}
    return report


def provider_volume_type(p, symbol=None):
    if symbol and getattr(p, "hours_for", None) and p.hours_for(symbol) == "24h":
        return "unavailable"  # Twelve Data FX/metals carry no volume
    return getattr(p, "volume_type", "tick")


def import_csv(backend, symbol, path, tz="UTC", volume_type="tick", cache_dir=".cache") -> dict:
    """Import a user-supplied export into the same monthly store (provider name 'csv_import')."""
    from .providers import CsvProvider
    prov = CsvProvider(tz=tz, volume_type=volume_type)
    df = prov.load(path)
    clean, q = validate_candles(df, symbol, now=pd.Timestamp.now(tz="UTC"))
    store = CandleStore(backend, cache_dir, "csv_import")
    months = []
    for (y, m), g in clean.groupby([clean.index.year, clean.index.month]):
        old = store.load_month(symbol, y, m)
        merged = pd.concat([x for x in (old, g) if len(x)])
        merged = merged[~merged.index.duplicated(keep="last")].sort_index()
        store.save_month(symbol, y, m, merged, complete=False, quality=q.to_dict(), volume_type=volume_type)
        months.append(f"{y}-{m:02d}")
    return {"symbol": symbol, "rows": len(clean), "months": months, "quality": q.to_dict()}
