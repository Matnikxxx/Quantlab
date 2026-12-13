# Strategy #1: Bollinger Breakout, long-only, for an Alpaca paper forward test

Hand-off file. Give it to the session that builds the Alpaca bot. **Paper trading only**: use Alpaca's
paper endpoint and paper keys. Never live keys, never real money.

## Why long-only

The original strategy also short-sells (RSI(2) rally fade). Alpaca crypto is spot-only and cannot short,
so only the long side is used here. The long side backtested on its own (trader.dev, Bybit perpetual
data, 4h, 0.05% fee per side, no slippage, 100% of equity per trade):

| Coin | 2023-01 to 2026-12: return | win rate | trades | max drawdown | 2026 (Jan to Dec 12): return | trades | win rate |
|---|---|---|---|---|---|---|---|
| BTC | +244% | 41% | 108 | 26% | +21.4% | 21 | 43% |
| ETH | +115% | 35% | 119 | 22% | +8.4% | 26 | 23% |
| SOL | +160% | 42% | 137 | 26% | +19.1% | 21 | 43% |
| XRP | +70% | 31% | 132 | 42% | +37.7% | 18 | 39% |

The strategy was designed on BTC 4h over these years, so BTC results are in-sample. Backtests do not
guarantee future results; that is the point of the forward test.

## Rules (evaluate once, on the close of each completed 4-hour candle)

Candles: 4-hour, UTC-aligned (00:00, 04:00, 08:00, 12:00, 16:00, 20:00). Use only completed candles.

Indicators on close prices:
- `basis` = SMA(close, 20)
- `upper` = basis + 2.0 * stdev(close, 20)   (population stdev, as in Pine `ta.stdev`)
- `ema100` = EMA(close, 100)
- `sma300` = SMA(close, 300)
- Need at least 300 completed candles before trading (about 50 days of 4h history).

Entry (when flat):
- `close > upper` AND `close > ema100` AND `close > sma300`, then buy at market.
- Set `stop = close * 0.97` (3% below the signal close).

While long, at each candle close:
1. If `close < basis`, sell everything at market (exit).
2. Otherwise, if `close > upper`, raise the stop: `stop = max(stop, close * 0.97)`. The stop never moves down.
3. The stop is a resting sell order between candle closes: if price trades at or below `stop`, exit.

One position per coin at a time; no adding to a position.

## Python reference (signal logic only)

```python
import pandas as pd

def signals(df: pd.DataFrame) -> pd.DataFrame:
    """df: completed 4h candles with a 'close' column, oldest first."""
    c = df["close"]
    out = pd.DataFrame(index=df.index)
    out["basis"] = c.rolling(20).mean()
    out["upper"] = out["basis"] + 2.0 * c.rolling(20).std(ddof=0)
    out["ema100"] = c.ewm(span=100, adjust=False).mean()
    out["sma300"] = c.rolling(300).mean()
    out["long_entry"] = (c > out["upper"]) & (c > out["ema100"]) & (c > out["sma300"])
    out["long_exit"] = c < out["basis"]
    return out

def on_candle_close(row, close, position, stop):
    """Returns (action, new_stop). action in {'buy', 'sell', None}."""
    if position:
        if close < row.basis:
            return "sell", None
        if close > row.upper:
            stop = max(stop, close * 0.97)
        return None, stop
    if row.long_entry:
        return "buy", close * 0.97
    return None, None
```

Pine's `ta.ema` seeds with the first value, as `ewm(adjust=False)` does here. Expect tiny differences
in the first candles only.

## Alpaca notes (check against Alpaca's current docs)

- Symbols: `BTC/USD`, `ETH/USD`, `SOL/USD`, `XRP/USD` (spot). Prices differ slightly from the Bybit
  perpetuals the backtest used.
- If 4-hour bars are not offered directly, build them from 1-hour bars, UTC-aligned.
- Alpaca crypto may not support plain stop orders. Use a `stop_limit` order, or have the bot check price
  each minute and sell at market when price is at or below `stop`. Log which one was used.
- Fees: Alpaca's crypto fees are higher than the 0.05% the backtest assumed. Record actual fees per fill.

## Risk sizing (recommended for the forward test)

The backtest put 100% of equity in every trade. For the forward test, size so that hitting the 3% stop
loses at most 1% of the account: `position value = 1% of equity / 3% = about 33% of equity` per coin.
With four coins open at once, total exposure can exceed 100% of equity. Cap it, or trade fewer coins.

## What to log for each trade

Entry time and price, stop at entry, every stop raise, exit time, exit price, exit reason (`basis` or
`stop`), fees, P&L in $ and %, and the candle values (`close`, `basis`, `upper`, `ema100`, `sma300`) at
entry and exit. Compare monthly against the backtest table above.

## Original Pine Script (long-only version used for the numbers above)

```pine
//@version=6
strategy("BB20-2 breakout long only 4h", overlay=true, pyramiding=1, process_orders_on_close=true, commission_type=strategy.commission.percent, commission_value=0.05, initial_capital=10000, default_qty_type=strategy.percent_of_equity, default_qty_value=100, margin_long=100, margin_short=100)
basis = ta.sma(close, 20)
up = basis + 2.0 * ta.stdev(close, 20)
e100 = ta.ema(close, 100)
s300 = ta.sma(close, 300)
warm = bar_index >= 300
le = warm and close > up and close > e100 and close > s300
var float stp = na
longExitNow = strategy.position_size > 0 and close < basis
if longExitNow
    strategy.close("L")
else if strategy.position_size > 0 and not longExitNow
    if close > up
        stp := math.max(stp, close * 0.97)
    strategy.exit("LX", from_entry="L", stop=stp)
if le and strategy.position_size <= 0
    stp := close * 0.97
    strategy.entry("L", strategy.long)
    strategy.exit("LX", from_entry="L", stop=stp)
```

Source: public trader.dev strategy "BB20-2 breakout long plus RSI2 rally fade short half size 4h"
(id 01M4FW97C6B0TJWRZ9G1T1ZK6S), with the short side removed. Full original:
`strategies/tradingview/bb_breakout_rsi2_fade.pine`.
