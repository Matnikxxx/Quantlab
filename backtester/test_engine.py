import unittest

from engine import Engine, ema, stats, window_return


def bars(rows):
    t = [i * 14400000 for i in range(len(rows))]
    o, h, l, c = (list(x) for x in zip(*rows))
    return {"t": t, "o": o, "h": h, "l": l, "c": c, "v": [1.0] * len(rows)}


class EngineTest(unittest.TestCase):
    def test_fills_at_close_with_fees_and_close_is_noop_while_flat(self):
        b = bars([(100, 100, 100, 100), (100, 110, 100, 110), (110, 120, 110, 120)])

        def step(eng, i):
            if i == 0:
                eng.close()      # flat: ignored
                eng.entry(1)
                eng.close()      # still flat when called: ignored, like Pine
            if i == 2:
                eng.close()
        eng = Engine(b, capital=1000).run(step)
        self.assertEqual(len(eng.trades), 1)
        qty = 1000 / 100
        expected = qty * 20 - qty * 100 * 0.0005 - qty * 120 * 0.0005
        self.assertAlmostEqual(eng.trades[0]["profit"], expected)
        self.assertAlmostEqual(stats(eng)["ret"], expected / 10)

    def test_stop_fills_at_open_on_gap_and_from_next_bar(self):
        b = bars([(100, 100, 100, 100), (100, 101, 90, 100), (80, 85, 70, 75)])

        def step(eng, i):
            if i == 0:
                eng.entry(1)
                eng.exit_stop(95)  # placed with the entry: not checked on the entry bar itself
        eng = Engine(b, capital=1000, fee=0).run(step)
        self.assertEqual(eng.trades[0]["exit"], 95)       # bar 1 low 90 hits 95
        b2 = bars([(100, 100, 100, 100), (80, 85, 70, 75)])
        eng2 = Engine(b2, capital=1000, fee=0).run(step)
        self.assertEqual(eng2.trades[0]["exit"], 80)      # gap below the stop fills at the open

    def test_reversal_and_window(self):
        b = bars([(100, 100, 100, 100), (100, 100, 100, 90), (90, 90, 90, 80)])

        def step(eng, i):
            eng.entry(1 if i == 0 else -1)
        eng = Engine(b, capital=1000, fee=0).run(step)
        self.assertEqual([t["dir"] for t in eng.trades], [1])
        self.assertLess(eng.position, 0)
        r, n, w = window_return(eng.trades, 0, 10 ** 13)
        self.assertEqual((round(r), n, w), (-10, 1, 0))

    def test_ema_seeded_with_sma_like_pine(self):
        self.assertEqual(ema([1, 2, 3, 4], 3)[:3], [None, None, 2.0])
        self.assertAlmostEqual(ema([1, 2, 3, 4], 3)[3], 3.0)


if __name__ == "__main__":
    unittest.main()


class ExtraTest(unittest.TestCase):
    def test_take_profit_and_stop_same_bar_use_nearer_extreme_first(self):
        b = bars([(100, 100, 100, 100), (100, 112, 99, 105), (100, 101, 85, 90)])

        def step(eng, i):
            if i == 0:
                eng.entry(1, qty=5)
                eng.exit(stop=90, limit=110, direction=1)
        eng = Engine(b, capital=1000, fee=0).run(step)
        self.assertEqual((eng.trades[0]["exit"], len(eng.trades)), (110, 1))  # only the limit is in bar 1's range

        b2 = bars([(100, 100, 100, 100), (100, 110, 85, 100)])  # both in range; open nearer the high
        eng2 = Engine(b2, capital=1000, fee=0).run(step)
        self.assertEqual(eng2.trades[0]["exit"], 110)

    def test_percentrank_matches_brute_force(self):
        from strategies import percentrank
        x = [3, 1, 4, 1, 5, 9, 2, 6, 5, 3, 5]
        brute = [None] * 3 + [100 * sum(v <= x[i] for v in x[i - 3:i]) / 3 for i in range(3, len(x))]
        self.assertEqual(percentrank(x, 3), brute)
