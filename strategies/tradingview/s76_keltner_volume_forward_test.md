# Strategy #11: S76 Keltner + Volume + Regime (4h, long + short), forward-test hand-off

Hand-off file. Give it to the session that builds the forward-test bot. **Paper trading only**: use a demo
or testnet account (for example Binance Futures Testnet) with demo/testnet API keys. Never mainnet keys,
never real money.

Source: public trader.dev strategy "S76 Keltner + Volume + Regime 4h" (id 01M4N6PHEJJQMCQ2C517TB1S9X). The full Pine v6 code is at the end
of this file and is the authority: if anything below disagrees with it, the Pine code wins.

## What it does

A breakout strategy that trades both ways. It buys when price closes above the upper Keltner band (EMA 20 + 2 ATR) with strong volume, or sells short when it closes below the lower band with strong volume, but only with the trend (EMA 200) and when volatility is calm (bottom 60% of the last year). Shorts are only allowed below the ~200-day average (SMA 1200 on 4h), i.e. in a bear market. Each trade risks 1% of equity.

Exits are only by a stop: an initial stop 2 x ATR(14) from the entry, then a chandelier trail 4 x ATR(14)
behind the best price since entry, which only moves in the trade's favour. An opposite signal reverses
the position.

## Backtest results

Free backtester (backtester/ in this repo): OKX USDT perpetuals, 4h, 2023-01-01 to 2026-12-16, 0.05% fee per
side, no slippage, no funding, risk 1% of equity per trade. "Long" and "Short" are the profit from long and
short trades as % of starting capital. Last 12 months = trades closed 2025-12-16 to 2026-12-16;
downtrend = trades closed 2026-10-06 to 2026-12-16.

| Coin | Return | Trades | Win rate | Max drawdown | Long | Short | Last 12 months | Downtrend |
|---|---|---|---|---|---|---|---|---|
| BTCUSDT | +119% | 64 | 41% | 8% | +96% | +24% | +28.3% | +4.6% |
| ETHUSDT | +49% | 64 | 38% | 11% | +32% | +17% | +16.7% | +4.5% |
| SOLUSDT | +48% | 73 | 36% | 8% | +34% | +14% | +7.0% | +3.6% |
| XRPUSDT | +33% | 73 | 29% | 15% | +32% | +1% | +22.9% | +3.2% |

trader.dev's own result for comparison: +134%, 95 trades, 42% win, 8% max drawdown (BTC, 2020-03-25 to 2026-10-11); our port: +150%, 89 trades, 45%, 8%.

Caveats:
- Designed by its author on BTC 4h (the BTC result is in-sample).
- Because it risks 1% per trade, returns are smaller than the 100%-equity strategies, and so are the drawdowns.
- Only shorts below the 200-day average, so it shorts in bear markets and mostly goes long in bull markets.
- Backtests do not guarantee future results; that is the point of the forward test.

## Market and candles

- USDT perpetual futures: `BTCUSDT`, `ETHUSDT`, `SOLUSDT`, `XRPUSDT` (one-way position mode, 1x leverage).
- 4-hour candles, UTC-aligned (00:00, 04:00, ... 20:00). Use only **completed** candles. Needs volume.
- Evaluate right after each 4h candle closes, once per coin. One position per coin.
- **Warm-up:** the volatility rank uses 180 + 2190 candles and the regime filter uses SMA 1200, so load at
  least **2700 completed 4h candles (about 450 days)** before trusting a signal. Exchanges return 1000-1500
  candles per request, so page backwards with `endTime`.

## Indicators

- `mid` = EMA(close, 20), `a10` = ATR(10)
- `ku` = mid + 2.0 * a10, `kl` = mid - 2.0 * a10   (Keltner bands)
- `e` = EMA(close, 200), `s` = SMA(close, 1200)  (about the daily 200-day average)
- `a` = ATR(14)  (Wilder / RMA, as Pine `ta.atr`)
- `rvol` = volume / SMA(volume, 20) of the **previous** candle (Pine `ta.sma(volume, 20)[1]`); volume = base-coin volume
- `roc1` = 100 * (close - close[1]) / close[1]
- `calm` = percentrank(stdev(roc1, 180), 2190) <= 60
  (`stdev` = population standard deviation, Pine `ta.stdev`; `percentrank(x, n)` = % of the **previous** n values that are <= the current value)

## Signals

- `longEntry`  = close > ku AND close[1] <= ku[1] (fresh cross up) AND rvol > 1.5 AND close > e AND calm
- `shortEntry` = close < kl AND close[1] >= kl[1] (fresh cross down) AND rvol > 1.5 AND close < e AND calm AND close < s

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

Indicators `ema`, `sma`, `atr`, `stdev` are in `backtester/engine.py` (Pine-exact: EMA/RMA seeded with an SMA,
population stdev). The engine fills `entry` at the close and `exit(stop=...)` from the next candle.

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


def s76_keltner_volume(bars):
    """S76: Keltner(20, 2xATR10) breakout with 1.5x volume, EMA200 trend, calm volatility; shorts below SMA1200."""
    h, l, c, v = bars["h"], bars["l"], bars["c"], bars["v"]
    mid, a10, e, s, calm = ema(c, 20), atr(h, l, c, 10), ema(c, 200), sma(c, 1200), _calm(c)
    ku = [None if None in (m, x) else m + 2 * x for m, x in zip(mid, a10)]
    kl = [None if None in (m, x) else m - 2 * x for m, x in zip(mid, a10)]
    vs = sma(v, 20)
    rvol = [None if i < 1 or vs[i - 1] in (None, 0) else v[i] / vs[i - 1] for i in range(len(c))]
    ok = lambda i: i > 0 and None not in (ku[i], ku[i - 1], e[i], rvol[i]) and rvol[i] > 1.5 and calm[i]
    return _regime_breakout(bars, lambda i: ok(i) and c[i] > ku[i] and c[i - 1] <= ku[i - 1] and c[i] > e[i],
                            lambda i: ok(i) and c[i] < kl[i] and c[i - 1] >= kl[i - 1] and c[i] < e[i]
                            and s[i] is not None and c[i] < s[i])
```

## Pine v6 source (authoritative)

```pine
//@version=6
// S76: Keltner breakout + volume confirmation + regime layer. BTCUSD 4h.
// Keltner: mid = EMA(close, 20), upper/lower = mid +/- 2.0 * ATR(10).
// Long : close crosses above the upper band, volume > 1.5 x SMA(volume, 20) of the prior bars, close > EMA200,
//        30-day realized vol (stdev of 4h % returns, 180 bars) <= 60th percentile of the trailing 2190 bars (calm regime).
// Short: close crosses below the lower band, same volume rule, close < EMA200, calm, close < SMA(1200) (~daily SMA200).
// Initial stop 2*ATR(14), chandelier trail 4*ATR(14). Risk 1% of equity per trade.
strategy("S76 Keltner + Volume + Regime 4h", overlay=true, pyramiding=1, process_orders_on_close=true, commission_type=strategy.commission.percent, commission_value=0.05, initial_capital=10000, default_qty_type=strategy.percent_of_equity, default_qty_value=100, margin_long=100, margin_short=100)

riskPct = input.float(1.0, "Risk %")
kMult = input.float(2.0, "Keltner ATR multiple")
rvMin = input.float(1.5, "Min relative volume")
maxPct = input.float(60, "Max vol percentile")
mid = ta.ema(close, 20)
a10 = ta.atr(10)
ku = mid + kMult * a10
kl = mid - kMult * a10
e = ta.ema(close, 200)
s = ta.sma(close, 1200)
a = ta.atr(14)
rvol = volume / ta.sma(volume, 20)[1]
calm = ta.percentrank(ta.stdev(ta.roc(close, 1), 180), 2190) <= maxPct
longEntry = close > ku and close[1] <= ku[1] and rvol > rvMin and close > e and calm
shortEntry = close < kl and close[1] >= kl[1] and rvol > rvMin and close < e and calm and close < s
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
