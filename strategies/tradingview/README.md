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
| hilbert_expansion_regime | BTC | 31% | +39% | 64 | 14% | +9% |
| | ETH | 27% | +34% | 84 | 20% | +9% |
| | SOL | 32% | +33% | 63 | 14% | -6% |
| | XRP | 31% | +26% | 59 | 10% | +9% |
| | XAUUSD (to 2026-05) | 31% | +49% | 39 | 8% | n/a |
| dual_momentum_long | BTC | 27% | +79% | 78 | 23% | +12% |
| | ETH | 30% | +100% | 44 | 16% | +1% |
| | SOL | 29% | +21% | 7 | 8% | +21% |
| | XRP | 29% | +21% | 17 | 13% | +23% |
| | XAUUSD (to 2026-05) | 37% | +30% | 100 | 7% | n/a |
| nnfx_uo_sma | BTC | 29% | +65% | 276 | 33% | +18% |
|  | ETH | 35% | +229% | 226 | 31% | +4% |
|  | SOL | 31% | +545% | 235 | 39% | +15% |
|  | XRP | 25% | +31% | 223 | 52% | +3% |
|  | XAUUSD (to 2026-05) | 31% | +35% | 195 | 16% | n/a |
| faber_mm200 | BTC | 18% | +297% | 114 | 27% | +5% |
|  | ETH | 15% | +205% | 113 | 42% | +13% |
|  | SOL | 18% | +826% | 135 | 56% | -3% |
|  | XRP | 15% | +101% | 144 | 55% | -1% |
|  | XAUUSD (to 2026-05) | 17% | +67% | 93 | 20% | n/a |
| ma_trend_ema100 | BTC | 33% | +319% | 190 | 31% | -2% |
|  | ETH | 25% | +73% | 204 | 43% | +5% |
|  | SOL | 32% | +827% | 209 | 46% | -6% |
|  | XRP | 27% | +158% | 251 | 61% | +7% |
|  | XAUUSD (to 2026-05) | 31% | +28% | 137 | 11% | n/a |
| trx_t8_336 | BTC | 27% | +251% | 41 | 30% | +0% |
|  | ETH | 21% | +168% | 39 | 48% | +6% |
|  | SOL | 20% | +414% | 54 | 58% | +9% |
|  | XRP | 19% | +16% | 53 | 74% | -7% |
|  | XAUUSD (to 2026-05) | 30% | +96% | 20 | 17% | n/a |
| s77_donchian_vr | BTC | 39% | +103% | 61 | 8% | +28% |
|  | ETH | 50% | +85% | 44 | 7% | +39% |
|  | SOL | 34% | +52% | 79 | 10% | +18% |
|  | XRP | 33% | +28% | 95 | 17% | +22% |
| s76_keltner_volume | BTC | 41% | +119% | 64 | 8% | +28% |
|  | ETH | 38% | +49% | 64 | 11% | +17% |
|  | SOL | 36% | +48% | 73 | 8% | +7% |
|  | XRP | 29% | +33% | 73 | 15% | +23% |
| s72_keltner_adx | BTC | 39% | +43% | 71 | 8% | +11% |
|  | ETH | 36% | +39% | 72 | 9% | +11% |
|  | SOL | 37% | +22% | 62 | 11% | +12% |
|  | XRP | 33% | +16% | 69 | 13% | +20% |
| s78_bollinger_regime | BTC | 39% | +108% | 75 | 12% | +10% |
|  | ETH | 39% | +78% | 76 | 9% | +24% |
|  | SOL | 37% | +61% | 78 | 11% | +12% |
|  | XRP | 37% | +26% | 94 | 13% | +23% |

Buy and hold over the same period: BTC +182%, ETH +21%, SOL +481%, XRP +130%; last 12 months -49% to -62%.

Caveats: consensus_momentum_v6 was designed on BTC 4h over the same years (BTC result is in-sample).
lowvol_trend uses hourly-bar lengths; on 4h the lengths were divided by 4 (EMA 150, ATR 6, SMA 180).
consensus_momentum_v6 and lowvol_trend lose on 15m and on forex. bb_breakout_rsi2_fade was designed on BTC 4h
(BTC result is in-sample); on 1h it is mixed (-15% to +54%); its short side has no stop loss.
hilbert_expansion_regime was designed on ETH 1h (ETH 1h result +454% is in-sample; 1h is mixed elsewhere).
dual_momentum_long was designed on BTC 2h; SOL and XRP have very few trades, so their numbers mean little.
Both have smaller returns but much smaller drawdowns (7-23%) than the first three.
nnfx_uo_sma was tuned on ETH 4h (ETH result is in-sample); the only one in batch 5 positive on all 4 coins over
the last 12 months. faber_mm200 (price vs 200-bar average) was designed on BTC 4h (BTC result is in-sample).
Both are long-only in practice and made no trades from mid-October to 2026-12-15 (falling market).
ma_trend_ema100 (batch 6, designed on BTC 4h, BTC in-sample): WARNING, its Pine has a hardcoded cutoff
(closeTs = 2025-02-13) that closes every position one candle after entry from that date on. Its results after
Feb 2025, including the small last-12-month drawdowns, are not real trend trades. All of its profit is from
before the cutoff. backtester/ has a version without the cutoff (ma_trend_ema100_nocutoff).
trx_t8_336 was designed on BTC 1h (BTC in-sample); XRP is weak (+16%, 74% drawdown). Both are long-only and
nearly idle from 2026-11-01 to 2026-12-16 (MA Trend: one small loss per coin; TRX: no trades).
s77_donchian_vr and s76_keltner_volume (batch 7) trade long AND short and risk 1% of equity per trade. Their rows come
from the free backtester (backtester/, OKX 4h, 2023-01-01 to 2026-12-16), not trader.dev. Both made money on the long
and the short side on all 4 coins and stayed positive in the Oct-Dec 2026 downtrend. Designed on BTC 4h (in-sample).
s72_keltner_adx and s78_bollinger_regime (batch 8) are the same family: long AND short, 1% risk, free-backtester rows
(OKX 4h, 2023-01-01 to 2026-12-18). Both made money on the long and the short side on all 4 coins. S72 has the most
balanced sides (shorts +5% to +15%) but small returns; S78's shorts are near break-even on SOL (+1.2%) and XRP (+0.3%).
Both designed on BTC 4h (in-sample). Hand-off files: s72_keltner_adx_forward_test.md, s78_bollinger_regime_forward_test.md.
