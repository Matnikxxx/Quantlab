# Strategy #12: S72 Keltner + ADX Compression (4h, long + short), forward-test hand-off

Hand-off file. Give it to the session that builds the forward-test bot. **Paper trading only**: use a demo
or testnet account (for example Binance Futures Testnet) with demo/testnet API keys. Never mainnet keys,
never real money.

Source: public trader.dev strategy "S72 Keltner + ADX Compression 4h" (id 01M4N6ZY26686SSKNDT3JFEZ65). The full Pine v6 code is at the end
of this file and is the authority: if anything below disagrees with it, the Pine code wins.

## What it does

A Keltner-channel breakout that trades both ways. It buys when the close crosses above the upper band (EMA 20 + 2.5 x ATR 10) and sells short when it crosses below the lower band, but only when (1) the trend agrees (close above / below EMA 200) and (2) the market was NOT trending on the previous candle (ADX(14) below 30), so the breakout starts from a quiet range. Unlike S76/S77/S78 it has no volatility or bear-market filter, so it can short in any market below EMA 200. Each trade risks 1% of equity.

Exits are only by a stop: an initial stop 2 x ATR(14) from the entry, then a chandelier trail 4 x ATR(14)
behind the best price since entry, which only moves in the trade's favour. An opposite signal reverses
the position.

## Backtest results

Free backtester (backtester/ in this repo): OKX USDT perpetuals, 4h, 2023-01-01 to 2026-12-18, 0.05% fee per
side, no slippage, no funding, risk 1% of equity per trade. "Long" and "Short" are the compounded return of the
long trades alone and of the short trades alone. Last 12 months = trades closed 2025-12-16 to 2026-12-18;
downtrend = trades closed 2026-10-06 to 2026-12-18; Nov 1+ = trades closed 2026-11-01 to 2026-12-18.

| Coin | Return | Trades | Win rate | Max drawdown | Long | Short | Last 12 months | Downtrend | Nov 1+ |
|---|---|---|---|---|---|---|---|---|---|
| BTCUSDT | +43% | 71 | 39% | 7.7% | +24.5% | +15.2% | +10.7% | +1.4% | +2.5% |
| ETHUSDT | +39% | 72 | 36% | 8.7% | +31.9% | +5.1% | +10.6% | +3.7% | +2.7% |
| SOLUSDT | +22% | 62 | 37% | 11.2% | +13.1% | +8.2% | +11.5% | -2.0% | -2.0% |
| XRPUSDT | +16% | 69 | 33% | 13.4% | +9.6% | +6.0% | +20.1% | +4.5% | +4.3% |

trader.dev's own result: +127%, 121 trades, 41% win, 10% max drawdown (BTC, from 2020-03-25). Our port from 2020-09-01: +86%, 115 trades, 43% win, 8% drawdown.

Caveats:
- Designed by its author on BTC 4h (the BTC result is in-sample).
- The most balanced of batch 8: the short side made money on every coin (+5% to +15%).
- Smallest returns of the saved long+short strategies (about 0.5-0.9% a month), but also the smallest drawdowns.
- Because it risks 1% per trade, returns are smaller than the 100%-equity strategies, and so are the drawdowns.
- No slippage or funding in the backtest; expect somewhat lower live results.
- Backtests do not guarantee future results; that is the point of the forward test.

## Market and candles

- USDT perpetual futures: `BTCUSDT`, `ETHUSDT`, `SOLUSDT`, `XRPUSDT` (one-way position mode, 1x leverage).
- 4-hour candles, UTC-aligned (00:00, 04:00, ... 20:00). Use only **completed** candles.
- Evaluate right after each 4h candle closes, once per coin. One position per coin. Do not skip candles: if a
  run is late, still process every candle that closed since the last run, in order.
- **Warm-up:** EMA 200 and ADX(14) need a few hundred candles: load at least **600 completed 4h candles (about 100 days)** before trusting a signal. 1000 is safer for EMA 200 convergence.

## Indicators

- `e` = EMA(close, 200)
- `a` = ATR(14)  (Wilder / RMA, as Pine `ta.atr`)
- `mid` = EMA(close, 20), `a10` = ATR(10)
- `ku` = mid + 2.5 * a10, `kl` = mid - 2.5 * a10
- `adx` = ADX(14) as Pine `[_, _, adx] = ta.dmi(14, 14)`: up = high - high[1], down = low[1] - low;
  +DM = up if up > down and up > 0 else 0; -DM = down if down > up and down > 0 else 0;
  +DI = 100 * RMA(+DM, 14) / RMA(TR, 14), -DI likewise; DX = |+DI - -DI| / (+DI + -DI); ADX = 100 * RMA(DX, 14)
- `sq` = adx[1] < 30  (previous candle's ADX)

## Signals

- `longEntry`  = close > ku AND close[1] <= ku[1] AND sq AND close > e
- `shortEntry` = close < kl AND close[1] >= kl[1] AND sq AND close < e

## Rules (once per completed candle, per coin)

State per coin: position (flat / long / short), `longStop`, `shortStop`, `bestHigh`, `bestLow`.
"Position" means the position held **before** this candle's orders.

```
q = min(equity * 0.01 / (2 * a), equity * 0.98 / close)      # 1% risk to the initial stop, at most 98% of equity

if longEntry and position is flat or short:
    buy q at market (a short is closed first: reversal)
    longStop = close - 2 * a ; bestHigh = high
elif shortEntry and position is flat or long:
    sell short q at market (a long is closed first: reversal)
    shortStop = close + 2 * a ; bestLow = low
else:
    if long:  bestHigh = max(bestHigh, high) ; longStop  = max(longStop,  bestHigh - 4 * a)
    if short: bestLow  = min(bestLow,  low)  ; shortStop = min(shortStop, bestLow  + 4 * a)

keep a resting stop-market order at longStop while long, at shortStop while short (replace it every candle)
```

Notes:
- The stop is the only exit besides a reversal. No take-profit.
- The stop set at a candle close is active from the next candle. If price gaps through it, it fills at the open.
- `equity` = account equity at the candle close (including open profit) for that coin's slice.
- Round qty down to the exchange's lot step; skip the order if below the minimum quantity or notional.
- The backtest filled entries at the signal candle's close (`process_orders_on_close=true`); live, use a market
  order right after the close.

## Python reference (the free backtester's port)

Indicators `ema`, `sma`, `rma`, `atr`, `stdev`, `true_range` are in `backtester/engine.py` (Pine-exact: EMA/RMA
seeded with an SMA, population stdev, leading None values skipped). The engine fills `entry` at the close and
`exit(stop=...)` from the next candle.

```python
def prev_extreme(x, n, fn):
    """Pine ta.highest/lowest(x, n)[1]: extreme of the n bars before this one."""
    return [None] * n + [fn(x[i - n:i]) for i in range(n, len(x))]

def percentrank(x, n):
    """Pine ta.percentrank: % of the previous n values that are <= the current one."""
    out, win = [None] * len(x), []   # win: the previous n values, kept sorted
    for i, v in enumerate(x):
        if i >= n and v is not None and len(win) == n:
            out[i] = 100 * bisect.bisect_right(win, v) / n
        if v is None:
            win = []
            continue
        bisect.insort(win, v)
        if len(win) > n:
            win.remove(x[i - n])
    return out

def risk_qty(eng, c, stop_dist, cap=1.0):
    eq = eng.equity(c)
    return min(eq * 0.01 / stop_dist, eq * cap / c)

def _calm(c):
    roc1 = [None] + [100 * (c[i] - c[i - 1]) / c[i - 1] for i in range(1, len(c))]
    return [v is not None and v <= 60 for v in percentrank(stdev(roc1, 180), 2190)]

def _regime_breakout(bars, long_sig, short_sig):
    """Shared S76/S77 body: reversal entries at 1% risk (cap 98%), 2xATR stop, 4xATR chandelier trail."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    a = atr(h, l, c, 14)
    st = {"ls": None, "ss": None, "bh": None, "bl": None}

    def step(eng, i):
        if a[i] is None:
            return
        q = risk_qty(eng, c[i], 2 * a[i], 0.98)
        if long_sig(i) and eng.position <= 0:
            eng.entry(1, q)
            st["ls"], st["bh"] = c[i] - 2 * a[i], h[i]
        elif short_sig(i) and eng.position >= 0:
            eng.entry(-1, q)
            st["ss"], st["bl"] = c[i] + 2 * a[i], l[i]
        else:
            if eng.position > 0:
                st["bh"] = max(st["bh"], h[i])
                st["ls"] = max(st["ls"], st["bh"] - 4 * a[i])
            if eng.position < 0:
                st["bl"] = min(st["bl"], l[i])
                st["ss"] = min(st["ss"], st["bl"] + 4 * a[i])
        eng.exit(stop=st["ls"], direction=1)
        eng.exit(stop=st["ss"], direction=-1)
    return step

def _bands(mid, w, k):
    up = [None if None in (m, x) else m + k * x for m, x in zip(mid, w)]
    return up, [None if None in (m, x) else m - k * x for m, x in zip(mid, w)]

def _cross_bands(bars, mid, width, k, long_ok, short_ok):
    """Close crosses the upper (long) / lower (short) band, then the _regime_breakout body."""
    c = bars["c"]
    up, dn = _bands(mid, width, k)
    ok = lambda i: i > 0 and None not in (up[i], up[i - 1])
    return _regime_breakout(bars, lambda i: ok(i) and c[i] > up[i] and c[i - 1] <= up[i - 1] and long_ok(i),
                            lambda i: ok(i) and c[i] < dn[i] and c[i - 1] >= dn[i - 1] and short_ok(i))

def _trend(c):
    """EMA200 side and the ~daily SMA200 bear filter shared by the regime family."""
    e, s = ema(c, 200), sma(c, 1200)
    above = lambda i: e[i] is not None and c[i] > e[i]
    below = lambda i: e[i] is not None and c[i] < e[i]
    bear = lambda i: s[i] is not None and c[i] < s[i]
    return above, below, bear


def adx(h, l, c, n=14):
    """Pine ta.dmi(n, n) ADX: Wilder-smoothed directional movement."""
    tr = [None] + true_range(h, l, c)[1:]          # Pine ta.tr is na on the first bar
    pdm, mdm = [None], [None]
    for i in range(1, len(c)):
        up, dn = h[i] - h[i - 1], l[i - 1] - l[i]
        pdm.append(up if up > dn and up > 0 else 0.0)
        mdm.append(dn if dn > up and dn > 0 else 0.0)
    t, p, m = rma(tr, n), rma(pdm, n), rma(mdm, n)
    dx = [None] * len(c)
    for i in range(len(c)):
        if None not in (t[i], p[i], m[i]) and t[i] > 0:
            pi, mi = 100 * p[i] / t[i], 100 * m[i] / t[i]
            dx[i] = abs(pi - mi) / (pi + mi if pi + mi else 1)
    return [None if v is None else 100 * v for v in rma(dx, n)]

def s72_keltner_adx(bars):
    """S72: Keltner(EMA20, 2.5xATR10) cross out of a non-trending market (prior-bar ADX < 30), EMA200 side."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    above, below, _ = _trend(c)
    ax = adx(h, l, c)
    sq = lambda i: ax[i - 1] is not None and ax[i - 1] < 30
    return _cross_bands(bars, ema(c, 20), atr(h, l, c, 10), 2.5, lambda i: sq(i) and above(i), lambda i: sq(i) and below(i))
```

## Pine v6 source (authoritative)

```pine
//@version=6
// S72 Keltner + ADX Compression 4h. BTCUSD 4h. Close crosses EMA20 +/- 2.5*ATR(10) with prior-bar ADX(14) < 30 and EMA200 side (no regime layer).
// Initial stop 2*ATR(14), chandelier trail 4*ATR(14). Risk 1% of equity per trade.
strategy("S72 Keltner + ADX Compression 4h", overlay=true, pyramiding=1, process_orders_on_close=true, commission_type=strategy.commission.percent, commission_value=0.05, initial_capital=10000, default_qty_type=strategy.percent_of_equity, default_qty_value=100, margin_long=100, margin_short=100)

riskPct = input.float(1.0, "Risk %")
e = ta.ema(close, 200)
s = ta.sma(close, 1200)
a = ta.atr(14)
calm = ta.percentrank(ta.stdev(ta.roc(close, 1), 180), 2190) <= 60
mid = ta.ema(close, 20)
a10 = ta.atr(10)
ku = mid + 2.5 * a10
kl = mid - 2.5 * a10
[dp, dm, adxVal] = ta.dmi(14, 14)
sq = adxVal[1] < 30
longEntry = close > ku and close[1] <= ku[1] and sq and close > e
shortEntry = close < kl and close[1] >= kl[1] and sq and close < e
q = math.min((strategy.equity * riskPct / 100) / (2 * a), strategy.equity * 0.98 / close)
var float longStop = na
var float shortStop = na
var float bestHigh = na
var float bestLow = na
if longEntry and strategy.position_size <= 0
    strategy.entry("L", strategy.long, qty=q)
    longStop := close - 2 * a
    bestHigh := high
else if shortEntry and strategy.position_size >= 0
    strategy.entry("S", strategy.short, qty=q)
    shortStop := close + 2 * a
    bestLow := low
else
    if strategy.position_size > 0
        bestHigh := math.max(bestHigh, high)
        longStop := math.max(longStop, bestHigh - 4 * a)
    if strategy.position_size < 0
        bestLow := math.min(bestLow, low)
        shortStop := math.min(shortStop, bestLow + 4 * a)
strategy.exit("LX", from_entry="L", stop=longStop)
strategy.exit("SX", from_entry="S", stop=shortStop)
```

Paper research only. Not financial advice.
