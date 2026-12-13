"""Offline checks for bot.py: indicators, decision rules and one full run against a fake demo exchange.

    python test_bot.py
"""
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import bot


def base(**kw):
    ind = {"close": 100.0, "basis": 95.0, "upper": 105.0, "ema100": 90.0, "sma300": 90.0,
           "sma200": 90.0, "sma10": 99.0, "rsi2": 50.0}
    ind.update(kw)
    return ind


class Indicators(unittest.TestCase):
    def test_against_pandas(self):
        try:
            import pandas as pd
        except ImportError:
            self.skipTest("pandas not installed")
        rnd = random.Random(1)
        xs = [100.0]
        for _ in range(600):
            xs.append(xs[-1] * (1 + rnd.gauss(0, 0.02)))
        c = pd.Series(xs)
        ind = bot.indicators(xs)
        self.assertAlmostEqual(ind["basis"], c.rolling(20).mean().iloc[-1], 9)
        self.assertAlmostEqual(ind["upper"], (c.rolling(20).mean() + 2 * c.rolling(20).std(ddof=0)).iloc[-1], 9)
        self.assertAlmostEqual(ind["ema100"], c.ewm(span=100, adjust=False).mean().iloc[-1], 9)
        self.assertAlmostEqual(ind["sma300"], c.rolling(300).mean().iloc[-1], 9)
        d = c.diff().dropna()
        up = d.clip(lower=0).ewm(alpha=0.5, adjust=False).mean()
        dn = (-d).clip(lower=0).ewm(alpha=0.5, adjust=False).mean()
        self.assertAlmostEqual(ind["rsi2"], (100 - 100 / (1 + up / dn)).iloc[-1], 9)


class Decide(unittest.TestCase):
    def test_long_entry_sets_3pct_stop(self):
        acts, stop = bot.decide(base(close=106), None, None)
        self.assertEqual(acts, ["open_long"])
        self.assertAlmostEqual(stop, 106 * 0.97)

    def test_long_needs_trend_filters(self):
        self.assertEqual(bot.decide(base(close=106, sma300=110), None, None)[0], [])
        self.assertEqual(bot.decide(base(close=106, ema100=110), None, None)[0], [])

    def test_stop_ratchets_up_only(self):
        _, stop = bot.decide(base(close=110, upper=105), "long", 100.0)
        self.assertAlmostEqual(stop, 110 * 0.97)
        _, stop = bot.decide(base(close=104, upper=105), "long", 106.0)
        self.assertEqual(stop, 106.0)  # no new high above upper band: unchanged

    def test_long_exit_below_basis(self):
        acts, stop = bot.decide(base(close=94), "long", 99.0)
        self.assertEqual(acts, ["close_long"])
        self.assertIsNone(stop)

    def test_long_exit_with_short_signal_reverses(self):
        acts, _ = bot.decide(base(close=89, rsi2=95, sma200=95), "long", 99.0)
        self.assertEqual(acts, ["close_long", "open_short"])

    def test_short_entry_and_exit(self):
        self.assertEqual(bot.decide(base(close=89, sma200=95, rsi2=95), None, None)[0], ["open_short"])
        self.assertEqual(bot.decide(base(close=89, sma200=95, rsi2=95, sma10=92), "short", None)[0], ["close_short"])
        self.assertEqual(bot.decide(base(close=89, sma200=95, rsi2=95, sma10=85), "short", None)[0], [])  # stay short

    def test_short_not_reentered_same_candle(self):
        acts, _ = bot.decide(base(close=89, sma200=95, rsi2=95, sma10=92), "short", None)
        self.assertNotIn("open_short", acts)

    def test_long_signal_reverses_short(self):
        acts, stop = bot.decide(base(close=106), "short", None)
        self.assertEqual(acts, ["close_short", "open_long"])
        self.assertAlmostEqual(stop, 106 * 0.97)

    def test_fmt_rounds_down(self):
        self.assertEqual(bot.fmt(0.123456, 0.001), "0.123")
        self.assertEqual(bot.fmt(12.9, 1), "12")
        self.assertEqual(bot.fmt(101.2349, 0.01), "101.23")


class FakeExchange:
    """Stands in for the demo API: records orders, serves candles that trigger a long entry."""

    def __init__(self):
        self.calls, self.pos = [], None
        closes = [100.0] * 340 + [100.0 + i * 0.1 for i in range(60)] + [140.0]
        self.rows = [[str(i * 4 * 3600 * 1000), "0", "0", "0", str(c), "0", "0"] for i, c in enumerate(closes)]

    def __call__(self, method, path, params=None, signed=False):
        self.calls.append((method, path, params))
        if path == "/v5/market/kline":
            return {"list": list(reversed(self.rows))}
        if path == "/v5/market/instruments-info":
            return {"list": [{"lotSizeFilter": {"qtyStep": "0.001", "minOrderQty": "0.001"}, "priceFilter": {"tickSize": "0.1"}}]}
        if path == "/v5/account/wallet-balance":
            return {"list": [{"totalEquity": "10000"}]}
        if path == "/v5/position/list":
            return {"list": []}
        return {}


class FullRun(unittest.TestCase):
    def test_one_candle_opens_long_with_stop_and_is_not_repeated(self):
        fake = FakeExchange()
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(bot, "STATE_FILE", Path(d) / "s.json"), \
                mock.patch.object(bot, "TRADES_FILE", Path(d) / "t.jsonl"), \
                mock.patch.object(bot, "LOG_FILE", Path(d) / "l.log"), \
                mock.patch.object(bot, "SYMBOLS", ["BTCUSDT"]), \
                mock.patch.object(bot, "load_keys", return_value=("k", "s")), \
                mock.patch.object(bot.Bybit, "_call", lambda self, *a, **k: fake(*a, **k)):
            bot.run(dry_run=False)
            orders = [p for m, path, p in fake.calls if path == "/v5/order/create"]
            stops = [p for m, path, p in fake.calls if path == "/v5/position/trading-stop"]
            self.assertEqual(len(orders), 1)
            self.assertEqual(orders[0]["side"], "Buy")
            self.assertEqual(orders[0]["qty"], "17.857")  # 25% of 10,000 / 140, rounded down to 0.001
            self.assertEqual(stops[0]["stopLoss"], "135.8")  # 140 * 0.97
            n = len(fake.calls)
            bot.run(dry_run=False)  # same candle again: no new orders
            self.assertFalse([c for c in fake.calls[n:] if c[1] == "/v5/order/create"])

    def test_only_demo_host_in_code(self):
        src = Path(bot.__file__).read_text()
        self.assertEqual(bot.DEMO_HOST, "https://api-demo.bybit.com")
        self.assertNotIn("api.bybit.com", src.replace("api-demo.bybit.com", ""))
        self.assertNotIn("testnet", src)

if __name__ == "__main__":
    unittest.main(verbosity=2)
