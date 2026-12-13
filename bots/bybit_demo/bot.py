"""Bybit DEMO bot for strategy #1 (Bollinger breakout long + RSI(2) rally-fade short, 4h).

Paper only: talks to Bybit's demo host and nothing else. Standard library only (Python 3.9+).
Run it every hour; it acts once per completed 4h candle and skips candles it has already handled.

    python bot.py            # trade on the demo account
    python bot.py --dry-run  # print what it would do, place nothing
"""
import argparse
import hashlib
import hmac
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DEMO_HOST = "https://api-demo.bybit.com"  # the only host this bot will ever call
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"]
SLICE = 1.0 / len(SYMBOLS)  # each coin trades its own 25% slice of the account
HERE = Path(__file__).resolve().parent
STATE_FILE = HERE / "state.json"
TRADES_FILE = HERE / "trades.jsonl"
LOG_FILE = HERE / "bot.log"


# ---------- strategy (pure functions, tested in test_bot.py) ----------

def sma(xs, n):
    return sum(xs[-n:]) / n


def stdev(xs, n):
    w = xs[-n:]
    m = sum(w) / n
    return math.sqrt(sum((x - m) ** 2 for x in w) / n)  # population, as Pine ta.stdev


def ema(xs, n):
    a, e = 2 / (n + 1), xs[0]
    for x in xs[1:]:
        e = a * x + (1 - a) * e
    return e


def rsi(xs, n):
    """Wilder RSI, as Pine ta.rsi (RMA seeded with the first change)."""
    a = 1 / n
    up = dn = None
    for prev, cur in zip(xs, xs[1:]):
        g, l = max(cur - prev, 0.0), max(prev - cur, 0.0)
        up = g if up is None else a * g + (1 - a) * up
        dn = l if dn is None else a * l + (1 - a) * dn
    if dn == 0:
        return 100.0
    return 100 - 100 / (1 + up / dn)


def indicators(closes):
    """closes: completed 4h closes, oldest first, at least 301 of them."""
    basis = sma(closes, 20)
    return {
        "close": closes[-1],
        "basis": basis,
        "upper": basis + 2.0 * stdev(closes, 20),
        "ema100": ema(closes, 100),
        "sma300": sma(closes, 300),
        "sma200": sma(closes, 200),
        "sma10": sma(closes, 10),
        "rsi2": rsi(closes, 2),
    }


def decide(ind, pos, stop):
    """pos: 'long', 'short' or None (held before this candle). Mirrors the Pine script exactly.
    Returns (actions, new_stop); actions in order from: close_long, close_short, open_long, open_short."""
    c = ind["close"]
    long_sig = c > ind["upper"] and c > ind["ema100"] and c > ind["sma300"]
    short_sig = c < ind["sma200"] and ind["rsi2"] > 90
    acts = []
    long_exit_now = pos == "long" and c < ind["basis"]
    if long_exit_now and not short_sig:
        acts.append("close_long")
        stop = None
    elif pos == "long" and not long_exit_now and c > ind["upper"]:
        stop = max(stop or 0.0, c * 0.97)
    if pos == "short" and c < ind["sma10"] and not long_sig:
        acts.append("close_short")
    if long_sig and pos != "long":
        if pos == "short" and "close_short" not in acts:
            acts.append("close_short")
        acts.append("open_long")
        stop = c * 0.97
    elif short_sig and not long_sig and (pos is None or long_exit_now):
        if long_exit_now:
            acts.append("close_long")
            stop = None
        acts.append("open_short")
    return acts, stop


# ---------- Bybit demo API ----------

class Bybit:
    def __init__(self, key, secret):
        self.key, self.secret = key, secret

    def _call(self, method, path, params=None, signed=False):
        params = params or {}
        if method == "GET":
            payload = urllib.parse.urlencode(params)
            url, data = f"{DEMO_HOST}{path}" + (f"?{payload}" if payload else ""), None
        else:
            payload = json.dumps(params, separators=(",", ":"))
            url, data = f"{DEMO_HOST}{path}", payload.encode()
        if not url.startswith(DEMO_HOST + "/"):
            raise SystemExit("refusing to call a non-demo host")
        headers = {"Content-Type": "application/json", "User-Agent": "quantlab-demo-bot/1.0"}
        if signed:
            ts, rw = str(int(time.time() * 1000)), "10000"
            sig = hmac.new(self.secret.encode(), (ts + self.key + rw + payload).encode(), hashlib.sha256).hexdigest()
            headers.update({"X-BAPI-API-KEY": self.key, "X-BAPI-TIMESTAMP": ts,
                            "X-BAPI-RECV-WINDOW": rw, "X-BAPI-SIGN": sig})
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        with urllib.request.urlopen(req, timeout=20) as r:
            out = json.loads(r.read())
        if out.get("retCode") != 0:
            raise RuntimeError(f"{path}: {out.get('retCode')} {out.get('retMsg')}")
        return out["result"]

    def closes_4h(self, symbol):
        """Completed 4h closes, oldest first (the still-open candle is dropped)."""
        res = self._call("GET", "/v5/market/kline",
                         {"category": "linear", "symbol": symbol, "interval": "240", "limit": 1000})
        rows = sorted(res["list"], key=lambda r: int(r[0]))
        now_ms = time.time() * 1000
        rows = [r for r in rows if int(r[0]) + 4 * 3600 * 1000 <= now_ms]
        return [float(r[4]) for r in rows], int(rows[-1][0])

    def instrument(self, symbol):
        i = self._call("GET", "/v5/market/instruments-info", {"category": "linear", "symbol": symbol})["list"][0]
        return float(i["lotSizeFilter"]["qtyStep"]), float(i["lotSizeFilter"]["minOrderQty"]), float(i["priceFilter"]["tickSize"])

    def equity(self):
        acc = self._call("GET", "/v5/account/wallet-balance", {"accountType": "UNIFIED"}, signed=True)["list"][0]
        return float(acc["totalEquity"])

    def position(self, symbol):
        p = self._call("GET", "/v5/position/list", {"category": "linear", "symbol": symbol}, signed=True)["list"]
        p = [x for x in p if float(x.get("size") or 0) > 0]
        if not p:
            return None, 0.0
        return ("long" if p[0]["side"] == "Buy" else "short"), float(p[0]["size"])

    def set_leverage_1(self, symbol):
        try:
            self._call("POST", "/v5/position/set-leverage", {"category": "linear", "symbol": symbol,
                                                              "buyLeverage": "1", "sellLeverage": "1"}, signed=True)
        except RuntimeError as e:
            if "110043" not in str(e):  # 110043 = leverage not modified (already 1x)
                raise

    def market(self, symbol, side, qty, reduce_only):
        return self._call("POST", "/v5/order/create", {"category": "linear", "symbol": symbol, "side": side,
                                                       "orderType": "Market", "qty": qty,
                                                       "reduceOnly": reduce_only, "positionIdx": 0}, signed=True)

    def set_stop(self, symbol, price):
        try:
            return self._call("POST", "/v5/position/trading-stop", {"category": "linear", "symbol": symbol,
                                                                "tpslMode": "Full", "stopLoss": price,
                                                                "slTriggerBy": "LastPrice", "positionIdx": 0}, signed=True)
        except RuntimeError as e:
            if "34040" not in str(e):  # 34040 = not modified (same stop already set)
                raise


# ---------- run ----------

def fmt(x, step):
    """Round down to the exchange step and format without float noise."""
    d = max(0, -int(math.floor(math.log10(step)))) if step < 1 else 0
    return f"{math.floor(x / step + 1e-9) * step:.{d}f}"


def log(msg):
    line = f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}Z {msg}"
    print(line)
    with open(LOG_FILE, "a") as f:
        f.write(line + "\n")


def load_keys():
    env = HERE / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())
    key, secret = os.environ.get("BYBIT_DEMO_API_KEY"), os.environ.get("BYBIT_DEMO_API_SECRET")
    if not key or not secret:
        raise SystemExit("Missing BYBIT_DEMO_API_KEY / BYBIT_DEMO_API_SECRET (put them in .env next to bot.py)")
    return key, secret


def run(dry_run):
    api = Bybit(*load_keys())
    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    equity = api.equity()
    for sym in SYMBOLS:
        s = state.setdefault(sym, {"last_candle": 0, "stop": None})
        closes, candle_ms = api.closes_4h(sym)
        if candle_ms <= s["last_candle"]:
            continue  # this candle was already handled
        if len(closes) < 301:
            log(f"{sym}: only {len(closes)} candles, need 301; skipping")
            continue
        pos, size = api.position(sym)
        if pos is None:
            s["stop"] = None  # flat (stop may have been hit between runs)
        ind = indicators(closes)
        acts, new_stop = decide(ind, pos, s["stop"])
        step, min_qty, tick = api.instrument(sym)
        c = ind["close"]
        info = {k: round(v, 6) for k, v in ind.items()}
        log(f"{sym} candle {datetime.fromtimestamp(candle_ms / 1000, timezone.utc):%Y-%m-%d %H:%M} pos={pos} actions={acts} stop={new_stop} {info}")
        if not dry_run:
            api.set_leverage_1(sym)
            for a in acts:
                if a in ("close_long", "close_short") and size > 0:
                    api.market(sym, "Sell" if a == "close_long" else "Buy", fmt(size, step), True)
                    size = 0.0
                elif a in ("open_long", "open_short"):
                    frac = 1.0 if a == "open_long" else 0.5
                    qty = equity * SLICE * frac / c
                    if qty < min_qty:
                        log(f"{sym}: qty {qty} below minimum {min_qty}; not opening")
                        continue
                    api.market(sym, "Buy" if a == "open_long" else "Sell", fmt(qty, step), False)
                with open(TRADES_FILE, "a") as f:
                    f.write(json.dumps({"time": datetime.now(timezone.utc).isoformat(), "symbol": sym, "action": a,
                                        "price_ref": c, "stop": new_stop, "indicators": info}) + "\n")
            ends_long = "open_long" in acts or (pos == "long" and "close_long" not in acts)
            if ends_long and new_stop:
                api.set_stop(sym, fmt(new_stop, tick))
            s["stop"], s["last_candle"] = new_stop, candle_ms
    if not dry_run:
        STATE_FILE.write_text(json.dumps(state, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    try:
        run(ap.parse_args().dry_run)
    except Exception as e:  # log and exit non-zero so the scheduler shows a failure
        log(f"ERROR {type(e).__name__}: {e}")
        sys.exit(1)
