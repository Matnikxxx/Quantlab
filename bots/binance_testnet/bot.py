"""Binance Futures TESTNET bot for strategy #1 (Bollinger breakout long + RSI(2) rally-fade short, 4h).

Paper only: talks to testnet.binancefuture.com and nothing else. Standard library only (Python 3.9+).
Built to run on GitHub Actions a few times per 4h candle; it acts once per completed candle.

    python bot.py            # trade on the testnet account
    python bot.py --dry-run  # print decisions, place nothing (works without keys: assumes flat, 10,000 USDT)
"""
import argparse
import hashlib
import hmac
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from strategy1 import decide, indicators  # noqa: E402

TESTNET_HOST = "https://testnet.binancefuture.com"  # the only host this bot will ever call
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"]
SLICE = 1.0 / len(SYMBOLS)  # each coin trades its own 25% slice of the account
HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("BOT_DATA_DIR", HERE / "data"))
STATE_FILE = DATA / "state.json"
TRADES_FILE = DATA / "trades.jsonl"
LOG_FILE = DATA / "bot.log"


class Binance:
    def __init__(self, key=None, secret=None):
        self.key, self.secret = key, secret

    def _call(self, method, path, params=None, signed=False):
        params = dict(params or {})
        if signed:
            params.update(timestamp=int(time.time() * 1000), recvWindow=10000)
        qs = urllib.parse.urlencode(params)
        if signed:
            qs += "&signature=" + hmac.new(self.secret.encode(), qs.encode(), hashlib.sha256).hexdigest()
        url = f"{TESTNET_HOST}{path}" + (f"?{qs}" if qs else "")
        if not url.startswith(TESTNET_HOST + "/"):
            raise SystemExit("refusing to call a non-testnet host")
        headers = {"User-Agent": "quantlab-testnet-bot/1.0"}
        if signed:
            headers["X-MBX-APIKEY"] = self.key
        req = urllib.request.Request(url, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"{method} {path}: HTTP {e.code} {e.read()[:300].decode(errors='replace')}") from None

    def closes_4h(self, symbol):
        """Completed 4h closes, oldest first (the still-open candle is dropped)."""
        rows = self._call("GET", "/fapi/v1/klines", {"symbol": symbol, "interval": "4h", "limit": 1000})
        now_ms = time.time() * 1000
        rows = [r for r in rows if int(r[6]) < now_ms]
        return [float(r[4]) for r in rows], int(rows[-1][0])

    def filters(self, symbol):
        info = self._call("GET", "/fapi/v1/exchangeInfo")
        f = {x["filterType"]: x for x in next(s for s in info["symbols"] if s["symbol"] == symbol)["filters"]}
        return (float(f["MARKET_LOT_SIZE"]["stepSize"]), float(f["MARKET_LOT_SIZE"]["minQty"]),
                float(f["PRICE_FILTER"]["tickSize"]), float(f.get("MIN_NOTIONAL", {}).get("notional", 0)))

    def check_one_way_mode(self):
        if self._call("GET", "/fapi/v1/positionSide/dual", signed=True).get("dualSidePosition"):
            raise SystemExit("Account is in hedge mode; switch the testnet account to one-way mode first")

    def equity(self):
        return float(self._call("GET", "/fapi/v2/account", signed=True)["totalMarginBalance"])

    def position(self, symbol):
        amt = sum(float(p["positionAmt"]) for p in self._call("GET", "/fapi/v2/positionRisk", {"symbol": symbol}, signed=True))
        return ("long" if amt > 0 else "short" if amt < 0 else None), abs(amt)

    def set_leverage_1(self, symbol):
        self._call("POST", "/fapi/v1/leverage", {"symbol": symbol, "leverage": 1}, signed=True)

    def market(self, symbol, side, qty, reduce_only):
        p = {"symbol": symbol, "side": side, "type": "MARKET", "quantity": qty}
        if reduce_only:
            p["reduceOnly"] = "true"
        return self._call("POST", "/fapi/v1/order", p, signed=True)

    def cancel_all(self, symbol):
        self._call("DELETE", "/fapi/v1/allOpenOrders", {"symbol": symbol}, signed=True)

    def stop_close_long(self, symbol, price):
        """Resting stop-market that closes the whole long when the last price trades at or below `price`."""
        return self._call("POST", "/fapi/v1/order", {"symbol": symbol, "side": "SELL", "type": "STOP_MARKET",
                                                     "stopPrice": price, "closePosition": "true",
                                                     "workingType": "CONTRACT_PRICE"}, signed=True)


def fmt(x, step):
    """Round down to the exchange step and format without float noise."""
    d = max(0, -int(math.floor(math.log10(step)))) if step < 1 else 0
    return f"{math.floor(x / step + 1e-9) * step:.{d}f}"


def notify(msg):
    """Send a Telegram message if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are set. Never breaks the run."""
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return
    try:
        data = urllib.parse.urlencode({"chat_id": chat, "text": f"[Binance TESTNET bot] {msg}"}).encode()
        urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=15).read()
    except urllib.error.HTTPError as e:  # a failed alert must not stop trading decisions
        print(f"telegram notify failed: HTTP {e.code} {json.loads(e.read() or b'{}').get('description', '')}")
    except Exception as e:
        print(f"telegram notify failed: {type(e).__name__}")


def log(msg):
    line = f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}Z {msg}"
    print(line)
    DATA.mkdir(parents=True, exist_ok=True)
    with open(LOG_FILE, "a") as f:
        f.write(line + "\n")


def run(dry_run):
    key, secret = os.environ.get("BINANCE_TESTNET_API_KEY"), os.environ.get("BINANCE_TESTNET_API_SECRET")
    if not (key and secret) and not dry_run:
        raise SystemExit("Missing BINANCE_TESTNET_API_KEY / BINANCE_TESTNET_API_SECRET")
    api = Binance(key, secret)
    keyed = bool(key and secret)
    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    if keyed:
        api.check_one_way_mode()
    equity = api.equity() if keyed else 10000.0
    log(f"run start dry_run={dry_run} equity={equity:.2f}")
    if dry_run:
        notify(f"dry run OK: connected, equity {equity:.2f} USDT. Trade alerts will look like this.")
    for sym in SYMBOLS:
        s = state.setdefault(sym, {"last_candle": 0, "stop": None})
        closes, candle_ms = api.closes_4h(sym)
        if candle_ms <= s["last_candle"]:
            log(f"{sym}: candle already handled")
            continue
        if len(closes) < 301:
            log(f"{sym}: only {len(closes)} candles, need 301; skipping")
            continue
        pos, size = api.position(sym) if keyed else (None, 0.0)
        if pos is None:
            s["stop"] = None  # flat (stop may have been hit between runs)
        ind = indicators(closes)
        acts, new_stop = decide(ind, pos, s["stop"])
        step, min_qty, tick, min_notional = api.filters(sym)
        c = ind["close"]
        info = {k: round(v, 6) for k, v in ind.items()}
        log(f"{sym} candle {datetime.fromtimestamp(candle_ms / 1000, timezone.utc):%Y-%m-%d %H:%M} "
            f"pos={pos} actions={acts} stop={new_stop} {info}")
        if dry_run:
            continue
        api.set_leverage_1(sym)
        for a in acts:
            if a in ("close_long", "close_short"):
                if size > 0:
                    api.cancel_all(sym)
                    api.market(sym, "SELL" if a == "close_long" else "BUY", fmt(size, step), True)
                    notify(f"{sym}: closed {'long' if a == 'close_long' else 'short'} ({fmt(size, step)}) near {c}")
                    size = 0.0
            else:
                frac = 1.0 if a == "open_long" else 0.5
                qty = math.floor(equity * SLICE * frac / c / step + 1e-9) * step
                if qty < min_qty or qty * c < min_notional:
                    log(f"{sym}: order {qty} too small (min qty {min_qty}, min notional {min_notional}); not opening")
                    continue
                api.market(sym, "BUY" if a == "open_long" else "SELL", fmt(qty, step), False)
                notify(f"{sym}: opened {'long' if a == 'open_long' else 'short'} {fmt(qty, step)} near {c}")
            with open(TRADES_FILE, "a") as f:
                f.write(json.dumps({"time": datetime.now(timezone.utc).isoformat(), "symbol": sym, "action": a,
                                    "price_ref": c, "stop": new_stop, "indicators": info}) + "\n")
        ends_long = "open_long" in acts or (pos == "long" and "close_long" not in acts)
        if ends_long and new_stop and (new_stop != s["stop"] or "open_long" in acts):
            api.cancel_all(sym)
            api.stop_close_long(sym, fmt(new_stop, tick))
            notify(f"{sym}: long stop {'set' if 'open_long' in acts else 'raised'} to {fmt(new_stop, tick)}")
        elif not ends_long and pos == "long":
            api.cancel_all(sym)  # long gone: remove its stop
        if pos is None and not acts:
            api.cancel_all(sym)  # flat: clear any leftover stop
        s["stop"], s["last_candle"] = new_stop, candle_ms
    if not dry_run:
        STATE_FILE.write_text(json.dumps(state, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    try:
        run(ap.parse_args().dry_run)
    except SystemExit:
        raise
    except Exception as e:  # log and exit non-zero so the workflow shows a failure
        log(f"ERROR {type(e).__name__}: {e}")
        notify(f"ERROR {type(e).__name__}: {str(e)[:300]}")
        sys.exit(1)
