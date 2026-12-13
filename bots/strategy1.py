"""Strategy #1 rules shared by the demo bots: Bollinger(20,2) breakout long + RSI(2) rally-fade short, 4h.
Mirrors strategies/tradingview/bb_breakout_rsi2_fade.pine. Standard library only."""
import math


def sma(xs, n):
    return sum(xs[-n:]) / n


def stdev(xs, n):
    w = xs[-n:]
    m = sum(w) / n
    return math.sqrt(sum((x - m) ** 2 for x in w) / n)  # population, as Pine ta.stdev


def ema(xs, n):
    a, e = 2 / (n + 1), xs[0]
    for x in xs[1:]:
        e = a * x + (1 - a) * e
    return e


def rsi(xs, n):
    """Wilder RSI, as Pine ta.rsi (RMA seeded with the first change)."""
    a = 1 / n
    up = dn = None
    for prev, cur in zip(xs, xs[1:]):
        g, l = max(cur - prev, 0.0), max(prev - cur, 0.0)
        up = g if up is None else a * g + (1 - a) * up
        dn = l if dn is None else a * l + (1 - a) * dn
    if dn == 0:
        return 100.0
    return 100 - 100 / (1 + up / dn)


def indicators(closes):
    """closes: completed 4h closes, oldest first, at least 301 of them."""
    basis = sma(closes, 20)
    return {
        "close": closes[-1],
        "basis": basis,
        "upper": basis + 2.0 * stdev(closes, 20),
        "ema100": ema(closes, 100),
        "sma300": sma(closes, 300),
        "sma200": sma(closes, 200),
        "sma10": sma(closes, 10),
        "rsi2": rsi(closes, 2),
    }


def decide(ind, pos, stop):
    """pos: 'long', 'short' or None (held before this candle). Mirrors the Pine script exactly.
    Returns (actions, new_stop); actions in order from: close_long, close_short, open_long, open_short."""
    c = ind["close"]
    long_sig = c > ind["upper"] and c > ind["ema100"] and c > ind["sma300"]
    short_sig = c < ind["sma200"] and ind["rsi2"] > 90
    acts = []
    long_exit_now = pos == "long" and c < ind["basis"]
    if long_exit_now and not short_sig:
        acts.append("close_long")
        stop = None
    elif pos == "long" and not long_exit_now and c > ind["upper"]:
        stop = max(stop or 0.0, c * 0.97)
    if pos == "short" and c < ind["sma10"] and not long_sig:
        acts.append("close_short")
    if long_sig and pos != "long":
        if pos == "short" and "close_short" not in acts:
            acts.append("close_short")
        acts.append("open_long")
        stop = c * 0.97
    elif short_sig and not long_sig and (pos is None or long_exit_now):
        if long_exit_now:
            acts.append("close_long")
            stop = None
        acts.append("open_short")
    return acts, stop
