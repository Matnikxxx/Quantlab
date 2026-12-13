"""Offline checks for the Binance testnet bot against a fake exchange.

    python test_bot.py
"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import bot


class FakeExchange:
    """Serves candles that trigger a long entry; records every call."""

    def __init__(self, pos_amt="0"):
        self.calls, self.pos_amt = [], pos_amt
        closes = [100.0] * 340 + [100.0 + i * 0.1 for i in range(60)] + [140.0]
        self.rows = [[i * 4 * 3600 * 1000, "0", "0", "0", str(c), "0", (i + 1) * 4 * 3600 * 1000 - 1]
                     for i, c in enumerate(closes)]

    def __call__(self, method, path, params=None, signed=False):
        self.calls.append((method, path, dict(params or {})))
        if path == "/fapi/v1/klines":
            return self.rows
        if path == "/fapi/v1/exchangeInfo":
            return {"symbols": [{"symbol": "BTCUSDT", "filters": [
                {"filterType": "MARKET_LOT_SIZE", "stepSize": "0.001", "minQty": "0.001"},
                {"filterType": "PRICE_FILTER", "tickSize": "0.10"},
                {"filterType": "MIN_NOTIONAL", "notional": "100"}]}]}
        if path == "/fapi/v1/positionSide/dual":
            return {"dualSidePosition": False}
        if path == "/fapi/v2/account":
            return {"totalMarginBalance": "10000"}
        if path == "/fapi/v2/positionRisk":
            return [{"positionAmt": self.pos_amt}]
        return {}


def patched(fake, d, dry=False):
    return [mock.patch.object(bot, "STATE_FILE", Path(d) / "s.json"),
            mock.patch.object(bot, "TRADES_FILE", Path(d) / "t.jsonl"),
            mock.patch.object(bot, "LOG_FILE", Path(d) / "l.log"),
            mock.patch.object(bot, "DATA", Path(d)),
            mock.patch.object(bot, "SYMBOLS", ["BTCUSDT"]),
            mock.patch.dict(bot.os.environ, {} if dry else {"BINANCE_TESTNET_API_KEY": "k", "BINANCE_TESTNET_API_SECRET": "s"}),
            mock.patch.object(bot.Binance, "_call", lambda self, *a, **k: fake(*a, **k))]


class Run(unittest.TestCase):
    def run_bot(self, fake, dry=False, times=1):
        with tempfile.TemporaryDirectory() as d:
            ps = patched(fake, d, dry)
            for p in ps:
                p.start()
            try:
                for _ in range(times):
                    bot.run(dry_run=dry)
            finally:
                for p in ps:
                    p.stop()

    def test_opens_long_with_stop_once(self):
        fake = FakeExchange()
        self.run_bot(fake, times=2)
        orders = [p for m, path, p in fake.calls if path == "/fapi/v1/order"]
        self.assertEqual(len(orders), 2)  # one market buy + one stop, and nothing on the repeat run
        self.assertEqual((orders[0]["side"], orders[0]["type"], orders[0]["quantity"]), ("BUY", "MARKET", "17.857"))
        self.assertEqual((orders[1]["type"], orders[1]["stopPrice"], orders[1]["closePosition"]), ("STOP_MARKET", "135.8", "true"))

    def test_long_signal_reverses_short(self):
        fake = FakeExchange(pos_amt="-5")
        self.run_bot(fake)
        orders = [p for m, path, p in fake.calls if path == "/fapi/v1/order"]
        self.assertEqual((orders[0]["side"], orders[0]["quantity"], orders[0].get("reduceOnly")), ("BUY", "5.000", "true"))
        self.assertEqual(orders[1]["side"], "BUY")
        self.assertEqual(orders[2]["type"], "STOP_MARKET")

    def test_telegram_alerts_on_trades(self):
        fake, sent = FakeExchange(), []
        env = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"}
        with mock.patch.dict(bot.os.environ, env), \
                mock.patch.object(bot.urllib.request, "urlopen", lambda url, data=None, timeout=0: sent.append(data) or mock.MagicMock()):
            self.run_bot(fake)
        msgs = [bot.urllib.parse.parse_qs(d.decode())["text"][0] for d in sent]
        self.assertEqual(len(msgs), 2)
        self.assertIn("opened long 17.857", msgs[0])
        self.assertIn("long stop set to 135.8", msgs[1])

    def test_dry_run_without_keys_places_nothing(self):
        fake = FakeExchange()
        self.run_bot(fake, dry=True)
        self.assertFalse([c for c in fake.calls if c[0] in ("POST", "DELETE")])

    def test_only_testnet_host_in_code(self):
        src = Path(bot.__file__).read_text()
        self.assertEqual(bot.TESTNET_HOST, "https://testnet.binancefuture.com")
        self.assertNotIn("fapi.binance.com", src)
        self.assertNotIn("api.binance.com", src)

    def test_signature_matches_binance_doc_example(self):
        # HMAC example from Binance's API docs (USD-M futures, "SIGNED endpoint examples").
        secret = "2b5eb11e18796d12d88f13dc27dbbd02c2cc51ff7059765ed9821957d82bb4d9"
        qs = ("symbol=BTCUSDT&side=BUY&type=LIMIT&quantity=1&price=9000&timeInForce=GTC"
              "&recvWindow=5000&timestamp=1591702613943")
        sig = bot.hmac.new(secret.encode(), qs.encode(), bot.hashlib.sha256).hexdigest()
        self.assertEqual(sig, "3c661234138461fcc7a7d8746c6558c9842d4e10870d2ecbedf7777cad694af9")


if __name__ == "__main__":
    unittest.main(verbosity=2)
