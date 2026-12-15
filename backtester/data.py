"""Free 4h candles for USDT perpetuals from OKX's public API (no key), cached as CSV."""
import csv
import json
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

CACHE = Path(__file__).parent / "data"
URL = "https://www.okx.com/api/v5/market/history-candles?instId={inst}&bar=4H&limit=100&after={after}"
STEP = 4 * 3600 * 1000


def ms(day):
    return int(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)


def _get(url):
    for attempt in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "backtester"}), timeout=30) as r:
                d = json.loads(r.read())
            if d.get("code") == "0":
                return d["data"]
            raise RuntimeError(d.get("msg"))
        except Exception:
            if attempt == 4:
                raise
            time.sleep(2 * (attempt + 1))


def candles(coin, start="2020-06-01"):
    """Completed 4h candles of COIN-USDT-SWAP from `start` to now: dict of lists t (open time, ms), o, h, l, c, v."""
    inst = f"{coin}-USDT-SWAP"
    CACHE.mkdir(exist_ok=True)
    path = CACHE / f"{inst}_4H.csv"
    rows = {}
    if path.exists():
        with path.open() as f:
            rows = {int(r[0]): r for r in csv.reader(f)}
    a = ms(start)
    have_old = rows and min(rows) <= a
    newest = max(rows) if rows else None
    after = int(time.time() * 1000)
    while True:                      # page backwards: newest first, until we reach `start` or cached data
        page = _get(URL.format(inst=inst, after=after))
        if not page:
            break
        for r in page:
            if r[8] == "1":          # confirmed (completed) candles only
                rows[int(r[0])] = [r[0], r[1], r[2], r[3], r[4], r[6]]
        after = int(page[-1][0])
        if after <= a or (have_old and newest and after <= newest):
            break
        time.sleep(0.12)             # OKX allows 20 requests / 2 s on this endpoint
    with path.open("w", newline="") as f:
        csv.writer(f).writerows(rows[k] for k in sorted(rows))
    keys = [k for k in sorted(rows) if k >= a]
    gaps = sum(1 for x, y in zip(keys, keys[1:]) if y - x != STEP)
    if gaps:
        print(f"warning: {inst} has {gaps} gaps in 4h candles")
    col = lambda j: [float(rows[k][j]) for k in keys]
    return {"t": keys, "o": col(1), "h": col(2), "l": col(3), "c": col(4), "v": col(5)}
