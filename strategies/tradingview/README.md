# TradingView / trader.dev strategies

Pine Script v6 strategies that survived our checks on the trader.dev backtester (Bybit USDT perpetuals,
0.05% commission per side, no slippage, 100% of equity per trade, 4h chart, 2023-01-01 to 2026-12-12).
Copied unchanged from public trader.dev strategies. Research only: not validated by the QuantLab engine and
not approved for paper trading. As written they risk the whole account per trade, which breaks QuantLab's
1% risk limit.

| Strategy | Coin | Win rate | Total return | Trades | Max drawdown | Last 12 months |
|---|---|---|---|---|---|---|
| consensus_momentum_v6 | BTC | 28% | +452% | 178 | 27% | +21% |
| | ETH | 26% | +225% | 220 | 35% | +8% |
| | SOL | 27% | +534% | 236 | 51% | +37% |
| | XRP | 25% | +305% | 202 | 49% | -1% |
| lowvol_trend | BTC | 20% | +263% | 88 | 31% | +10% |
| | ETH | 23% | +199% | 90 | 36% | +30% |
| | SOL | 23% | +554% | 95 | 59% | +23% |
| | XRP | 11% | -70% | 123 | 72% | -21% |
| bb_breakout_rsi2_fade | BTC | 57% | +294% | 258 | 25% | +42% |
| | ETH | 53% | +139% | 298 | 28% | +17% |
| | SOL | 53% | +216% | 302 | 29% | +30% |
| | XRP | 52% | +51% | 316 | 44% | +60% |

Buy and hold over the same period: BTC +182%, ETH +21%, SOL +481%, XRP +130%; last 12 months -49% to -62%.

Caveats: consensus_momentum_v6 was designed on BTC 4h over the same years (BTC result is in-sample).
lowvol_trend uses hourly-bar lengths; on 4h the lengths were divided by 4 (EMA 150, ATR 6, SMA 180).
consensus_momentum_v6 and lowvol_trend lose on 15m and on forex. bb_breakout_rsi2_fade was designed on BTC 4h
(BTC result is in-sample); on 1h it is mixed (-15% to +54%); its short side has no stop loss.
