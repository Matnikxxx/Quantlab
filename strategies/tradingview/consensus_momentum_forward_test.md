# Strategy #2: Consensus Momentum v6 (4h), forward-test hand-off

Hand-off file. Give it to the session that builds the forward-test bot. **Paper trading only**: use a demo
or testnet account with demo/testnet API keys. Never mainnet keys, never real money.

Source: public trader.dev strategy "BTC 4h Consensus Momentum ML v6" (id 01M4MCQY1C4ZG37H892C3WVBHM).
The full Pine v6 code is at the end of this file and is the authority: if anything below disagrees with
it, the Pine code wins.

## What it does, in one paragraph

A long-only trend follower with an occasional short. Every 4h candle it scores the market on 24
momentum/trend features, each ranked against its own last 180 days (so the score says "how strong is the
trend compared to the recent past"). It also counts how many of 7 lookback returns (10 to 365 days) are
positive. When the combined signal is strong it holds a long with 100% of equity; when the signal fades
it exits. In a confirmed bear market it may short a bounce (RSI 14 above 60) and buy it back when RSI 14
drops below 40, or after 60 candles. Low win rate (about 25-33%) by design: many small losses, few big
trend wins.

## Backtest results (trader.dev, Bybit USDT perpetuals, 4h, 0.05% fee per side, no slippage, no funding)

| Coin | 2023-01 to 2026-12-12: return | win rate | trades | max drawdown | last 12 months |
|---|---|---|---|---|---|
| BTCUSDT | +452% | 28% | 178 | 27% | +21% |
| ETHUSDT | +225% | 26% | 220 | 35% | +8% |
| SOLUSDT | +534% | 27% | 236 | 51% | +37% |
| XRPUSDT | +305% | 25% | 202 | 49% | -1% |

| Coin | 2026 (Jan 1 to Dec 12): return | trades | win rate | max drawdown | Nov 2026 |
|---|---|---|---|---|---|
| BTCUSDT | +52.5% | 42 | 33% | 8% | +3.5% |
| ETHUSDT | +21.8% | 57 | 32% | 19% | +5.4% |
| SOLUSDT | +70.6% | 53 | 32% | 13% | +9.9% |
| XRPUSDT | +0.3% | 58 | 26% | 23% | +8.7% |

Caveats:
- Designed by its author on BTC 4h over these same years, so the BTC result is in-sample.
- It loses on 15m candles and on forex. Use 4h crypto only.
- Backtests do not guarantee future results; that is the point of the forward test.
- As written it puts 100% of equity in each trade (1x, no leverage) and has **no stop loss**.

## Market and candles

- USDT perpetual futures (the backtest used Bybit linear perps): `BTCUSDT`, `ETHUSDT`, `SOLUSDT`, `XRPUSDT`.
  The strategy shorts, so it needs a venue that allows shorting (perps/futures). A spot-only paper
  account (for example Alpaca crypto) can only run the long side, which was not tested on its own.
- 4-hour candles, UTC-aligned (00:00, 04:00, ... 20:00). Use only **completed** candles.
- Needs open, high, low, close **and volume** (base-asset volume, as the exchange reports it).
- Evaluate right after each 4h candle closes, once per coin. One position per coin, 1x.
- **Long warm-up:** the slowest pieces are a 365-day high (2190 candles) ranked over 180 days
  (1080 candles), so it needs about **3300 completed 4h candles (about 550 days)** before the first
  signal is valid. Exchanges return 1000-1500 candles per request, so page backwards with `endTime`.
  Do not trade while any input is undefined.

## Constants

- `k = 6` (candles per day on 4h). Most lengths below are "days × k".
- `N = 180 * k = 1080` (rank window).
- `lo = 0.40`, `hi = 0.70`, `seuil = 0.50` (entry threshold).
- Long size `levier = 1.0` × equity. Short size `sLev = 1.0` × equity.
- Short: enter when RSI(14) > `sHi = 60`; exit when RSI(14) < `sLo = 40`; max `sMax = 60` candles.

## Indicator definitions (match TradingView Pine v6 exactly)

`x[n]` means the value n candles ago. `hlc3 = (high + low + close) / 3`.

- `sma(x, n)`: simple mean of the last n values.
- `stdev(x, n)`: **population** standard deviation (divide by n), as Pine `ta.stdev`.
- `ema(x, n)`: alpha = 2/(n+1), as Pine `ta.ema`.
- `rma(x, n)`: Wilder smoothing, alpha = 1/n, seeded with the SMA of the first n values (Pine `ta.rma`).
- `rsi(x, n)`: up = rma(max(change, 0), n), down = rma(max(-change, 0), n); rsi = 100 - 100/(1 + up/down)
  (100 if down = 0, 0 if up = 0).
- `roc(x, n)` = 100 × (x - x[n]) / x[n].
- `highest(x, n)` / `lowest(x, n)`: max / min of the last n values, current candle included.
- `cci(src, n)` = (src - sma(src, n)) / (0.015 × mean absolute deviation of src from sma(src, n) over n).
- `supertrend(factor=3.0, atrPeriod=60)`: Pine `ta.supertrend`, ATR = rma(true range, 60). Its direction
  is **-1 in an uptrend** and +1 in a downtrend.
- `obv` = running sum of sign(close - close[1]) × volume (start point does not matter here; only
  differences are used).
- `mfi(src, n)` (Pine `ta.mfi`): pos = sum over n of (volume × src where src rose vs previous, else 0);
  neg = sum over n of (volume × src where src fell, else 0); mfi = 100 - 100/(1 + pos/neg).
- `percentrank(x, n)` (Pine `ta.percentrank`): 100 × (number of the **previous** n values x[1]..x[n] that are
  <= x) / n. The current value is compared against the previous n, not including itself.

## Features (all on the 4h series)

| Name | Formula |
|---|---|
| f1 | cci(hlc3, 20k) |
| s2 | 1 if supertrend direction < 0 (uptrend) else 0 — **not ranked** |
| f3 | (close - lowest(low, 100k)) / (highest(high, 100k) - lowest(low, 100k)) |
| f4 | (close - (sma(close,20k) - 2·stdev(close,20k))) / (4·stdev(close,20k)) |
| f5 | close / sma(close, 20k) - 1 |
| f6 | rsi(close, 14k) |
| f7 | roc(close, 30k) |
| f8 | (ema(close,12k) - ema(close,26k)) / close |
| f9 | close / highest(close, 365k) - 1 |
| f10 | roc(close, 1k) |
| f11 | (close - lowest(low, 55k)) / (highest(high, 55k) - lowest(low, 55k)) |
| f12 | close / sma(close, 50k) - 1 |
| f13 | sma20 / sma20[5k] - 1, where sma20 = sma(close, 20k) |
| f14 | (close - lowest(low, 20k)) / (highest(high, 20k) - lowest(low, 20k)) |
| f15 | (close - lowest(low, 14k)) / (highest(high, 14k) - lowest(low, 14k)) |
| f16 | (obv - obv[20k]) / sum(volume, 20k) |
| f17 | roc(close, 90k) |
| f18 | roc(close, 5k) |
| f19 | close / sma(close, 100k) - 1 |
| f20 | close / sma(close, 10k) - 1 |
| f21 | (count of the last 20k candles where close > close[k]) / (20k) |
| f22 | mfi(hlc3, 14k) |
| f23 | abs(close - close[30k]) / sum(abs(close - close[1]), 30k) |
| f24 | roc(close, 20k) |

(f2 does not exist; s2 takes its place.)

## Signals

```
score = (percentrank(f1,N) + percentrank(f3,N) + ... + percentrank(f24,N)) / 100   # the 23 ranked features
score = (score + s2) / 24                                                          # 0..1

tsm = (count of roc(close, L) > 0 for L in [10k, 20k, 30k, 60k, 90k, 180k, 365k]) / 7   # 0..1

raw = clamp((score - lo) / (hi - lo), 0, 1) * tsm
on  = raw is defined and raw >= seuil          # trend-long signal

sma50d   = sma(close, 50k)                     # 300 candles
sma200d  = sma(close, 200k)                    # 1200 candles
bearReg  = close < sma200d and sma200d < sma200d[20k]
r14      = rsi(close, 14)                      # NOT scaled by k: plain RSI 14 on 4h
shortIn  = bearReg and close < sma50d and r14 > 60
shortOut = r14 < 40
```

## Rules (once per completed candle, per coin)

State kept between candles: current position (flat / long / short), `inShort` (bool), `nb` (int).
"Position" means the position held **before** this candle's orders.

```
if on:
    if position is flat or short:
        go long with qty = floor_to_lot(equity * 1.0 / close)   # a short is closed first (reversal)
    inShort = False
else:
    if position is long:
        close the long                       # no short entry on this same candle
    elif inShort:
        nb += 1
        if shortOut or nb >= 60:
            close the short (buy back)
            inShort = False
    elif position is flat and shortIn:
        go short with qty = floor_to_lot(equity * 1.0 / close)
        inShort = True
        nb = 0
```

Notes:
- **No stop loss and no take profit.** Exits happen only through the rules above.
- While long and `on` stays true, do nothing (no adding).
- A long exit and a short entry never happen on the same candle. A short exit and a long entry only
  happen together through the reversal in the `on` branch.
- `nb` counts candles after the short entry, so a short is closed on the 60th candle at the latest.
- The backtest filled orders at the signal candle's close (`process_orders_on_close=true`). Live, use a
  market order right after the candle closes; expect a small price difference.
- Sizing: the Pine rounds qty down to 0.001; live, round down to the exchange's lot step and skip the
  order if below the minimum quantity or notional. Leverage 1x, one-way position mode.
- Equity: each coin can use its own slice of the account (for example 25% each for 4 coins). The backtest
  was per coin with 100% of that coin's equity.

## How to check the port is right

Before forward testing, run your implementation over history and compare with the Pine strategy on
TradingView (paste the code below onto a BYBIT:BTCUSDT.P 4h chart) or on trader.dev: entry and exit
times should match trade for trade. Common mismatches: sample vs population stdev, RSI seeding,
supertrend direction sign, percentrank including the current bar, and using unscaled lengths.

## Pine v6 source (authoritative)

```pine
//@version=6
strategy("BTC 4h Consensus Momentum ML v6", overlay=false, pyramiding=1,
     process_orders_on_close=true,
     commission_type=strategy.commission.percent, commission_value=0.05,
     initial_capital=10000,
     default_qty_type=strategy.percent_of_equity, default_qty_value=100,
     margin_long=80, margin_short=80)

k        = input.int(6, "Bougies par jour (6 = 4h)")
rankDays = input.int(180, "Fenêtre des rangs (jours)")
lo       = input.float(0.40, "Score : bas de l'échelle")
hi       = input.float(0.70, "Score : haut de l'échelle")
seuil    = input.float(0.50, "Seuil d'entrée tendance")
levier   = input.float(1.0, "Levier tendance (1,0 recommandé)", minval=0.1, maxval=3.0)
shortOn  = input.bool(true, "Shorts de rebond en marché baissier")
sHi      = input.int(60, "Short : RSI 14 au-dessus de")
sLo      = input.int(40, "Short : sortie quand RSI 14 sous")
sMax     = input.int(60, "Short : durée max (bougies)")
sLev     = input.float(1.0, "Short : taille (× capital)", minval=0.1, maxval=3.0)

N = rankDays * k

f1 = ta.cci(hlc3, 20 * k)
[st, stDir] = ta.supertrend(3.0, 10 * k)
s2 = stDir < 0 ? 1.0 : 0.0
f3 = (close - ta.lowest(low, 100 * k)) / (ta.highest(high, 100 * k) - ta.lowest(low, 100 * k))
bbMid = ta.sma(close, 20 * k)
bbSd = ta.stdev(close, 20 * k)
f4 = (close - (bbMid - 2 * bbSd)) / (4 * bbSd)
f5 = close / ta.sma(close, 20 * k) - 1
f6 = ta.rsi(close, 14 * k)
f7 = ta.roc(close, 30 * k)
f8 = (ta.ema(close, 12 * k) - ta.ema(close, 26 * k)) / close
f9 = close / ta.highest(close, 365 * k) - 1
f10 = ta.roc(close, 1 * k)
f11 = (close - ta.lowest(low, 55 * k)) / (ta.highest(high, 55 * k) - ta.lowest(low, 55 * k))
f12 = close / ta.sma(close, 50 * k) - 1
sma20 = ta.sma(close, 20 * k)
f13 = sma20 / sma20[5 * k] - 1
f14 = (close - ta.lowest(low, 20 * k)) / (ta.highest(high, 20 * k) - ta.lowest(low, 20 * k))
f15 = (close - ta.lowest(low, 14 * k)) / (ta.highest(high, 14 * k) - ta.lowest(low, 14 * k))
obv = ta.obv
f16 = (obv - obv[20 * k]) / math.sum(volume, 20 * k)
f17 = ta.roc(close, 90 * k)
f18 = ta.roc(close, 5 * k)
f19 = close / ta.sma(close, 100 * k) - 1
f20 = close / ta.sma(close, 10 * k) - 1
upd = close > close[k] ? 1.0 : 0.0
f21 = math.sum(upd, 20 * k) / (20 * k)
f22 = ta.mfi(hlc3, 14 * k)
f23 = math.abs(close - close[30 * k]) / (math.sum(math.abs(close - close[1]), 30 * k))
f24 = ta.roc(close, 20 * k)

score = (ta.percentrank(f1, N) + ta.percentrank(f3, N) + ta.percentrank(f4, N) + ta.percentrank(f5, N) + ta.percentrank(f6, N) + ta.percentrank(f7, N) + ta.percentrank(f8, N) + ta.percentrank(f9, N) + ta.percentrank(f10, N) + ta.percentrank(f11, N) + ta.percentrank(f12, N) + ta.percentrank(f13, N) + ta.percentrank(f14, N) + ta.percentrank(f15, N) + ta.percentrank(f16, N) + ta.percentrank(f17, N) + ta.percentrank(f18, N) + ta.percentrank(f19, N) + ta.percentrank(f20, N) + ta.percentrank(f21, N) + ta.percentrank(f22, N) + ta.percentrank(f23, N) + ta.percentrank(f24, N)) / 100.0
score := (score + s2) / 24.0

tsm = ((ta.roc(close, 10 * k) > 0 ? 1.0 : 0.0) + (ta.roc(close, 20 * k) > 0 ? 1.0 : 0.0) + (ta.roc(close, 30 * k) > 0 ? 1.0 : 0.0) + (ta.roc(close, 60 * k) > 0 ? 1.0 : 0.0) + (ta.roc(close, 90 * k) > 0 ? 1.0 : 0.0) + (ta.roc(close, 180 * k) > 0 ? 1.0 : 0.0) + (ta.roc(close, 365 * k) > 0 ? 1.0 : 0.0)) / 7.0

raw = math.max(0.0, math.min(1.0, (score - lo) / (hi - lo))) * tsm
on = not na(raw) and raw >= seuil

sma50d = ta.sma(close, 50 * k)
sma200d = ta.sma(close, 200 * k)
bearReg = close < sma200d and sma200d < sma200d[20 * k]
r14 = ta.rsi(close, 14)
shortIn = shortOn and bearReg and close < sma50d and r14 > sHi
shortOut = r14 < sLo

var bool inShort = false
var int nb = 0
pos = strategy.position_size
tq = math.floor(strategy.equity * levier / close * 1000) / 1000
sq = math.floor(strategy.equity * sLev / close * 1000) / 1000

if on
    if pos <= 0 and tq > 0
        strategy.entry("L", strategy.long, qty = tq, comment="Entrée tendance")
    inShort := false
else
    if pos > 0
        strategy.close_all(comment="Sortie tendance")
    else if inShort
        nb += 1
        if shortOut or nb >= sMax
            strategy.close_all(comment="Rachat short")
            inShort := false
    else if pos == 0 and shortIn and sq > 0
        strategy.entry("S", strategy.short, qty = sq, comment="Short rebond")
        inShort := true
        nb := 0

plot(raw, title="Signal tendance", color=color.orange, linewidth=2)
```

Paper research only. Not financial advice.
