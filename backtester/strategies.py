"""Python ports of the saved Pine strategies (strategies/tradingview/*.pine). Each `make(bars)` precomputes
indicators and returns `step(eng, i)`, run once per closed bar. Keep each port line-for-line with its Pine."""
import bisect
import math

from engine import atr, ema, rma, rolling_sum, sma, stdev, true_range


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


# ---------------- long + short strategies (batch 7). Risk-sized ones risk 1% of equity per trade (capped at 100%).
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


def correlation(x, n):
    """Pine ta.correlation(x, bar_index, n): Pearson correlation of x with time over n bars."""
    out = [None] * len(x)
    tm = (n - 1) / 2
    tv = sum((k - tm) ** 2 for k in range(n))
    for i in range(n - 1, len(x)):
        w = x[i - n + 1:i + 1]
        m = sum(w) / n
        sxy = sum((w[k] - m) * (k - tm) for k in range(n))
        sxx = sum((v - m) ** 2 for v in w)
        out[i] = sxy / math.sqrt(sxx * tv) if sxx > 0 else 0.0
    return out


def risk_qty(eng, c, stop_dist, cap=1.0):
    eq = eng.equity(c)
    return min(eq * 0.01 / stop_dist, eq * cap / c)


def _calm(c):
    roc1 = [None] + [100 * (c[i] - c[i - 1]) / c[i - 1] for i in range(1, len(c))]
    return [v is not None and v <= 60 for v in percentrank(stdev(roc1, 180), 2190)]


def _trail_exits(eng, st, c, a, tr_mult, close_long=False, close_short=False):
    """Shared S22/S27/S29/S17 exit block: ratchet the ATR trail, rest a stop, optional signal close."""
    if eng.position > 0:
        st["tl"] = max(st["tl"], c - a * tr_mult)
        eng.exit(stop=st["tl"], direction=1)
        if close_long:
            eng.close()
    if eng.position < 0:
        st["ts"] = min(st["ts"], c + a * tr_mult)
        eng.exit(stop=st["ts"], direction=-1)
        if close_short:
            eng.close()


def s29_donchian_ensemble(bars):
    """S29: vote of 5 Donchian breakouts (20..320 bars); enter long/short when the vote crosses +-0.6, 1% risk."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    chans = [(prev_extreme(h, n, max), prev_extreme(l, n, min)) for n in (20, 40, 80, 160, 320)]
    a = atr(h, l, c, 14)
    st = {"s": [0.0] * 5, "prev": 0.0, "tl": None, "ts": None}

    def step(eng, i):
        for k, (hi, lo) in enumerate(chans):
            if hi[i] is not None and c[i] > hi[i]:
                st["s"][k] = 1.0
            if lo[i] is not None and c[i] < lo[i]:
                st["s"][k] = -1.0
        score, prev = sum(st["s"]) / 5, st["prev"]
        st["prev"] = score
        if a[i] is None:
            return
        flat = eng.position == 0
        if flat and score >= 0.6 > prev:
            eng.entry(1, risk_qty(eng, c[i], a[i] * 2))
            st["tl"] = c[i] - a[i] * 2
        if flat and score <= -0.6 < prev:
            eng.entry(-1, risk_qty(eng, c[i], a[i] * 2))
            st["ts"] = c[i] + a[i] * 2
        _trail_exits(eng, st, c[i], a[i], 3.5, score < 0.2, score > -0.2)
    return step


def s27_trend_quality(bars):
    """S27: 30-bar breakout only when price is trending cleanly (|correlation with time| > 0.6 over 50 bars)."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    r, hi, lo, a = correlation(c, 50), prev_extreme(h, 30, max), prev_extreme(l, 30, min), atr(h, l, c, 14)
    st = {"tl": None, "ts": None}

    def step(eng, i):
        if None in (r[i], hi[i], a[i]):
            return
        if eng.position == 0 and r[i] > 0.6 and c[i] > hi[i]:
            eng.entry(1, risk_qty(eng, c[i], a[i] * 2))
            st["tl"] = c[i] - a[i] * 2
        if eng.position == 0 and r[i] < -0.6 and c[i] < lo[i]:
            eng.entry(-1, risk_qty(eng, c[i], a[i] * 2))
            st["ts"] = c[i] + a[i] * 2
        _trail_exits(eng, st, c[i], a[i], 3.0)
    return step


def s22_momentum_tstat(bars):
    """S22: 30-bar return in units of its volatility; enter on crossing +-1.5, exit when it flips sign."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    r = [None] + [math.log(c[i] / c[i - 1]) for i in range(1, len(c))]
    sd = stdev(r, 180)
    z = [None if i < 30 or sd[i] is None or sd[i] == 0 else math.log(c[i] / c[i - 30]) / (sd[i] * math.sqrt(30))
         for i in range(len(c))]
    a = atr(h, l, c, 14)
    lvl_up, lvl_dn = [1.5] * len(c), [-1.5] * len(c)
    st = {"tl": None, "ts": None}

    def step(eng, i):
        if a[i] is None or z[i] is None:
            return
        if eng.position == 0 and cross_over(z, lvl_up, i):
            eng.entry(1, risk_qty(eng, c[i], a[i] * 2.5))
            st["tl"] = c[i] - a[i] * 2.5
        if eng.position == 0 and cross_over(lvl_dn, z, i):
            eng.entry(-1, risk_qty(eng, c[i], a[i] * 2.5))
            st["ts"] = c[i] + a[i] * 2.5
        _trail_exits(eng, st, c[i], a[i], 3.5, z[i] < 0, z[i] > 0)
    return step


def s17_macd_trend(bars):
    """S17: MACD/signal cross on the trend side of zero and of EMA200; exit when MACD crosses zero."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    e12, e26 = ema(c, 12), ema(c, 26)
    macd = [None if None in (x, y) else x - y for x, y in zip(e12, e26)]
    sig, e200, a = ema(macd, 9), ema(c, 200), atr(h, l, c, 14)
    st = {"tl": None, "ts": None}

    def step(eng, i):
        if None in (macd[i], sig[i], e200[i], a[i]):
            return
        if eng.position == 0 and cross_over(macd, sig, i) and macd[i] > 0 and c[i] > e200[i]:
            eng.entry(1, risk_qty(eng, c[i], a[i] * 2.5))
            st["tl"] = c[i] - a[i] * 2.5
        if eng.position == 0 and cross_over(sig, macd, i) and macd[i] < 0 and c[i] < e200[i]:
            eng.entry(-1, risk_qty(eng, c[i], a[i] * 2.5))
            st["ts"] = c[i] + a[i] * 2.5
        _trail_exits(eng, st, c[i], a[i], 3.5, macd[i] < 0, macd[i] > 0)
    return step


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


def s77_donchian_vr(bars):
    """S77: Donchian(20) breakout with EMA200 trend, choppy base (variance ratio < 1), calm volatility;
    shorts only below the ~daily SMA200 (SMA1200 on 4h)."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    e, s, calm = ema(c, 200), sma(c, 1200), _calm(c)
    up, dn = prev_extreme(h, 20, max), prev_extreme(l, 20, min)
    r1 = [None] + [math.log(c[i] / c[i - 1]) for i in range(1, len(c))]
    r6 = [None] * 6 + [math.log(c[i] / c[i - 6]) for i in range(6, len(c))]
    s6, s1 = stdev(r6, 360), stdev(r1, 360)
    vr = [None if None in (x, y) or y == 0 else x * x / (6 * y * y) for x, y in zip(s6, s1)]
    ok = lambda i: None not in (e[i], vr[i], up[i]) and vr[i] < 1 and calm[i]
    return _regime_breakout(bars, lambda i: ok(i) and c[i] > up[i] and c[i] > e[i],
                            lambda i: ok(i) and c[i] < dn[i] and c[i] < e[i] and s[i] is not None and c[i] < s[i])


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


def f69_vwap_z(bars):
    """F69: close far (z > 2.5) above/below its 42-bar rolling VWAP -> follow it; 2xATR stop and target, 50% size."""
    h, l, c, v = bars["h"], bars["l"], bars["c"], bars["v"]
    hlc3 = [(x + y + z) / 3 for x, y, z in zip(h, l, c)]
    pv, vv = rolling_sum([p * q for p, q in zip(hlc3, v)], 42), rolling_sum(v, 42)
    resid = [None if p is None or not q else c[i] - p / q for i, (p, q) in enumerate(zip(pv, vv))]
    sd = stdev(resid, 42)
    z = [None if r is None or not s else r / s for r, s in zip(resid, sd)]
    a = atr(h, l, c, 14)

    def step(eng, i):
        if eng.position != 0 or a[i] is None or z[i] is None:
            return
        q = eng.equity(c[i]) * 0.5 / c[i]
        if z[i] > 2.5:
            eng.entry(1, q)
            eng.exit(stop=c[i] - a[i] * 2, limit=c[i] + a[i] * 2, direction=1)
        elif z[i] < -2.5:
            eng.entry(-1, q)
            eng.exit(stop=c[i] + a[i] * 2, limit=c[i] - a[i] * 2, direction=-1)
    return step


def a_disp_displacement(bars):
    """A-DISP: big candle (body > 2xATR) breaking the 30-bar high/low with the EMA200 trend; 100% equity, ATR trail.
    UNVERIFIED: on BTC 2021-2024 this port makes 55 trades vs trader.dev's 91; do not trust its numbers yet."""
    o, h, l, c = bars["o"], bars["h"], bars["l"], bars["c"]
    a, hi, lo, tr = atr(h, l, c, 14), prev_extreme(h, 30, max), prev_extreme(l, 30, min), ema(c, 200)
    st = {"lt": None, "st": None}

    def step(eng, i):
        if None in (a[i], hi[i], tr[i]):
            return
        big = abs(c[i] - o[i]) > a[i] * 2
        if big and c[i] > o[i] and c[i] > hi[i] and c[i] > tr[i] and eng.position <= 0:
            eng.entry(1)
            st["lt"] = c[i] - a[i] * 2
        if big and c[i] < o[i] and c[i] < lo[i] and c[i] < tr[i] and eng.position >= 0:
            eng.entry(-1)
            st["st"] = c[i] + a[i] * 2
        if eng.position > 0:
            n1 = c[i] - a[i] * 3
            st["lt"] = n1 if st["lt"] is None else max(st["lt"], n1)
            eng.exit(stop=st["lt"], direction=1)
        if eng.position < 0:
            n2 = c[i] + a[i] * 3
            st["st"] = n2 if st["st"] is None else min(st["st"], n2)
            eng.exit(stop=st["st"], direction=-1)
    return step


def dmi(h, l, c, n=14):
    """Pine ta.dmi(n, n): (+DI, -DI, ADX), Wilder-smoothed directional movement."""
    tr = [None] + true_range(h, l, c)[1:]          # Pine ta.tr is na on the first bar
    pdm, mdm = [None], [None]
    for i in range(1, len(c)):
        up, dn = h[i] - h[i - 1], l[i - 1] - l[i]
        pdm.append(up if up > dn and up > 0 else 0.0)
        mdm.append(dn if dn > up and dn > 0 else 0.0)
    t, p, m = rma(tr, n), rma(pdm, n), rma(mdm, n)
    dip, dim, dx = [None] * len(c), [None] * len(c), [None] * len(c)
    for i in range(len(c)):
        if None not in (t[i], p[i], m[i]) and t[i] > 0:
            dip[i], dim[i] = 100 * p[i] / t[i], 100 * m[i] / t[i]
            dx[i] = abs(dip[i] - dim[i]) / (dip[i] + dim[i] if dip[i] + dim[i] else 1)
    return dip, dim, [None if v is None else 100 * v for v in rma(dx, n)]


def adx(h, l, c, n=14):
    return dmi(h, l, c, n)[2]


def _bands(mid, w, k):
    up = [None if None in (m, x) else m + k * x for m, x in zip(mid, w)]
    return up, [None if None in (m, x) else m - k * x for m, x in zip(mid, w)]


def _cross_bands(bars, mid, width, k, long_ok, short_ok):
    """Close crosses the upper (long) / lower (short) band, then the _regime_breakout body."""
    c = bars["c"]
    up, dn = _bands(mid, width, k)
    ok = lambda i: i > 0 and None not in (up[i], up[i - 1])
    return _regime_breakout(bars, lambda i: ok(i) and c[i] > up[i] and c[i - 1] <= up[i - 1] and long_ok(i),
                            lambda i: ok(i) and c[i] < dn[i] and c[i - 1] >= dn[i - 1] and short_ok(i))


def _donchian(bars, long_ok, short_ok):
    """Close beyond the prior 20-bar high (long) / low (short), then the _regime_breakout body."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    up, dn = prev_extreme(h, 20, max), prev_extreme(l, 20, min)
    return _regime_breakout(bars, lambda i: up[i] is not None and c[i] > up[i] and long_ok(i),
                            lambda i: dn[i] is not None and c[i] < dn[i] and short_ok(i))


def _trend(c):
    """EMA200 side and the ~daily SMA200 bear filter shared by the regime family."""
    e, s = ema(c, 200), sma(c, 1200)
    above = lambda i: e[i] is not None and c[i] > e[i]
    below = lambda i: e[i] is not None and c[i] < e[i]
    bear = lambda i: s[i] is not None and c[i] < s[i]
    return above, below, bear


def s72_keltner_adx(bars):
    """S72: Keltner(EMA20, 2.5xATR10) cross out of a non-trending market (prior-bar ADX < 30), EMA200 side."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    above, below, _ = _trend(c)
    ax = adx(h, l, c)
    sq = lambda i: ax[i - 1] is not None and ax[i - 1] < 30
    return _cross_bands(bars, ema(c, 20), atr(h, l, c, 10), 2.5, lambda i: sq(i) and above(i), lambda i: sq(i) and below(i))


def s78_bollinger_regime(bars):
    """S78: Bollinger(SMA20, 2.5 stdev) cross, EMA200 side, calm volatility; shorts below SMA1200."""
    c = bars["c"]
    above, below, bear = _trend(c)
    calm = _calm(c)
    return _cross_bands(bars, sma(c, 20), stdev(c, 20), 2.5, lambda i: above(i) and calm[i],
                        lambda i: below(i) and calm[i] and bear(i))


def s70_keltner_regime(bars):
    """S70: Keltner(EMA20, 2.5xATR10) cross, EMA200 side, calm volatility; shorts below SMA1200."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    above, below, bear = _trend(c)
    calm = _calm(c)
    return _cross_bands(bars, ema(c, 20), atr(h, l, c, 10), 2.5, lambda i: above(i) and calm[i],
                        lambda i: below(i) and calm[i] and bear(i))


def s69_donchian_strong_close(bars):
    """S69: Donchian(20) breakout closing in the top (bottom) 25% of the bar, EMA200, calm; shorts below SMA1200."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    above, below, bear = _trend(c)
    calm = _calm(c)
    clv = [(c[i] - l[i]) / (h[i] - l[i]) if h[i] > l[i] else 0.5 for i in range(len(c))]
    return _donchian(bars, lambda i: above(i) and clv[i] >= 0.75 and calm[i],
                     lambda i: below(i) and clv[i] <= 0.25 and calm[i] and bear(i))


def s68_adx_donchian(bars):
    """S68: Donchian(20) breakout out of a range (prior-bar ADX < 25), EMA200, calm; shorts below SMA1200."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    above, below, bear = _trend(c)
    calm, ax = _calm(c), adx(h, l, c)
    sq = lambda i: i > 0 and ax[i - 1] is not None and ax[i - 1] < 25
    return _donchian(bars, lambda i: sq(i) and above(i) and calm[i], lambda i: sq(i) and below(i) and calm[i] and bear(i))


def s67_donchian_vov(bars):
    """S67: Donchian(20) breakout, EMA200, calm, vol-of-vol rank >= 30; shorts below SMA1200."""
    c = bars["c"]
    above, below, bear = _trend(c)
    calm = _calm(c)
    roc1 = [None] + [100 * (c[i] - c[i - 1]) / c[i - 1] for i in range(1, len(c))]
    v = stdev(roc1, 180)
    sv, mv = stdev(v, 180), sma(v, 180)
    vov = [None if None in (x, y) or y == 0 else x / y for x, y in zip(sv, mv)]
    vok = [r is not None and r >= 30 for r in percentrank(vov, 2190)]
    return _donchian(bars, lambda i: above(i) and calm[i] and vok[i], lambda i: below(i) and calm[i] and vok[i] and bear(i))


def s65_liquidity_donchian(bars):
    """S65: Donchian(20) breakout, EMA200, Amihud illiquidity rank <= 70 (liquid market); shorts below SMA1200."""
    c, v = bars["c"], bars["v"]
    above, below, bear = _trend(c)
    il = [None] + [abs(100 * (c[i] - c[i - 1]) / c[i - 1]) / max(c[i] * v[i], 1.0) for i in range(1, len(c))]
    liq = [r is not None and r <= 70 for r in percentrank(sma(il, 180), 2190)]
    return _donchian(bars, lambda i: above(i) and liq[i], lambda i: below(i) and liq[i] and bear(i))


def s46_turtle_skip(bars):
    """S46: Donchian 20 entry / 10 exit with EMA200 side; skips signals for 60 bars after a winning trade.
    2xATR initial stop, then the 10-bar channel trails it; 1% risk per trade."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    up, dn = prev_extreme(h, 20, max), prev_extreme(l, 20, min)
    xl, xh = prev_extreme(l, 10, min), prev_extreme(h, 10, max)
    e, a = ema(c, 200), atr(h, l, c, 14)
    st = {"prev": 0.0, "np_before": 0.0, "win": False, "exit_i": None, "sl": None, "ss": None}

    def step(eng, i):
        pos = eng.position
        net = sum(t["profit"] for t in eng.trades)
        if st["prev"] != 0 and pos == 0:
            st["win"], st["exit_i"] = net > st["np_before"], i
        if pos == 0:
            st["np_before"] = net
        st["prev"] = pos
        if None in (up[i], xl[i], e[i], a[i]):
            return
        recent = st["win"] and st["exit_i"] is not None and i - st["exit_i"] < 60
        q = risk_qty(eng, c[i], 2 * a[i])
        if not recent and pos == 0 and c[i] > up[i] and c[i] > e[i]:
            eng.entry(1, q)
            st["sl"] = c[i] - 2 * a[i]
        if not recent and pos == 0 and c[i] < dn[i] and c[i] < e[i]:
            eng.entry(-1, q)
            st["ss"] = c[i] + 2 * a[i]
        if pos > 0:
            st["sl"] = max(xl[i] if st["sl"] is None else st["sl"], xl[i])
            eng.exit(stop=st["sl"], direction=1)
        if pos < 0:
            st["ss"] = min(xh[i] if st["ss"] is None else st["ss"], xh[i])
            eng.exit(stop=st["ss"], direction=-1)
    return step


def kc(h, l, c, n, k):
    """Pine ta.kc(close, n, k): EMA(close) +/- k * EMA(true range)."""
    mid = ema(c, n)
    up, dn = _bands(mid, ema(true_range(h, l, c), n), k)
    return mid, up, dn


def _crossed(x, y, i, above=True):
    """Pine ta.crossover (above) / ta.crossunder of series x over series y at bar i."""
    if i < 1 or None in (x[i], y[i], x[i - 1], y[i - 1]):
        return False
    return x[i] > y[i] and x[i - 1] <= y[i - 1] if above else x[i] < y[i] and x[i - 1] >= y[i - 1]


def _flat_trail_mid(bars, mid, long_sig, short_sig):
    """S23/S32/S35 body: entries only when flat at 1% risk to a 2xATR stop, trail 3xATR behind the close
    (only tightens), close at market when the close crosses back through the mid line."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    a = atr(h, l, c, 14)
    st = {"tl": None, "ts": None}

    def step(eng, i):
        pos = eng.position
        if a[i] is None or mid[i] is None:
            return
        q = risk_qty(eng, c[i], 2 * a[i])
        if pos == 0 and long_sig(i):
            eng.entry(1, q)
            st["tl"] = c[i] - 2 * a[i]
        if pos == 0 and short_sig(i):
            eng.entry(-1, q)
            st["ts"] = c[i] + 2 * a[i]
        if pos > 0:
            st["tl"] = max(st["tl"], c[i] - 3 * a[i])
            eng.exit(stop=st["tl"], direction=1)
            if c[i] < mid[i]:
                eng.close()
        if pos < 0:
            st["ts"] = min(st["ts"], c[i] + 3 * a[i])
            eng.exit(stop=st["ts"], direction=-1)
            if c[i] > mid[i]:
                eng.close()
    return step


def s23_keltner_adx_rising(bars):
    """S23: Keltner(20, 2) cross with ADX rising (ADX > ADX 3 bars ago) and DI agreeing; exit on trail or mid."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    mid, up, dn = kc(h, l, c, 20, 2.0)
    dp, dm, ax = dmi(h, l, c)
    ok = lambda i: i >= 3 and None not in (ax[i], ax[i - 3]) and ax[i] > ax[i - 3]
    return _flat_trail_mid(bars, mid, lambda i: _crossed(c, up, i) and ok(i) and dp[i] > dm[i],
                           lambda i: _crossed(c, dn, i, False) and ok(i) and dm[i] > dp[i])


def s32_keltner_adx_volume(bars):
    """S32: S23 plus volume > 1.2 x SMA20(volume)."""
    h, l, c, v = bars["h"], bars["l"], bars["c"], bars["v"]
    mid, up, dn = kc(h, l, c, 20, 2.0)
    dp, dm, ax = dmi(h, l, c)
    vs = sma(v, 20)
    ok = lambda i: (i >= 3 and None not in (ax[i], ax[i - 3], vs[i]) and ax[i] > ax[i - 3]
                    and v[i] > vs[i] * 1.2)
    return _flat_trail_mid(bars, mid, lambda i: _crossed(c, up, i) and ok(i) and dp[i] > dm[i],
                           lambda i: _crossed(c, dn, i, False) and ok(i) and dm[i] > dp[i])


def s35_bbw_expansion(bars):
    """S35: Bollinger(20, 2) width was in its bottom 30% (120-bar rank) in the last 10 bars and is now widening
    for 2 bars; close outside the band on the EMA100 side."""
    c = bars["c"]
    mid, sd, e = sma(c, 20), stdev(c, 20), ema(c, 100)
    up, dn = _bands(mid, sd, 2.0)
    bbw = [None if None in (m, x) or m == 0 else 400 * x / m for m, x in zip(mid, sd)]
    rk = percentrank(bbw, 120)
    tight = [i >= 10 and None not in rk[i - 10:i] and min(rk[i - 10:i]) < 30 for i in range(len(c))]
    ok = lambda i: (tight[i] and None not in (bbw[i], bbw[i - 1], bbw[i - 2], e[i])
                    and bbw[i] > bbw[i - 1] > bbw[i - 2])
    return _flat_trail_mid(bars, mid, lambda i: ok(i) and c[i] > up[i] and c[i] > e[i],
                           lambda i: ok(i) and c[i] < dn[i] and c[i] < e[i])


def _donchian_20_10(bars, long_ok, short_ok):
    """S21/S34/S41 body: Donchian 20 entry with EMA200 side, only when flat; 2xATR initial stop, then the
    10-bar channel trails it; 1% risk per trade."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    up, dn = prev_extreme(h, 20, max), prev_extreme(l, 20, min)
    xl, xh = prev_extreme(l, 10, min), prev_extreme(h, 10, max)
    e, a = ema(c, 200), atr(h, l, c, 14)
    st = {"sl": None, "ss": None}

    def step(eng, i):
        pos = eng.position
        if None in (up[i], e[i], a[i]):
            return
        q = risk_qty(eng, c[i], 2 * a[i])
        if pos == 0 and c[i] > up[i] and c[i] > e[i] and long_ok(i):
            eng.entry(1, q)
            st["sl"] = c[i] - 2 * a[i]
        if pos == 0 and c[i] < dn[i] and c[i] < e[i] and short_ok(i):
            eng.entry(-1, q)
            st["ss"] = c[i] + 2 * a[i]
        if pos > 0:
            st["sl"] = max(xl[i] if st["sl"] is None else st["sl"], xl[i])
            eng.exit(stop=st["sl"], direction=1)
        if pos < 0:
            st["ss"] = min(xh[i] if st["ss"] is None else st["ss"], xh[i])
            eng.exit(stop=st["ss"], direction=-1)
    return step


def s21_donchian_weekday(bars):
    """S21: Donchian 20/10 with EMA200; no entries on Saturday or Sunday (UTC, bar open time)."""
    wd = [1 <= (t // 86400000 + 4) % 7 <= 5 for t in bars["t"]]
    return _donchian_20_10(bars, lambda i: wd[i], lambda i: wd[i])


def s34_donchian_volume(bars):
    """S34: Donchian 20/10 with EMA200; volume > 1.2 x SMA20(volume)."""
    v = bars["v"]
    vs = sma(v, 20)
    ok = lambda i: vs[i] is not None and v[i] > vs[i] * 1.2
    return _donchian_20_10(bars, ok, ok)


def s41_donchian_conviction(bars):
    """S41: Donchian 20/10 with EMA200; breakout bar closes in its top (bottom) 25%."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    p = [(c[i] - l[i]) / (h[i] - l[i]) if h[i] > l[i] else 0.5 for i in range(len(c))]
    return _donchian_20_10(bars, lambda i: p[i] > 0.75, lambda i: p[i] < 0.25)


def f155_roc_thrust(bars):
    """F155: ROC(20) crosses above its prior 120-bar high while positive and above EMA200 (long), mirror for
    short; 50% of equity, 2xATR stop and 3xATR target set at entry. Flat-only entries."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    roc = [None] * 20 + [100 * (c[i] - c[i - 20]) / c[i - 20] for i in range(20, len(c))]
    rv = [x for x in roc if x is not None]
    k = len(roc) - len(rv)
    hi = [None] * k + prev_extreme(rv, 120, max)
    lo = [None] * k + prev_extreme(rv, 120, min)
    e, a = ema(c, 200), atr(h, l, c, 14)

    def step(eng, i):
        if eng.position != 0 or None in (a[i], e[i], hi[i]):
            return
        q = eng.equity(c[i]) * 0.5 / c[i]
        if _crossed(roc, hi, i) and roc[i] > 0 and c[i] > e[i]:
            eng.entry(1, q)
            eng.exit(stop=c[i] - 2 * a[i], limit=c[i] + 3 * a[i])
        elif _crossed(roc, lo, i, False) and roc[i] < 0 and c[i] < e[i]:
            eng.entry(-1, q)
            eng.exit(stop=c[i] + 2 * a[i], limit=c[i] - 3 * a[i])
    return step


def s3_c8_keltner_trend(bars):
    """S3 C8: Keltner(20, 2.25) cross with ADX > 20, DI agreeing and EMA300 side; 3xATR trailing stop only
    (behind the close, only tightens); 1% risk to the stop."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    a = atr(h, l, c, 14)
    _, up, dn = kc(h, l, c, 20, 2.25)
    dp, dm, ax = dmi(h, l, c)
    e = ema(c, 300)
    st = {"ls": None, "ss": None}

    def step(eng, i):
        pos = eng.position
        if None in (a[i], ax[i], e[i]):
            return
        d = 3 * a[i]
        q = risk_qty(eng, c[i], d)
        if pos > 0:
            st["ls"] = max(c[i] - d if st["ls"] is None else st["ls"], c[i] - d)
            eng.exit(stop=st["ls"], direction=1)
        if pos < 0:
            st["ss"] = min(c[i] + d if st["ss"] is None else st["ss"], c[i] + d)
            eng.exit(stop=st["ss"], direction=-1)
        if pos == 0 and _crossed(c, up, i) and ax[i] > 20 and dp[i] > dm[i] and c[i] > e[i]:
            st["ls"] = c[i] - d
            eng.entry(1, q)
            eng.exit(stop=st["ls"], direction=1)
        if pos == 0 and _crossed(c, dn, i, False) and ax[i] > 20 and dm[i] > dp[i] and c[i] < e[i]:
            st["ss"] = c[i] + d
            eng.entry(-1, q)
            eng.exit(stop=st["ss"], direction=-1)
    return step


def adx_trend(bars):
    """adx_trend: ADX(10) > 35 with DI agreeing and EMA50 side, flat-only, 100% equity; stop and target
    2 x current ATR(14) from the entry price, re-set every bar."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    a, e = atr(h, l, c, 14), ema(c, 50)
    dp, dm, ax = dmi(h, l, c, 10)

    def step(eng, i):
        pos = eng.position
        if None in (ax[i], e[i]):
            return
        if ax[i] > 35 and dp[i] > dm[i] and c[i] > e[i] and pos == 0:
            eng.entry(1)
        if ax[i] > 35 and dm[i] > dp[i] and c[i] < e[i] and pos == 0:
            eng.entry(-1)
        if pos > 0:
            eng.exit(stop=eng.entry_px - 2 * a[i], limit=eng.entry_px + 2 * a[i], direction=1)
        if pos < 0:
            eng.exit(stop=eng.entry_px + 2 * a[i], limit=eng.entry_px - 2 * a[i], direction=-1)
    return step


def supertrend(h, l, c, factor, n):
    """Pine ta.supertrend(factor, n) direction: -1 = up trend, 1 = down trend."""
    a = atr(h, l, c, n)
    d, ub, lb = [None] * len(c), None, None
    for i in range(len(c)):
        if a[i] is None:
            continue
        hl2 = (h[i] + l[i]) / 2
        up, lo = hl2 + factor * a[i], hl2 - factor * a[i]
        if lb is not None:
            lo = lo if lo > lb or c[i - 1] < lb else lb
            up = up if up < ub or c[i - 1] > ub else ub
        if d[i - 1] is None:
            d[i] = 1
        elif d[i - 1] == 1:                       # previous line was the upper band
            d[i] = -1 if c[i] > up else 1
        else:
            d[i] = 1 if c[i] < lo else -1
        ub, lb = up, lo
    return d


def stf_sl6(bars):
    """STF sl6: Supertrend(7, 3) flips with EMA100 side and MACD histogram growing; flat-only entries;
    exit on the opposite Supertrend direction or a 6 x ATR stop from entry.
    shortcut: the Pine runs without process_orders_on_close (fills at the next open, 2 ticks slippage,
    0.06% fee) and a fixed $22,500 on $15,000 (1.5x); here fills are at the close and size is a fixed
    1.5x of starting capital, not compounding."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    d, e, a = supertrend(h, l, c, 3.0, 7), ema(c, 100), atr(h, l, c, 14)
    f, sl = ema(c, 12), ema(c, 26)
    macd = [None if None in (x, y) else x - y for x, y in zip(f, sl)]
    sig = ema(macd, 9)
    hist = [None if None in (x, y) else x - y for x, y in zip(macd, sig)]

    def step(eng, i):
        pos = eng.position
        if i < 1 or None in (d[i], d[i - 1], e[i], a[i], hist[i], hist[i - 1]):
            return
        q = 1.5 * eng.capital / c[i]
        if d[i] == -1 and d[i - 1] == 1 and c[i] > e[i] and 0 < hist[i] > hist[i - 1] and pos == 0:
            eng.entry(1, q)
        if d[i] == 1 and d[i - 1] == -1 and c[i] < e[i] and 0 > hist[i] < hist[i - 1] and pos == 0:
            eng.entry(-1, q)
        if pos > 0 and d[i] == 1:
            eng.close()
        elif pos < 0 and d[i] == -1:
            eng.close()
        if pos > 0:
            eng.exit(stop=eng.entry_px - 6 * a[i], direction=1)
        if pos < 0:
            eng.exit(stop=eng.entry_px + 6 * a[i], direction=-1)
    return step


def rsch_asym_donchian(bars):
    """RSCH R5-200: long on a 55-bar high, short on a 200-bar low (always in or reversing), 100% equity;
    exit long below the 20-bar low, exit short above the 20-bar high."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    eh, el = prev_extreme(h, 55, max), prev_extreme(l, 200, min)
    xh, xl = prev_extreme(h, 20, max), prev_extreme(l, 20, min)

    def step(eng, i):
        pos = eng.position
        if el[i] is None:
            return
        if pos > 0 and c[i] < xl[i]:
            eng.close()
        if pos < 0 and c[i] > xh[i]:
            eng.close()
        if c[i] > eh[i] and pos <= 0:
            eng.entry(1)                         # the engine closes the short first
        if c[i] < el[i] and pos >= 0:
            eng.entry(-1)
    return step


def bb_long_fade_short(bars):
    """Archive S4: long a close above Bollinger(20, 2) upper band above EMA100 and SMA300 (100% equity,
    3% stop, exit below the mid); short (50% equity, no stop) a 2-bar RSI > 90 rally below SMA200,
    covered when the close drops below SMA10."""
    c = bars["c"]
    mid, sd = sma(c, 20), stdev(c, 20)
    up, _ = _bands(mid, sd, 2.0)
    e100, s300, s200, s10 = ema(c, 100), sma(c, 300), sma(c, 200), sma(c, 10)
    g = [0.0] + [max(c[i] - c[i - 1], 0) for i in range(1, len(c))]
    ls = [0.0] + [max(c[i - 1] - c[i], 0) for i in range(1, len(c))]
    ag, al = rma(g[1:], 2), rma(ls[1:], 2)
    rsi = [None] + [None if x is None else (100 if y == 0 else 100 - 100 / (1 + x / y)) for x, y in zip(ag, al)]
    st = {"stop": None}

    def step(eng, i):
        pos = eng.position
        if None in (up[i], e100[i], s300[i], s200[i], rsi[i]):
            return
        long_in = c[i] > up[i] and c[i] > e100[i] and c[i] > s300[i]
        if long_in and pos <= 0:
            eng.entry(1)                         # closes a short first
            st["stop"] = c[i] * 0.97
        if pos > 0:
            eng.exit(stop=st["stop"], direction=1)
            if c[i] < mid[i]:
                eng.close()
        if pos < 0 and not long_in and c[i] < s10[i]:
            eng.close()
        elif not (pos < 0 and c[i] < s10[i]) and pos == 0 and not long_in and c[i] < s200[i] and rsi[i] > 90:
            eng.entry(-1, eng.equity(c[i]) * 0.5 / c[i])
    return step


def s12_ichimoku(bars):
    """S12 Ichimoku (20/60/120, shift 30): enter when price first gets above (below) the cloud with
    tenkan > kijun and close > close 30 bars ago; exit on the close crossing kijun or a 3xATR trail; 1% risk."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    mid = lambda n: [None if i < n - 1 else (max(h[i - n + 1:i + 1]) + min(l[i - n + 1:i + 1])) / 2 for i in range(len(c))]
    tk, kj, sb = mid(20), mid(60), mid(120)
    sa = [None if None in (x, y) else (x + y) / 2 for x, y in zip(tk, kj)]
    a = atr(h, l, c, 14)
    D = 30

    def side(i):
        if i < D or None in (sa[i - D], sb[i - D], tk[i], kj[i]):
            return 0
        top, bot = max(sa[i - D], sb[i - D]), min(sa[i - D], sb[i - D])
        if c[i] > top and tk[i] > kj[i] and c[i] > c[i - D]:
            return 1
        if c[i] < bot and tk[i] < kj[i] and c[i] < c[i - D]:
            return -1
        return 0
    sd = [side(i) for i in range(len(c))]
    st = {"ls": None, "ss": None}

    def step(eng, i):
        pos = eng.position
        if a[i] is None or kj[i] is None:
            return
        d = 3 * a[i]
        q = risk_qty(eng, c[i], d)
        if pos > 0:
            st["ls"] = max(c[i] - d if st["ls"] is None else st["ls"], c[i] - d)
            eng.close() if c[i] < kj[i] else eng.exit(stop=st["ls"], direction=1)
        if pos < 0:
            st["ss"] = min(c[i] + d if st["ss"] is None else st["ss"], c[i] + d)
            eng.close() if c[i] > kj[i] else eng.exit(stop=st["ss"], direction=-1)
        if pos == 0 and sd[i] == 1 and sd[i - 1] != 1:
            st["ls"] = c[i] - d
            eng.entry(1, q)
            eng.exit(stop=st["ls"], direction=1)
        if pos == 0 and sd[i] == -1 and sd[i - 1] != -1:
            st["ss"] = c[i] + d
            eng.entry(-1, q)
            eng.exit(stop=st["ss"], direction=-1)
    return step


def s16_nr7(bars):
    """S16 Crabel NR7: within 3 bars after the narrowest-range bar of 7, a close beyond its high (low) on
    the EMA200 side; stop at the NR bar's other end (at least 1 ATR), 3xATR trail; 1% risk."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    a, e = atr(h, l, c, 14), ema(c, 200)
    rng = [h[i] - l[i] for i in range(len(c))]
    st = {"nh": None, "nl": None, "nb": None, "tl": None, "ts": None}

    def step(eng, i):
        pos = eng.position
        if i >= 6 and rng[i] == min(rng[i - 6:i + 1]):
            st["nh"], st["nl"], st["nb"] = h[i], l[i], i
        if a[i] is None or e[i] is None:
            return
        valid = st["nb"] is not None and 1 <= i - st["nb"] <= 3
        if pos == 0 and valid and c[i] > st["nh"] and c[i] > e[i]:
            st["tl"] = min(st["nl"], c[i] - a[i])
            eng.entry(1, min(eng.equity(c[i]) * 0.01 / (c[i] - st["tl"]), eng.equity(c[i]) / c[i]))
            st["nb"] = None
        elif pos == 0 and valid and c[i] < st["nl"] and c[i] < e[i]:
            st["ts"] = max(st["nh"], c[i] + a[i])
            eng.entry(-1, min(eng.equity(c[i]) * 0.01 / (st["ts"] - c[i]), eng.equity(c[i]) / c[i]))
            st["nb"] = None
        if pos > 0:
            st["tl"] = max(st["tl"], c[i] - 3 * a[i])
            eng.exit(stop=st["tl"], direction=1)
        if pos < 0:
            st["ts"] = min(st["ts"], c[i] + 3 * a[i])
            eng.exit(stop=st["ts"], direction=-1)
    return step


def _half_size_atr_bracket(bars, long_sig, short_sig, start=30, tp=3.0):
    """F155/F200/F203 body: flat-only, 50% of equity, 2xATR stop and tp x ATR target fixed at entry."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    e, a = ema(c, 200), atr(h, l, c, 14)

    def step(eng, i):
        if eng.position != 0 or i <= start or None in (a[i], e[i]):
            return
        q = eng.equity(c[i]) * 0.5 / c[i]
        if long_sig(i) and c[i] > e[i]:
            eng.entry(1, q)
            eng.exit(stop=c[i] - 2 * a[i], limit=c[i] + tp * a[i])
        elif short_sig(i) and c[i] < e[i]:
            eng.entry(-1, q)
            eng.exit(stop=c[i] + 2 * a[i], limit=c[i] - tp * a[i])
    return step


def f203_pvi(bars):
    """F203: Positive Volume Index crossing its EMA100, on the EMA200 side."""
    c, v = bars["c"], bars["v"]
    pvi = [1000.0]
    for i in range(1, len(c)):
        pvi.append(pvi[-1] * c[i] / c[i - 1] if v[i] > v[i - 1] else pvi[-1])
    ps = ema(pvi, 100)
    return _half_size_atr_bracket(bars, lambda i: i > 120 and _crossed(pvi, ps, i),
                                  lambda i: i > 120 and _crossed(pvi, ps, i, False))


def f200_regression_slope(bars):
    """F200: 50-bar least-squares slope / ATR(14) crossing above +0.1 (long) or below -0.1 (short),
    on the EMA200 side."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    n, a = 50, atr(h, l, c, 14)
    xm, sxx = (n - 1) / 2, sum((k - (n - 1) / 2) ** 2 for k in range(n))
    ns = [None] * len(c)
    for i in range(n - 1, len(c)):
        w = c[i - n + 1:i + 1]
        m = sum(w) / n
        slope = sum((k - xm) * (w[k] - m) for k in range(n)) / sxx
        ns[i] = slope / a[i] if a[i] else 0.0
    hi, lo = [0.1] * len(c), [-0.1] * len(c)
    return _half_size_atr_bracket(bars, lambda i: _crossed(ns, hi, i), lambda i: _crossed(ns, lo, i, False))


def rsi(c, n):
    """Pine ta.rsi: Wilder (RMA) average gain / loss."""
    g = [None] + [max(c[i] - c[i - 1], 0.0) for i in range(1, len(c))]
    d = [None] + [max(c[i - 1] - c[i], 0.0) for i in range(1, len(c))]
    ag, al = rma(g, n), rma(d, n)
    return [None if x is None else (100.0 if y == 0 else 100 - 100 / (1 + x / y)) for x, y in zip(ag, al)]


def wma(x, n):
    out = [None] * len(x)
    wsum = n * (n + 1) / 2
    for i in range(n - 1, len(x)):
        w = x[i - n + 1:i + 1]
        if None not in w:
            out[i] = sum((k + 1) * v for k, v in enumerate(w)) / wsum
    return out


def rsi_70_30_v3(bars):
    """RSI 70/30 momentum v3: RSI(14) crossing up through 70 above a rising EMA200 (EMA > EMA 10 bars ago)
    goes long, mirror for short; 100% equity, reversals; 2.5xATR initial stop, 3xATR ratchet behind the
    close, exit when RSI crosses back through 50."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    r, a, e = rsi(c, 14), atr(h, l, c, 14), ema(c, 200)
    lvl = lambda v: [v] * len(c)
    r70, r30, r50 = lvl(70.0), lvl(30.0), lvl(50.0)
    st = {"lt": None, "stt": None}

    def step(eng, i):
        pos = eng.position
        if i < 251 or None in (r[i], a[i], e[i], e[i - 10]):
            return
        rev = False
        if c[i] > e[i] and e[i] > e[i - 10] and _crossed(r, r70, i) and pos <= 0:
            eng.entry(1)
            st["lt"], st["stt"], rev = c[i] - 2.5 * a[i], None, pos < 0
            eng.exit(stop=st["lt"], direction=1)
        if c[i] < e[i] and e[i] < e[i - 10] and _crossed(r, r30, i, False) and pos >= 0:
            eng.entry(-1)
            st["stt"], st["lt"], rev = c[i] + 2.5 * a[i], None, pos > 0
            eng.exit(stop=st["stt"], direction=-1)
        if pos > 0 and not rev:
            cand = c[i] - 3 * a[i]
            st["lt"] = cand if st["lt"] is None else max(st["lt"], cand)
            eng.exit(stop=st["lt"], direction=1)
            if _crossed(r, r50, i, False):
                eng.close()
        if pos < 0 and not rev:
            cand = c[i] + 3 * a[i]
            st["stt"] = cand if st["stt"] is None else min(st["stt"], cand)
            eng.exit(stop=st["stt"], direction=-1)
            if _crossed(r, r50, i):
                eng.close()
    return step


def f17_adx_regime(bars):
    """F17: always long while ADX(14)'s 250-bar percent rank > 80, short while < 20, flat in between;
    100% equity."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    rk = percentrank(adx(h, l, c), 250)

    def step(eng, i):
        pos = eng.position
        if rk[i] is None:
            return
        if rk[i] > 80 and pos <= 0:
            eng.entry(1)
        elif rk[i] < 20 and pos >= 0:
            eng.entry(-1)
        elif 20 <= rk[i] <= 80 and pos != 0:
            eng.close()
    return step


def asd_deviation(bars):
    """A-SD: close beyond SMA30 +/- 2 stdev30 with stdev rising (vs 5 bars ago) on the EMA200 side; 100%
    equity, reversals; 2xATR initial stop, 3xATR ratchet behind the close."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    m, sd, e, a = sma(c, 30), stdev(c, 30), ema(c, 200), atr(h, l, c, 14)
    st = {"lt": None, "stt": None}

    def step(eng, i):
        pos = eng.position
        if i < 5 or None in (sd[i], sd[i - 5], e[i], a[i]):
            return
        rising = sd[i] > sd[i - 5]
        if c[i] > m[i] + 2 * sd[i] and rising and c[i] > e[i] and pos <= 0:
            eng.entry(1)
            st["lt"] = c[i] - 2 * a[i]
        if c[i] < m[i] - 2 * sd[i] and rising and c[i] < e[i] and pos >= 0:
            eng.entry(-1)
            st["stt"] = c[i] + 2 * a[i]
        if pos > 0:
            n1 = c[i] - 3 * a[i]
            st["lt"] = n1 if st["lt"] is None else max(st["lt"], n1)
            eng.exit(stop=st["lt"], direction=1)
        if pos < 0:
            n2 = c[i] + 3 * a[i]
            st["stt"] = n2 if st["stt"] is None else min(st["stt"], n2)
            eng.exit(stop=st["stt"], direction=-1)
    return step


def s19_cci(bars):
    """S19: CCI(20, hlc3) crossing +100 above EMA200 (long) / -100 below (short), flat only, 1% risk to a
    2.5xATR stop, 3.5xATR trail behind the close; exit when CCI reaches the opposite extreme."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    tp = [(h[i] + l[i] + c[i]) / 3 for i in range(len(c))]
    m = sma(tp, 20)
    cci = [None] * len(c)
    for i in range(19, len(c)):
        md = sum(abs(v - m[i]) for v in tp[i - 19:i + 1]) / 20
        cci[i] = (tp[i] - m[i]) / (0.015 * md) if md else 0.0
    e, a = ema(c, 200), atr(h, l, c, 14)
    p100, m100 = [100.0] * len(c), [-100.0] * len(c)
    st = {"tl": None, "ts": None}

    def step(eng, i):
        pos = eng.position
        if None in (cci[i], e[i], a[i]):
            return
        q = risk_qty(eng, c[i], 2.5 * a[i])
        if pos == 0 and _crossed(cci, p100, i) and c[i] > e[i]:
            eng.entry(1, q)
            st["tl"] = c[i] - 2.5 * a[i]
        if pos == 0 and _crossed(cci, m100, i, False) and c[i] < e[i]:
            eng.entry(-1, q)
            st["ts"] = c[i] + 2.5 * a[i]
        if pos > 0:
            st["tl"] = max(st["tl"], c[i] - 3.5 * a[i])
            eng.exit(stop=st["tl"], direction=1)
            if cci[i] < -100:
                eng.close()
        if pos < 0:
            st["ts"] = min(st["ts"], c[i] + 3.5 * a[i])
            eng.exit(stop=st["ts"], direction=-1)
            if cci[i] > 100:
                eng.close()
    return step


def f191_vfi(bars):
    """F191: Katsanos Volume Flow Indicator (130 bars, cutoff 0.2, volume cap 2.5x); its EMA3 crossing zero on
    the EMA200 side; 50% equity, 2xATR stop, 3xATR target."""
    h, l, c, v = bars["h"], bars["l"], bars["c"], bars["v"]
    n = len(c)
    typ = [(h[i] + l[i] + c[i]) / 3 for i in range(n)]
    inter = [0.0] + [typ[i] / typ[i - 1] - 1 for i in range(1, n)]
    vint = stdev(inter, 30)
    vs = sma(v, 130)
    vave = [0.0] + [vs[i - 1] or 0.0 for i in range(1, n)]
    vcp = [0.0] * n
    for i in range(1, n):
        if vint[i] is None:
            continue
        cut, mf, vc = 0.2 * vint[i] * c[i], typ[i] - typ[i - 1], min(v[i], vave[i] * 2.5)
        vcp[i] = vc if mf > cut else -vc if mf < -cut else 0.0
    vfi = [None] * n
    for i in range(129, n):
        vfi[i] = sum(vcp[i - 129:i + 1]) / vave[i] if vave[i] > 0 else 0.0
    vf = ema(vfi, 3)
    z = [0.0] * n
    return _half_size_atr_bracket(bars, lambda i: i > 160 and _crossed(vf, z, i),
                                  lambda i: i > 160 and _crossed(vf, z, i, False))


def dual_trend_hma(bars):
    """Dual Trend: HMA70 crossing EMA150 reverses into the new direction with 50% of equity; stop 3 x current
    ATR(14) from the entry price."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    w1, w2 = wma(c, 35), wma(c, 70)
    raw = [None if None in (x, y) else 2 * x - y for x, y in zip(w1, w2)]
    k = next(j for j, v in enumerate(raw) if v is not None)
    fast = [None] * k + wma(raw[k:], 8)
    slow, a = ema(c, 150), atr(h, l, c, 14)

    def step(eng, i):
        pos = eng.position
        if a[i] is None:
            return
        q = eng.equity(c[i]) * 0.5 / c[i]
        if _crossed(fast, slow, i):
            eng.entry(1, q)                      # closes a short first
        if _crossed(fast, slow, i, False):
            eng.entry(-1, q)
        if pos > 0:
            eng.exit(stop=eng.entry_px - 3 * a[i], direction=1)
        if pos < 0:
            eng.exit(stop=eng.entry_px + 3 * a[i], direction=-1)
    return step


def opt012_squeeze(bars):
    """OPT-012 SQZ-BO-v2: Bollinger(20, 2) width rank (120 bars) <= 20 in the prior 5 bars, then the first close
    outside the band; flat only, 100% equity; exit only on a 4xATR trail behind the close."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    mid, sd = sma(c, 20), stdev(c, 20)
    up, dn = _bands(mid, sd, 2.0)
    bbw = [None if None in (m, x) or m == 0 else 400 * x / m for m, x in zip(mid, sd)]
    rk = percentrank(bbw, 120)
    a = atr(h, l, c, 14)
    st = {"lt": None, "stt": None}

    def step(eng, i):
        pos = eng.position
        if i < 5 or a[i] is None or None in rk[i - 5:i]:
            return
        sq = min(rk[i - 5:i]) <= 20
        ls = pos == 0 and sq and _crossed(c, up, i)
        ss = pos == 0 and sq and _crossed(c, dn, i, False)
        d = 4 * a[i]
        if ls:
            eng.entry(1)
            st["lt"] = c[i] - d
        if ss:
            eng.entry(-1)
            st["stt"] = c[i] + d
        if pos > 0 or ls:
            st["lt"] = max(c[i] - d if st["lt"] is None else st["lt"], c[i] - d)
            eng.exit(stop=st["lt"], direction=1)
        if pos < 0 or ss:
            st["stt"] = min(c[i] + d if st["stt"] is None else st["stt"], c[i] + d)
            eng.exit(stop=st["stt"], direction=-1)
    return step


def s10a_vote_er(bars):
    """S10a: 4-horizon momentum vote (close vs 90/180/360/504 bars ago) >= 2 (long) or <= -2 (short) with
    20-bar efficiency ratio >= 0.4; flat only, 1% risk to a 2xATR stop (no notional cap), 4xATR chandelier,
    60-bar time stop."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    a = atr(h, l, c, 14)
    sgn = lambda x: (x > 0) - (x < 0)
    st = {"ls": None, "lt": None, "hh": None, "ss": None, "stt": None, "ll": None, "n": 0}

    def step(eng, i):
        pos = eng.position
        if i < 504 or a[i] is None or a[i] <= 0:
            return
        sc = sum(sgn(c[i] - c[i - k]) for k in (90, 180, 360, 504))
        path = sum(abs(c[j] - c[j - 1]) for j in range(i - 19, i + 1))
        er_ok = path > 0 and abs(c[i] - c[i - 20]) / path >= 0.4
        q = eng.equity(c[i]) * 0.01 / (2 * a[i])
        if pos == 0 and sc >= 2 and er_ok:
            eng.entry(1, q)
            st.update(ls=c[i] - 2 * a[i], lt=None, hh=h[i], n=0)
        if pos == 0 and sc <= -2 and er_ok:
            eng.entry(-1, q)
            st.update(ss=c[i] + 2 * a[i], stt=None, ll=l[i], n=0)
        tick = c[i] * 1e-6                       # stands in for syminfo.mintick
        if pos > 0:
            st["n"] += 1
            st["hh"] = max(st["hh"], h[i])
            cand = st["hh"] - 4 * a[i]
            st["lt"] = cand if st["lt"] is None else max(st["lt"], cand)
            eng.exit(stop=min(max(st["ls"], st["lt"]), c[i] - tick), direction=1)
            if st["n"] >= 60:
                eng.close()
        if pos < 0:
            st["n"] += 1
            st["ll"] = min(st["ll"], l[i])
            cand = st["ll"] + 4 * a[i]
            st["stt"] = cand if st["stt"] is None else min(st["stt"], cand)
            eng.exit(stop=max(min(st["ss"], st["stt"]), c[i] + tick), direction=-1)
            if st["n"] >= 60:
                eng.close()
    return step


def f181_vidya(bars):
    """F181: fast VIDYA (alpha 2/11) crossing slow VIDYA (alpha 2/41), both scaled by |CMO(9)| / 100."""
    c = bars["c"]
    n = len(c)
    k = [0.0] * n
    for i in range(9, n):
        up = sum(max(c[j] - c[j - 1], 0) for j in range(i - 8, i + 1))
        dn = sum(max(c[j - 1] - c[j], 0) for j in range(i - 8, i + 1))
        k[i] = abs(100 * (up - dn) / (up + dn)) / 100 if up + dn else 0.0
    vf, vs = [c[0]], [c[0]]
    for i in range(1, n):
        vf.append(2 / 11 * k[i] * c[i] + (1 - 2 / 11 * k[i]) * vf[-1])
        vs.append(2 / 41 * k[i] * c[i] + (1 - 2 / 41 * k[i]) * vs[-1])
    return _half_size_atr_bracket(bars, lambda i: i > 60 and _crossed(vf, vs, i),
                                  lambda i: i > 60 and _crossed(vf, vs, i, False))


def f154_weekly_pivot(bars):
    """F154: close crossing the previous UTC week's floor-pivot R1 (long) / S1 (short), on the EMA200 side."""
    t, h, l, c = bars["t"], bars["h"], bars["l"], bars["c"]
    r1, s1 = [None] * len(c), [None] * len(c)
    wh = wl = ph = pl = pc = None
    for i in range(len(c)):
        wk = (t[i] / 86400000 + 3) // 7
        if i and wk != (t[i - 1] / 86400000 + 3) // 7:
            ph, pl, pc = wh, wl, c[i - 1]
            wh, wl = h[i], l[i]
        else:
            wh = h[i] if wh is None else max(wh, h[i])
            wl = l[i] if wl is None else min(wl, l[i])
        if None not in (ph, pl, pc):
            piv = (ph + pl + pc) / 3
            r1[i], s1[i] = 2 * piv - pl, 2 * piv - ph
    return _half_size_atr_bracket(bars, lambda i: _crossed(c, r1, i), lambda i: _crossed(c, s1, i, False), start=0)


def f138_mcginley(bars):
    """F138: McGinley Dynamic 20 crossing McGinley Dynamic 60, on the EMA200 side."""
    c = bars["c"]
    f, s = [c[0]], [c[0]]
    for i in range(1, len(c)):
        f.append(f[-1] + (c[i] - f[-1]) / (0.6 * 20 * (c[i] / f[-1]) ** 4))
        s.append(s[-1] + (c[i] - s[-1]) / (0.6 * 60 * (c[i] / s[-1]) ** 4))
    return _half_size_atr_bracket(bars, lambda i: _crossed(f, s, i), lambda i: _crossed(f, s, i, False), start=100)


def alma(x, n, offset=0.85, sigma=6):
    """Pine ta.alma: Gaussian-weighted average, weight peak at offset of the window (oldest = 0)."""
    m, sd = offset * (n - 1), n / sigma
    w = [math.exp(-((k - m) ** 2) / (2 * sd * sd)) for k in range(n)]
    tot = sum(w)
    return [None] * (n - 1) + [sum(wk * v for wk, v in zip(w, x[i - n + 1:i + 1])) / tot for i in range(n - 1, len(x))]


def f116_alma(bars):
    """F116: ALMA(20) crossing ALMA(80), on the EMA200 side."""
    c = bars["c"]
    f, s = alma(c, 20), alma(c, 80)
    return _half_size_atr_bracket(bars, lambda i: _crossed(f, s, i), lambda i: _crossed(f, s, i, False), start=0)


def f07a_obv_breakout(bars):
    """F07A: OBV above (below) its prior 50-bar high (low) on a 1.5x volume surge, EMA200 side; 4xATR target."""
    c, v = bars["c"], bars["v"]
    obv = [0.0]
    for i in range(1, len(c)):
        obv.append(obv[-1] + ((c[i] > c[i - 1]) - (c[i] < c[i - 1])) * v[i])
    hi, lo, vs = prev_extreme(obv, 50, max), prev_extreme(obv, 50, min), sma(v, 20)
    surge = lambda i: vs[i] is not None and v[i] > vs[i] * 1.5
    return _half_size_atr_bracket(bars, lambda i: hi[i] is not None and obv[i] > hi[i] and surge(i),
                                  lambda i: lo[i] is not None and obv[i] < lo[i] and surge(i), start=0, tp=4.0)


def vol_expansion_trend(bars):
    """Volatility Expansion: 30-bar breakout on the EMA100 side while ATR(14) is above its prior 30-bar
    average; flat only, 100% equity; 2.5xATR stop then a 3xATR ratchet behind the close."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    a, e = atr(h, l, c, 14), ema(c, 100)
    sa = sma(a, 30)
    top, bot = prev_extreme(h, 30, max), prev_extreme(l, 30, min)
    st = {"sp": None}

    def step(eng, i):
        pos = eng.position
        if i < 1 or None in (sa[i - 1], e[i], top[i]):
            return
        if pos == 0:
            if c[i] > top[i] and c[i] > e[i] and a[i] > sa[i - 1]:
                st["sp"] = c[i] - 2.5 * a[i]
                eng.entry(1)
                eng.exit(stop=st["sp"])
            elif c[i] < bot[i] and c[i] < e[i] and a[i] > sa[i - 1]:
                st["sp"] = c[i] + 2.5 * a[i]
                eng.entry(-1)
                eng.exit(stop=st["sp"])
        elif pos > 0:
            st["sp"] = max(st["sp"], c[i] - 3 * a[i])
            eng.exit(stop=st["sp"])
        else:
            st["sp"] = min(st["sp"], c[i] + 3 * a[i])
            eng.exit(stop=st["sp"])
    return step


def _ema_cross_trail(bars, fast, slow, long_ok, short_ok):
    """E Regime / EMA 20-50 body: EMA cross entries (filtered), exit on the opposite cross or a 3xATR ratchet
    behind the close; 100% equity."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    f, s, a = ema(c, fast), ema(c, slow), atr(h, l, c, 14)
    st = {"lt": None, "stt": None}

    def step(eng, i):
        pos = eng.position
        if a[i] is None:
            return
        up, dn = _crossed(f, s, i), _crossed(f, s, i, False)
        if dn and pos > 0:
            eng.close()
        if up and pos < 0:
            eng.close()
        if up and long_ok(i):
            eng.entry(1)
            st["lt"] = c[i] - 3 * a[i]
        if dn and short_ok(i):
            eng.entry(-1)
            st["stt"] = c[i] + 3 * a[i]
        if pos > 0:
            n1 = c[i] - 3 * a[i]
            st["lt"] = n1 if st["lt"] is None else max(st["lt"], n1)
            eng.exit(stop=st["lt"], direction=1)
        if pos < 0:
            n2 = c[i] + 3 * a[i]
            st["stt"] = n2 if st["stt"] is None else min(st["stt"], n2)
            eng.exit(stop=st["stt"], direction=-1)
    return step


def e_regime_trend(bars):
    """E Regime Trend: EMA21/55 cross with close vs SMA600 regime and ADX(14) > 20."""
    h, l, c = bars["h"], bars["l"], bars["c"]
    r, ax = sma(c, 600), adx(h, l, c)
    ok = lambda i: None not in (r[i], ax[i]) and ax[i] > 20
    return _ema_cross_trail(bars, 21, 55, lambda i: ok(i) and c[i] > r[i], lambda i: ok(i) and c[i] < r[i])


def ema_cross_trail_200(bars):
    """EMA 20/50 cross on the EMA200 side, 3xATR trail, exit on the opposite cross."""
    c = bars["c"]
    e = ema(c, 200)
    return _ema_cross_trail(bars, 20, 50, lambda i: e[i] is not None and c[i] > e[i],
                            lambda i: e[i] is not None and c[i] < e[i])


for _f in (s77_donchian_vr, s76_keltner_volume, s78_bollinger_regime, s70_keltner_regime, s69_donchian_strong_close,
           s68_adx_donchian, s65_liquidity_donchian):
    _f.warmup = 2700                 # SMA1200 and a 2190-bar volatility rank need ~2400 bars of history
s67_donchian_vov.warmup = 2900
s10a_vote_er.warmup = e_regime_trend.warmup = 700            # needs close 504 bars back       # vol-of-vol adds another 180 bars before its 2190-bar rank
LONG_SHORT = [s29_donchian_ensemble, s27_trend_quality, s22_momentum_tstat, s17_macd_trend, s77_donchian_vr,
              s76_keltner_volume, f69_vwap_z, a_disp_displacement, s72_keltner_adx, s78_bollinger_regime,
              s70_keltner_regime, s69_donchian_strong_close, s68_adx_donchian, s67_donchian_vov,
              s65_liquidity_donchian, s46_turtle_skip, s23_keltner_adx_rising, s32_keltner_adx_volume,
              s35_bbw_expansion, s21_donchian_weekday, s34_donchian_volume, s41_donchian_conviction,
              f155_roc_thrust, s3_c8_keltner_trend, adx_trend, stf_sl6, rsch_asym_donchian, bb_long_fade_short,
              s12_ichimoku, s16_nr7, f203_pvi, f200_regression_slope, rsi_70_30_v3, f17_adx_regime, asd_deviation,
              s19_cci, f191_vfi, dual_trend_hma, opt012_squeeze, s10a_vote_er, f181_vidya, f154_weekly_pivot,
              f138_mcginley, f116_alma, f07a_obv_breakout, vol_expansion_trend, e_regime_trend, ema_cross_trail_200]
STRATEGIES.update({f.__name__: f for f in LONG_SHORT})
