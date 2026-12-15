# Free backtester

Runs the saved strategies on free OKX 4h candles (USDT perpetuals, public API, no key) with TradingView's
fill rules for these strategies: orders fill at the signal candle's close, 100% of equity per trade,
0.05% fee per side, no leverage, no slippage, no funding. Research only, not financial advice.

## Run it on GitHub (free, no limit on a public repo)

Actions tab, "Free backtest", Run workflow. Pick strategies (or `all`), coins, dates, and optional windows like
`Nov=2026-11-01:2026-12-01 Dec=2026-12-01:2026-12-17`. The results table is in the run's summary.

## Run it locally

    cd backtester
    python run.py --strategies faber_mm200,nnfx_uo_sma --coins BTC,ETH --from 2023-01-01 --window Nov=2026-11-01:2026-12-01
    python -m unittest test_engine

## How close is it to trader.dev?

On 28 strategy/coin pairs (2023-01-01 to 2026-12-12) trade counts match within a few trades and returns are
mostly within about 10%. Most trades have the same entry and exit candle; a few move by one candle because OKX
and Bybit prices differ slightly. Indicators warm up on 300 candles before the start date, which matched
trader.dev best.

## Adding a strategy

Each Pine strategy is ported by hand into `strategies.py` (one function per strategy) and added to `STRATEGIES`.
Check a new port against a trader.dev or TradingView result before trusting it.
