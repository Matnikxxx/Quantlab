"""Free backtester: python run.py --strategies all --coins BTC,ETH,SOL,XRP --from 2023-01-01 [--to 2026-12-12]
   [--window Nov=2026-11-01:2026-12-01 ...]. Data: OKX USDT perpetuals, 4h. Results are research, not advice."""
import argparse
import os
import time

from data import candles, ms
from engine import Engine, stats, window_return
from strategies import STRATEGIES

DAY = 86400000


def backtest(name, coin, start, end=None, warmup=300):
    """warmup: candles before `start` used only to warm up indicators. 300 matched trader.dev best
    (mean gap 6% on 20 strategy/coin pairs); use more for strategies with very long lookbacks."""
    bars = candles(coin)
    hi = ms(end) + DAY if end else 1 << 62
    warmup = max(warmup, getattr(STRATEGIES[name], "warmup", 0))
    first = next(k for k, t in enumerate(bars["t"]) if t >= ms(start))
    keep = [k for k, t in enumerate(bars["t"]) if k >= first - warmup and t < hi]
    bars = {key: [col[k] for k in keep] for key, col in bars.items()}
    eng = Engine(bars, trade_from=ms(start)).run(STRATEGIES[name](bars))
    return eng, stats(eng, ms(start))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategies", default="all")
    ap.add_argument("--coins", default="BTC,ETH,SOL,XRP")
    ap.add_argument("--from", dest="start", default="2023-01-01")
    ap.add_argument("--to", dest="end")
    ap.add_argument("--warmup", type=int, default=300, help="warm-up candles before --from")
    ap.add_argument("--window", action="append", default=[], help="NAME=YYYY-MM-DD:YYYY-MM-DD (trades that closed in it)")
    a = ap.parse_args()
    names = list(STRATEGIES) if a.strategies == "all" else a.strategies.split(",")
    unknown = [n for n in names if n not in STRATEGIES]
    if unknown:
        raise SystemExit(f"unknown strategies {unknown}; choose from {list(STRATEGIES)}")
    wins = [(w.split("=")[0], *map(ms, w.split("=")[1].split(":"))) for w in a.window]
    head = "| Strategy | Coin | Return | Trades | Win rate | Max drawdown | Open now |" + "".join(f" {w[0]} |" for w in wins)
    lines = [f"Backtest {a.start} to {a.end or 'today'} (OKX 4h, 0.05% fee per side, 100% equity, no slippage, no funding)", "",
             head, "|" + "---|" * (head.count("|") - 1)]
    for n in names:
        for coin in a.coins.split(","):
            eng, s = backtest(n, coin, a.start, a.end, a.warmup)
            cells = [f"{r:+.1f}% ({k} trades, {w} wins)" for r, k, w in (window_return(eng.trades, x, y) for _, x, y in wins)]
            lines.append(f"| {n} | {coin} | {s['ret']:+.0f}% | {s['n']} | {s['wr']:.0f}% | {s['dd']:.0f}% | "
                         f"{'yes' if s['open'] else 'no'} |" + "".join(f" {x} |" for x in cells))
    out = "\n".join(lines)
    print(out)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(out + "\n")


if __name__ == "__main__":
    t0 = time.time()
    main()
    print(f"\n({time.time() - t0:.0f}s)")
