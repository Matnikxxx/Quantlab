# Strategy #1: Bollinger Breakout + RSI(2) Rally Fade, for a Bybit demo forward test

Hand-off file. Give it to the session that builds the Bybit bot. **Paper trading only**: use Bybit Demo
Trading or Testnet, with demo/testnet API keys. Never mainnet keys, never real money.

This is the full strategy (long and short), exactly as backtested. The backtests used Bybit USDT linear
perpetual data, so the forward test runs on the same market.

## Backtest results (trader.dev, Bybit perpetuals, 4h, 0.05% fee per side, no slippage, no funding)

| Coin | 2023-01 to 2026-12: return | win rate | trades | max drawdown | 2026 (Jan to Dec 12) | Nov 2026 |
|---|---|---|---|---|---|---|
| BTCUSDT | +294% | 57% | 258 | 25% | +36.4% (58 trades, 60% win) | +4.7% |
| ETHUSDT | +139% | 53% | 298 | 28% | +12.6% (65 trades, 49% win) | +1.9% |
| SOLUSDT | +216% | 53% | 302 | 29% | +20.0% (66 trades, 56% win) | +4.7% |
| XRPUSDT | +51% | 52% | 316 | 44% | +48.9% (67 trades, 61% win) | +4.4% |

Designed by its author on BTC 4h over these years, so BTC results are in-sample. Backtests do not
guarantee future results; that is the point of the forward test.

## Market and candles

- Bybit USDT linear perpetuals: `BTCUSDT`, `ETHUSDT`, `SOLUSDT`, `XRPUSDT` (category `linear`).
- 4-hour candles (kline interval `240`), UTC-aligned. Use only completed candles.
- Run once per coin, right after each 4h candle closes. One position per coin, 1x leverage.
- Need at least 300 completed candles before trading (about 50 days).

## Indicators (on close prices)

- `basis` = SMA(close, 20)
- `upper` = basis + 2.0 * stdev(close, 20)   (population stdev, as Pine `ta.stdev`)
- `ema100` = EMA(close, 100)
- `sma300` = SMA(close, 300)
- `sma200` = SMA(close, 200)
- `sma10` = SMA(close, 10)
- `rsi2` = RSI(close, 2), Wilder smoothing (as Pine `ta.rsi`)

Signals:
- `long_signal` = `close > upper` AND `close > ema100` AND `close > sma300`
- `short_signal` = `close < sma200` AND `rsi2 > 90`

## Rules (evaluate in this order at each candle close, using the position held before this candle's orders)

1. **Long exit.** If long and `close < basis`:
   - if `short_signal`: do nothing here (step 5 reverses the long into a short);
   - otherwise: close the long at market.
2. **Long stop ratchet.** If long and `close >= basis`: if `close > upper`, set `stop = max(stop, close * 0.97)`.
   Keep a resting stop at `stop` (stop-market). The stop never moves down.
3. **Short exit.** If short and `close < sma10` and not `long_signal`: close the short at market.
4. **Long entry (has priority).** If `long_signal` and not long (flat or short): buy at market with 100%
   of equity (this also closes any short). Set `stop = close * 0.97` as a stop-market order.
5. **Short entry.** Else, if `short_signal` and not `long_signal`, and (flat, or long with `close < basis`):
   sell short at market with **half** of equity (`qty = 0.5 * equity / close`). This closes any long
   first. **The short has no stop loss** and exits only by rule 3 or a reversal in rule 4.

Notes on order of events:
- A short closed in rule 3 is not re-entered on the same candle.
- If already short and `short_signal` fires again, stay short (no add).

## Python reference (signal logic only)

```python
import pandas as pd

def rma(s, n):
    return s.ewm(alpha=1 / n, adjust=False).mean()

def indicators(df: pd.DataFrame) -> pd.DataFrame:
    """df: completed 4h candles with a 'close' column, oldest first."""
    c = df["close"]
    o = pd.DataFrame(index=df.index)
    o["basis"] = c.rolling(20).mean()
    o["upper"] = o["basis"] + 2.0 * c.rolling(20).std(ddof=0)
    o["ema100"] = c.ewm(span=100, adjust=False).mean()
    o["sma300"] = c.rolling(300).mean()
    o["sma200"] = c.rolling(200).mean()
    o["sma10"] = c.rolling(10).mean()
    d = c.diff()
    rs = rma(d.clip(lower=0), 2) / rma((-d).clip(lower=0), 2)
    o["rsi2"] = 100 - 100 / (1 + rs)
    o["long_signal"] = (c > o["upper"]) & (c > o["ema100"]) & (c > o["sma300"])
    o["short_signal"] = (c < o["sma200"]) & (o["rsi2"] > 90)
    return o

def decide(row, close, pos, stop):
    """pos: 'long', 'short' or None (held before this candle). Returns (actions, new_stop).
    actions: list of 'close_long', 'close_short', 'open_long', 'open_short_half'."""
    acts = []
    long_exit_now = pos == "long" and close < row.basis
    if long_exit_now and not row.short_signal:
        acts.append("close_long")
    elif pos == "long" and not long_exit_now and close > row.upper:
        stop = max(stop, close * 0.97)
    if pos == "short" and close < row.sma10 and not row.long_signal:
        acts.append("close_short")
    if row.long_signal and pos != "long":
        acts.append("open_long")          # closes a short first if one is open
        stop = close * 0.97
    elif row.short_signal and not row.long_signal and (pos is None or long_exit_now):
        acts.append("open_short_half")    # closes a long first if one is open
    return acts, stop
```

Pine's RSI and EMA seed slightly differently from pandas. Expect tiny differences in the first candles
only; with 300+ candles of history they match closely.

## Bybit notes (check against Bybit's current API v5 docs)

- Demo Trading and Testnet have separate API hosts and keys from mainnet. Keep the host configurable and
  refuse to start if it points at mainnet.
- Candles: `GET /v5/market/kline` with `category=linear`, `interval=240`. Drop the newest candle if it is
  still open.
- Set leverage to 1 per symbol. Use one-way position mode.
- The long stop can be the position stop-loss (`/v5/position/trading-stop`, `stopLoss`), updated when it
  ratchets up; or a conditional reduce-only stop-market order. Log which one was used.
- Respect each symbol's `qtyStep` and `minOrderQty` from `/v5/market/instruments-info`.
- Fees and funding: the backtest assumed 0.05% per side and no funding. Record real fees and funding
  payments per position, since both reduce results.

## Sizing

Use the backtest sizing (long 100% of equity, short 50%, 1x) to compare like for like. With four coins
the bot needs either a separate demo sub-account per coin or a per-coin equity slice (25% of the account
each). Do not apply 100% of the whole account to every coin at once.

For a later real-risk version, size the long so that hitting the 3% stop loses at most 1% of the account
(about 33% of equity), and add a stop to the short. That variant has not been backtested.

## What to log for each trade

Symbol, side, entry time and price, stop at entry and every stop raise, exit time, exit price, exit reason
(`basis`, `stop`, `sma10`, `reversal`), fees, funding, P&L in $ and %, and the indicator values at entry and
exit. Compare monthly against the backtest table above.

## Original Pine Script (exactly as backtested)

```pine
//@version=6
strategy("BB20-2 breakout long plus RSI2 rally fade short half size 4h", overlay=true, pyramiding=1, process_orders_on_close=true, commission_type=strategy.commission.percent, commission_value=0.05, initial_capital=10000, default_qty_type=strategy.percent_of_equity, default_qty_value=100, margin_long=100, margin_short=100)
basis = ta.sma(close, 20)
up = basis + 2.0 * ta.stdev(close, 20)
e100 = ta.ema(close, 100)
s300 = ta.sma(close, 300)
s200 = ta.sma(close, 200)
s10 = ta.sma(close, 10)
r2 = ta.rsi(close, 2)
warm = bar_index >= 300
le = warm and close > up and close > e100 and close > s300
se = warm and close < s200 and r2 > 90
var float stp = na
longExitNow = strategy.position_size > 0 and close < basis
if longExitNow and not se
    strategy.close("L")
else if strategy.position_size > 0 and not longExitNow
    if close > up
        stp := math.max(stp, close * 0.97)
    strategy.exit("LX", from_entry="L", stop=stp)
if strategy.position_size < 0 and close < s10 and not le
    strategy.close("S")
if le and strategy.position_size <= 0
    stp := close * 0.97
    strategy.entry("L", strategy.long)
    strategy.exit("LX", from_entry="L", stop=stp)
else if se and not le and (strategy.position_size == 0 or longExitNow)
    strategy.entry("S", strategy.short, qty=0.5 * strategy.equity / close)
```

Source: public trader.dev strategy "BB20-2 breakout long plus RSI2 rally fade short half size 4h"
(id 01M4FW97C6B0TJWRZ9G1T1ZK6S). Same code as `strategies/tradingview/bb_breakout_rsi2_fade.pine`.
