# Strategy #13: S78 Bollinger Breakout + Regime (4h, long + short), forward-test hand-off

Hand-off file. Give it to the session that builds the forward-test bot. **Paper trading only**: use a demo
or testnet account (for example Binance Futures Testnet) with demo/testnet API keys. Never mainnet keys,
never real money.

Source: public trader.dev strategy "S78 Bollinger Breakout + Regime 4h" (id 01M4N6ZX0ZCZJ05JAY5AF0009X). The full Pine v6 code is at the end
of this file and is the authority: if anything below disagrees with it, the Pine code wins.

## What it does

A Bollinger-band breakout that trades both ways. It buys when the close crosses above the upper band (SMA 20 + 2.5 standard deviations) and sells short when it crosses below the lower band, but only when (1) the trend agrees (EMA 200) and (2) volatility is calm (bottom 60% of the last year). Shorts are only allowed below the ~200-day average (SMA 1200 on 4h), i.e. in a bear market. Each trade risks 1% of equity.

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
| BTCUSDT | +108% | 75 | 39% | 11.7% | +86.6% | +11.3% | +9.6% | +4.1% | +5.7% |
| ETHUSDT | +78% | 76 | 39% | 8.5% | +67.4% | +6.4% | +23.6% | +5.5% | +5.5% |
| SOLUSDT | +61% | 78 | 37% | 11.1% | +58.6% | +1.2% | +11.9% | +3.6% | +3.6% |
| XRPUSDT | +26% | 94 | 37% | 13.0% | +25.5% | +0.3% | +23.0% | +1.5% | +1.5% |

trader.dev's own result: +119%, 113 trades, 42% win, 12% max drawdown (BTC, from 2020-03-25). Our port from 2021-09-15 (after its 2700-candle warm-up): +140%, 107 trades, 44% win, 12% drawdown.

Caveats:
- Designed by its author on BTC 4h (the BTC result is in-sample).
- Most of the profit is from longs. The short side is positive on all 4 coins but small on SOL (+1.2%) and XRP (+0.3%): treat the shorts there as roughly break-even.
- Because it risks 1% per trade, returns are smaller than the 100%-equity strategies, and so are the drawdowns.
- No slippage or funding in the backtest; expect somewhat lower live results.
- Backtests do not guarantee future results; that is the point of the forward test.

## Market and candles

- USDT perpetual futures: `BTCUSDT`, `ETHUSDT`, `SOLUSDT`, `XRPUSDT` (one-way position mode, 1x leverage).
- 4-hour candles, UTC-aligned (00:00, 04:00, ... 20:00). Use only **completed** candles.
- Evaluate right after each 4h candle closes, once per coin. One position per coin. Do not skip candles: if a
  run is late, still process every candle that closed since the last run, in order.
- **Warm-up:** The volatility rank uses 180 + 2190 candles and the regime filter uses SMA 1200, so load at least **2700 completed 4h candles (about 450 days)** before trusting a signal. Exchanges return 1000-1500 candles per request, so page backwards with `endTime`.

## Indicators

- `e` = EMA(close, 200)
- `s` = SMA(close, 1200)  (about the daily 200-day average)
- `a` = ATR(14)  (Wilder / RMA, as Pine `ta.atr`)
- `roc1` = 100 * (close - close[1]) / close[1]
- `calm` = percentrank(stdev(roc1, 180), 2190) <= 60
  (`stdev` is the population standard deviation, Pine `ta.stdev`; `percentrank(x, n)` = % of the **previous** n values that are <= the current value, Pine `ta.percentrank`)
- `mid` = SMA(close, 20), `sd` = stdev(close, 20)
- `bu` = mid + 2.5 * sd, `bl` = mid - 2.5 * sd

## Signals

- `longEntry`  = close > bu AND close[1] <= bu[1] AND close > e AND calm
- `shortEntry` = close < bl AND close[1] >= bl[1] AND close < e AND calm AND close < s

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


def s78_bollinger_regime(bars):
    """S78: Bollinger(SMA20, 2.5 stdev) cross, EMA200 side, calm volatility; shorts below SMA1200."""
    c = bars["c"]
    above, below, bear = _trend(c)
    calm = _calm(c)
    return _cross_bands(bars, sma(c, 20), stdev(c, 20), 2.5, lambda i: above(i) and calm[i],
                        lambda i: below(i) and calm[i] and bear(i))
```

## Pine v6 source (authoritative)

```pine
//@version=6
// S78 Bollinger Breakout + Regime 4h. BTCUSD 4h. Close crosses SMA(20) +/- 2.5*stdev(20), EMA200 side, calm-vol gate (<=60th pct of 1y), shorts only below SMA1200.
// Initial stop 2*ATR(14), chandelier trail 4*ATR(14). Risk 1% of equity per trade.
strategy("S78 Bollinger Breakout + Regime 4h", overlay=true, pyramiding=1, process_orders_on_close=true, commission_type=strategy.commission.percent, commission_value=0.05, initial_capital=10000, default_qty_type=strategy.percent_of_equity, default_qty_value=100, margin_long=100, margin_short=100)

riskPct = input.float(1.0, "Risk %")
e = ta.ema(close, 200)
s = ta.sma(close, 1200)
a = ta.atr(14)
calm = ta.percentrank(ta.stdev(ta.roc(close, 1), 180), 2190) <= 60
mid = ta.sma(close, 20)
sd = ta.stdev(close, 20)
bu = mid + 2.5 * sd
bl = mid - 2.5 * sd
longEntry = close > bu and close[1] <= bu[1] and close > e and calm
shortEntry = close < bl and close[1] >= bl[1] and close < e and calm and close < s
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
