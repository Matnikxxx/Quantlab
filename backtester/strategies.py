"""Python ports of the saved Pine strategies (strategies/tradingview/*.pine). Each `make(bars)` precomputes
indicators and returns `step(eng, i)`, run once per closed bar. Keep each port line-for-line with its Pine."""
from engine import atr, ema, rolling_sum, sma, stdev


def cross_over(a, b, i):
    return i > 0 and None not in (a[i], b[i], a[i - 1], b[i - 1]) and a[i] > b[i] and a[i - 1] <= b[i - 1]


def ema20_50(bars):
    """EMA 20/50 Cross Long: buy fast>slow cross above EMA200, sell on the cross back down."""
    c = bars["c"]
    fast, slow, regime = ema(c, 20), ema(c, 50), ema(c, 200)

    def step(eng, i):
        if cross_over(fast, slow, i) and regime[i] is not None and c[i] > regime[i]:
            eng.entry(1)
        if cross_over(slow, fast, i):
            eng.close()
    return step


def faber_mm200(bars):
    """#7 E2 Faber: long while close > SMA200."""
    c = bars["c"]
    mm = sma(c, 200)

    def step(eng, i):
        if mm[i] is None:
            return
        if c[i] > mm[i] and eng.position == 0:
            eng.entry(1)
        if c[i] < mm[i] and eng.position > 0:
            eng.close()
    return step


def _ma_trend(bars, close_ts):
    c, t = bars["c"], bars["t"]
    e = ema(c, 100)
    st = {"in": False, "prev": False}

    def step(eng, i):
        st["prev"] = st["in"]
        if e[i] is not None and c[i] > e[i]:
            st["in"] = True
        if e[i] is not None and c[i] < e[i]:
            st["in"] = False
        if st["in"] and not st["prev"] and t[i] >= 1585180800000:
            eng.entry(1)
        if not st["in"] and st["prev"]:
            eng.close()
        if close_ts and t[i] >= close_ts:
            eng.close()
    return step


def ma_trend_ema100(bars):
    """#8 as saved: its Pine force-closes every position from 2025-02-13 (closeTs), so it is barely in the market after that."""
    return _ma_trend(bars, 1739404800000)


def ma_trend_ema100_nocutoff(bars):
    """#8 without the 2025-02-13 cutoff: long while close stays above EMA100."""
    return _ma_trend(bars, None)


def trx_t8_336(bars):
    """#9 TRX T_8_336 with its defaults: long while EMA8 > EMA336 (no stop, no shorts, governors off)."""
    c = bars["c"]
    fast, slow = ema(c, 8), ema(c, 336)

    def step(eng, i):
        if None in (fast[i], slow[i]):
            return
        if fast[i] > slow[i] and eng.position <= 0:
            eng.entry(1)
        if fast[i] < slow[i] and eng.position > 0:
            eng.close()
    return step


def nnfx_uo_sma(bars):
    """#6 NNFX UO SMA: Ultimate Oscillator > 55 with SMA10 > SMA200 and close > SMA18; ATR(7)x3 stop."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    pc = [c[0]] + c[:-1]
    bp = [c[i] - min(l[i], pc[i]) for i in range(len(c))]
    trr = [max(h[i], pc[i]) - min(l[i], pc[i]) for i in range(len(c))]
    uo = [None] * len(c)
    sums = [(rolling_sum(bp, n), rolling_sum(trr, n)) for n in (5, 21, 28)]
    for i in range(len(c)):
        parts = []
        for sb, st in sums:
            if sb[i] is None:
                break
            parts.append(sb[i] / st[i] if st[i] > 0 else 0.0)
        if len(parts) == 3:
            uo[i] = 100 * (4 * parts[0] + 2 * parts[1] + parts[2]) / 7
    fast, slow, base, atrv = sma(c, 10), sma(c, 200), sma(c, 18), atr(h, l, c, 7)
    st = {"stop": None}

    def step(eng, i):
        ready = None not in (slow[i], base[i], atrv[i])
        long_entry = ready and uo[i] is not None and uo[i] > 55 and fast[i] > slow[i] and c[i] > base[i]
        long_exit = (uo[i] is not None and uo[i] < 45) or (base[i] is not None and c[i] < base[i])
        if long_entry and eng.position == 0:
            eng.entry(1)
            st["stop"] = c[i] - atrv[i] * 3.0
        if eng.position > 0:
            eng.exit_stop(st["stop"])
            if long_exit:
                eng.close()
    return step


def h008_ema200(bars):
    """H008 Passive EMA200 Long: buy when close crosses above EMA200, sell when it crosses back below."""
    c = bars["c"]
    e = ema(c, 200)

    def step(eng, i):
        if cross_over(c, e, i):
            eng.entry(1)
        if cross_over(e, c, i):
            eng.close()
    return step


def btc_trend_regime(bars):
    """BTC Trend Regime TF Test (barMult=1): long while close > SMA150 unless a Markov model of 30-bar returns
    says bear. Its Pine stops all trading from 2026-10-05 (closeAt), kept here as tested."""
    c, t = bars["c"], bars["t"]
    ma = sma(c, 150)
    r = [None] + [(c[i] - c[i - 1]) / c[i - 1] for i in range(1, len(c))]
    ret_sum = [None] * len(c)
    for i in range(30, len(c)):
        ret_sum[i] = sum(r[i - 29:i + 1])
    sd = [None] * len(c)
    for i in range(30 + 251, len(c)):
        sd[i] = stdev(ret_sum[i - 251:i + 1], 252)[-1]
    cnt = [[0.0] * 3 for _ in range(3)]
    st = {"n": 0.0, "prev_state": -1}

    def step(eng, i):
        thr = 0.05 if sd[i] is None else sd[i]
        state = -1 if ret_sum[i] is None else 0 if ret_sum[i] >= thr else 2 if ret_sum[i] <= -thr else 1
        prev = st["prev_state"]
        st["prev_state"] = state
        if state >= 0 and prev >= 0:
            st["n"] += 1
            cnt[prev][state] += 1
        row = cnt[state if state >= 0 else 2]
        tot = sum(row) + 3
        edge = (row[0] + 1) / tot - (row[2] + 1) / tot
        bear = st["n"] >= 60 and state >= 0 and edge <= -0.05
        in_trade = ma[i] is not None and c[i] > ma[i] and not bear and t[i] < 1791158400000
        if in_trade and eng.position == 0:
            eng.entry(1)
        if not in_trade and eng.position > 0:
            eng.close()
    return step


STRATEGIES = {f.__name__: f for f in (ema20_50, faber_mm200, ma_trend_ema100, ma_trend_ema100_nocutoff, trx_t8_336, nnfx_uo_sma,
                                   h008_ema200, btc_trend_regime)}
