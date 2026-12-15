"""Small backtest engine that copies TradingView's strategy fill rules for the settings our Pine strategies use:
process_orders_on_close=true, 100% of equity per trade, 0.05% commission per side, no leverage, pyramiding=1.

Per bar: resting stop orders are checked first against the bar's open/high/low; then the strategy runs on the
closed bar; then its orders fill at that bar's close, in the order they were placed. Like Pine,
`position` seen by the strategy is the position before this bar's orders fill.
"""


def sma(x, n):
    out, s = [None] * len(x), 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def _smoothed(x, n, alpha):
    """Pine ta.ema / ta.rma: seeded with the SMA of the first n values."""
    out, prev = [None] * len(x), None
    seed = sma(x, n)
    for i, v in enumerate(x):
        if prev is None:
            prev = seed[i]
        else:
            prev = alpha * v + (1 - alpha) * prev
        out[i] = prev
    return out


def ema(x, n):
    return _smoothed(x, n, 2 / (n + 1))


def rma(x, n):
    return _smoothed(x, n, 1 / n)


def stdev(x, n):
    """Population standard deviation, as Pine ta.stdev."""
    out, m = [None] * len(x), sma(x, n)
    for i in range(n - 1, len(x)):
        w = x[i - n + 1:i + 1]
        out[i] = (sum((v - m[i]) ** 2 for v in w) / n) ** 0.5
    return out


def true_range(h, l, c):
    return [h[0] - l[0]] + [max(h[i], c[i - 1]) - min(l[i], c[i - 1]) for i in range(1, len(c))]


def atr(h, l, c, n):
    return rma(true_range(h, l, c), n)


def rolling_sum(x, n):
    out, s = [None] * len(x), 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        if i >= n - 1:
            out[i] = s
    return out


class Engine:
    def __init__(self, bars, capital=10000.0, fee=0.0005, trade_from=None):
        self.t, self.o, self.h, self.l, self.c = (bars[k] for k in ("t", "o", "h", "l", "c"))
        self.capital, self.fee = capital, fee
        self.cash = capital          # equity with no open position (realised)
        self.qty = 0.0               # signed: >0 long, <0 short
        self.entry_px = self.entry_t = None
        self.entry_fee = 0.0
        self.stop = None             # resting stop for the open position
        self.trades, self.curve, self._orders = [], [], []
        self.trade_from = trade_from  # ms: earlier bars only warm up indicators and strategy state

    # ----- read by strategies
    @property
    def position(self):
        return self.qty

    def equity(self, px):
        return self.cash + (self.qty * (px - self.entry_px) if self.qty else 0.0)

    # ----- order calls (fill at this bar's close, in call order)
    def entry(self, direction):
        """direction +1 long / -1 short; 100% of equity. Reverses an opposite position; ignored if already in it."""
        self._orders.append(("entry", direction))

    def close(self):
        if self.qty:                 # Pine: strategy.close does nothing while flat (even if an entry is pending)
            self._orders.append(("close", None))

    def exit_stop(self, price):
        """Set/replace the resting stop of the open (or just-entered) position; active from the next bar."""
        self._orders.append(("stop", price))

    # ----- fills
    def _open(self, i, direction, px):
        qty = self.cash / px
        self.entry_fee = qty * px * self.fee
        self.cash -= self.entry_fee
        self.qty, self.entry_px, self.entry_t = direction * qty, px, self.t[i]

    def _close(self, i, px):
        q = self.qty
        exit_fee = abs(q) * px * self.fee
        pnl = q * (px - self.entry_px)
        before = self.cash + self.entry_fee  # equity when the trade was opened
        self.cash += pnl - exit_fee
        self.trades.append({"dir": 1 if q > 0 else -1, "entry_t": self.entry_t, "exit_t": self.t[i],
                            "entry": self.entry_px, "exit": px, "profit": pnl - exit_fee - self.entry_fee,
                            "equity_before": before})
        self.qty, self.entry_px, self.stop = 0.0, None, None

    def run(self, strategy):
        for i in range(len(self.c)):
            o, h, l, c = self.o[i], self.h[i], self.l[i], self.c[i]
            if self.qty and self.stop is not None:
                if self.qty > 0 and l <= self.stop:
                    self._close(i, min(o, self.stop))
                elif self.qty < 0 and h >= self.stop:
                    self._close(i, max(o, self.stop))
            worst = (l if self.qty > 0 else h) if self.qty else c
            self.curve.append(min(self.equity(worst), self.equity(c)))
            self._orders = []
            strategy(self, i)
            if self.trade_from and self.t[i] < self.trade_from:
                self._orders = []
            for kind, arg in self._orders:
                if kind == "entry":
                    if self.qty and (self.qty > 0) == (arg > 0):
                        continue             # already in that direction (pyramiding=1)
                    if self.qty:
                        self._close(i, c)
                    self._open(i, arg, c)
                elif kind == "close" and self.qty:
                    self._close(i, c)
                elif kind == "stop":
                    self.stop = arg
            if not self.qty:
                self.stop = None
            self.curve[-1] = min(self.curve[-1], self.equity(c))
        return self                  # an open position stays open; stats() values it at the last close


def stats(eng, start_t=None):
    """Return %, trades, win rate %, max drawdown % (equity peak to intrabar trough)."""
    tr = [t for t in eng.trades if start_t is None or t["entry_t"] >= start_t]
    peak, dd = 0.0, 0.0
    first = next((k for k, t in enumerate(eng.t) if start_t is None or t >= start_t), 0)
    for v in eng.curve[first:]:
        peak = max(peak, v)
        dd = max(dd, (peak - v) / peak)
    wins = sum(t["profit"] > 0 for t in tr)
    return {"ret": 100 * (eng.equity(eng.c[-1]) / eng.capital - 1), "open": eng.qty != 0, "n": len(tr), "wr": 100 * wins / len(tr) if tr else 0.0,
            "dd": 100 * dd}


def window_return(trades, a, b):
    """Compounded % of trades that closed in [a, b) (ms), and their count and wins."""
    sel = [t for t in trades if a <= t["exit_t"] < b]
    g = 1.0
    for t in sel:
        g *= 1 + t["profit"] / t["equity_before"]
    return 100 * (g - 1), len(sel), sum(t["profit"] > 0 for t in sel)
