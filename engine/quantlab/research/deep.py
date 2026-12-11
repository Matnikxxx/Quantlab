"""Deep top-down research (the "hybrid" category): think in context first, then look for entries.

How it works, per instrument, on IN-SAMPLE data only:

1. Bias mining. A catalogue of context conditions (higher-timeframe bias, location vs the midnight
   open / previous day / Asian range, how much of the average daily range is spent, contraction or
   expansion day, weekday, kill zones, scheduled-news days, volatility regime ...) is searched for
   conjunctions of up to three conditions that predict the direction of the next 1h, 2h or 6h.
   Statistics use ONE observation per day (the first bar the context appears), so days are independent and no future information leaks in. Beam search: all singles -> best singles paired -> best pairs extended to triples. Every tested
   conjunction counts toward Benjamini-Hochberg FDR control. A context is kept only if it is
   significant after FDR, holds the same sign in both halves of the in-sample period, appears on
   enough distinct days and its average move is larger than twice the round-trip trading cost.
2. Entry models. Each kept context (with its direction = the bias) is combined with several ways
   of timing an entry: immediate, pullback, momentum, liquidity sweep + change of character, fair
   value gap retrace, order block retest, midnight-open reclaim, range breakout. Known high-impact
   release windows are excluded for every candidate.
3. Learning from losses. Candidates that pass the in-sample screen have their in-sample losing
   trades examined: if losses concentrate in one identifiable condition (Welch t between the
   trades in that bucket and the rest, Bonferroni-corrected for the ~100 buckets examined, keeping
   >= 60% of trades), a filter excluding it is added and
   the refined strategy is re-tested in-sample. Up to two rounds. The out-of-sample period is never
   looked at here; every refinement counts as an extra trial for the multiple-testing correction.
4. Journal. Every step writes a plain-language journal entry (what was looked at, the evidence,
   the decision) that is stored with the research report.
"""
from __future__ import annotations

import hashlib
import itertools
import math
from statistics import NormalDist

import numpy as np
import pandas as pd

from ..data.resample import trading_day_key
from ..features.pipeline import FORWARD_PREFIX
from ..strategy.spec import _cond_mask, describe_condition, validate_spec
from .validation import benjamini_hochberg

HORIZON = 24
HORIZONS_MIN = (60, 120, 360)  # bias horizons searched: next 1h, 2h, 6h
CONTEXT_DISCRETE = ["td_bias", "td_with_bias", "above_midnight_open", "day_open_dir", "took_pdh_today", "took_pdl_today",
                    "took_asia_high_today", "took_asia_low_today", "news_day", "release_window", "dow", "kz_london",
                    "kz_ny_am", "kz_london_close", "premium", "discount", "ms_trend", "h1_ms_trend", "h4_ms_trend",
                    "d1_ms_trend", "d1_trend", "vol_regime", "trend_regime", "mtf_aligned_bull", "mtf_aligned_bear",
                    "above_pdh", "below_pdl", "d1_dir"]
CONTEXT_CONTINUOUS = ["adr_used", "prev_range_ratio", "mo_dist_atr", "daily_range_pos", "weekly_range_pos", "asia_range_atr",
                      "td_bias_score", "pd_pos", "d1_close_pos", "d1_pd_pos", "h4_dist_ema50_atr", "atr_rank", "ny_minute_of_day"]
FILTER_EXTRA = ["range_atr", "z20", "rsi14", "efficiency48", "body_ratio", "ret12_atr", "h1_rsi14", "h1_z20"]
EXITS = [
    ("a15-2r", {"type": "atr", "mult": 1.5}, [{"r": 2.0, "frac": 1.0}], False),
    ("a1-split", {"type": "atr", "mult": 1.0}, [{"r": 1.0, "frac": 0.5}, {"r": 2.5, "frac": 0.5}], True),
]
NEWS_FILTER = {"f": "news_window", "op": "==", "v": 0, "label": "not inside a known high-impact release window"}


def _c(f, op, v, label=None):
    c = {"f": f, "op": op, "v": v}
    if label:
        c["label"] = label
    return c


ENTRY_MODELS = {
    "immediate": ("enter as soon as the context is in place", lambda d: []),
    "pullback": ("wait for a counter-move of 0.5 ATR over 3 bars, then a candle closing back in the bias direction",
                 lambda d: [_c("ret3_atr", "<" if d > 0 else ">", -0.5 * d), _c("dir", "==", d)]),
    "momentum": ("join a 3-bar thrust in the bias direction that closes near its extreme",
                 lambda d: [_c("ret3_atr", ">" if d > 0 else "<", 0.5 * d),
                            _c("close_pos", ">=" if d > 0 else "<=", 0.6 if d > 0 else 0.4)]),
    "sweep-reclaim": ("liquidity sweep against the bias followed by a change of character with it",
                      lambda d: [_c("sweep_ssl_r12" if d > 0 else "sweep_bsl_r12", "==", 1),
                                 _c("choch_bull_r12" if d > 0 else "choch_bear_r12", "==", 1)]),
    "fvg-retrace": ("first retrace into a fair value gap in the bias direction",
                    lambda d: [_c("fvg_bull_first_touch" if d > 0 else "fvg_bear_first_touch", "==", 1)]),
    "ob-retest": ("retest of the order block behind the latest break of structure",
                  lambda d: [_c("in_ob_bull" if d > 0 else "in_ob_bear", "==", 1)]),
    "mo-reclaim": ("price crosses back over the New York midnight open in the bias direction",
                   lambda d: [_c("mo_cross_up" if d > 0 else "mo_cross_dn", "==", 1)]),
    "breakout": ("close beyond the 20-bar range in the bias direction",
                 lambda d: [_c("breakout_up20" if d > 0 else "breakout_dn20", "==", 1)]),
}


def note(journal: list, stage: str, text: str, **data):
    journal.append({"stage": stage, "text": text, **({"data": data} if data else {})})


def _p(t):
    return math.erfc(abs(t) / math.sqrt(2))


def _catalogue(f: pd.DataFrame, ok: np.ndarray, min_n: int) -> list[dict]:
    conds = []
    for c in CONTEXT_DISCRETE:
        if c not in f:
            continue
        vals = pd.Series(f[c].to_numpy(float)[ok]).value_counts()
        conds += [_c(c, "==", float(v)) for v, n in vals.items() if n >= min_n and v == v and len(vals) > 1]
    for c in CONTEXT_CONTINUOUS:
        if c not in f:
            continue
        x = f[c].to_numpy(float)[ok]
        x = x[~np.isnan(x)]
        if len(x) < 3 * min_n:
            continue
        q = np.unique(np.quantile(x, [0, 1 / 3, 2 / 3, 1]).round(6))
        conds += [_c(c, "between", [float(a), float(b)]) for a, b in zip(q[:-1], q[1:])]
    return conds


def mine_contexts(f_is: pd.DataFrame, session_ok: np.ndarray, cost_atr: float, journal: list, symbol: str,
                  bar_minutes: int = 5, horizons_min=HORIZONS_MIN, beam: int = 25, keep: int = 10, min_days: int = 40,
                  n_null: int = 20, seed: int = 0) -> list[dict]:
    """Directional contexts (conjunctions of <= 3 conditions) that beat a family-wise shuffled null and pass
    stability and cost checks. Searched separately for each horizon (e.g. next 1h, 2h, 6h); the null covers all."""
    # forward move in units of the DAILY ATR: stable through the day, so quiet-session bars do not inflate moves
    unit = f_is["d1_atr"] if "d1_atr" in f_is else f_is["atr"]
    hs = sorted({max(2, m // bar_minutes) for m in horizons_min})
    fwds = {h: ((f_is["close"].shift(-h) - f_is["close"]) / unit).to_numpy(float) for h in hs}
    ok = session_ok & ~np.isnan(fwds[hs[0]])
    days = pd.factorize(trading_day_key(f_is.index).normalize())[0]
    half = f_is.index < f_is.index[ok][len(f_is.index[ok]) // 2] if ok.any() else np.zeros(len(f_is), bool)
    min_n = 200
    cat = _catalogue(f_is, ok, min_n)
    masks = {i: _cond_mask(f_is, c) & ok for i, c in enumerate(cat)}
    masks = {i: m for i, m in masks.items() if m.sum() >= min_n}
    feat = lambda i: cat[i]["f"]

    def first_per_day(m):
        """One observation per day: the FIRST bar where the context holds. Using every bar (or a day average) lets
        the future leak in: how long a context lasts depends on where price goes next."""
        i = np.flatnonzero(m)
        return i[np.r_[True, days[i][1:] != days[i][:-1]]] if len(i) else i

    def search(fvs):
        return [r for h in hs for r in search_h(fvs[h], h)]

    def search_h(fv, h):
        """Beam search over conjunctions for one horizon; returns every tested context with its statistics."""
        base = float(np.nanmean(fv[ok]))
        tested = []

        def stat(key):
            m = np.logical_and.reduce([masks[i] for i in key])
            n = int(m.sum())
            if n < min_n:
                return None
            fi = first_per_day(m)
            y = fv[fi] - base  # excess over the in-sample drift, so a trending sample is not mistaken for an edge
            keep_ = ~np.isnan(y)
            y, fi = y[keep_], fi[keep_]
            nd = len(y)
            if nd < min_days:  # a t-stat over a handful of days is meaningless
                return None
            sd = y.std(ddof=1)
            t = y.mean() / (sd / math.sqrt(nd)) if sd > 0 else 0.0
            h1, h2 = y[half[fi]], y[~half[fi]]
            r = {"idx": key, "h": h, "n": n, "days": int(nd), "mean": float(y.mean()) if nd else 0.0, "t": float(t), "p": _p(t),
                 "stable": bool(len(h1) > 10 and len(h2) > 10 and np.sign(h1.mean()) == np.sign(h2.mean()) == np.sign(y.mean())),
                 "up_rate": float((y > 0).mean()) if nd else 0.0}
            tested.append(r)
            return r

        singles = sorted((r for i in masks if (r := stat((i,)))), key=lambda r: -abs(r["t"]))[:beam]
        seen, pairs = set(), []
        for x, y in itertools.combinations(singles, 2):
            key = tuple(sorted(x["idx"] + y["idx"]))
            if feat(key[0]) != feat(key[1]) and key not in seen:
                seen.add(key)
                if (r := stat(key)):
                    pairs.append(r)
        for p in sorted(pairs, key=lambda r: -abs(r["t"]))[:beam]:
            for x in singles:
                key = tuple(sorted(p["idx"] + x["idx"]))
                if len({feat(i) for i in key}) == 3 and key not in seen:
                    seen.add(key)
                    stat(key)
        return tested

    tested = search(fwds)
    adj = benjamini_hochberg([r["p"] for r in tested])
    for r, a in zip(tested, adj):
        r["p_bh"] = a
    # Family-wise null (wild cluster bootstrap): rerun the WHOLE search, beam selection included, after flipping the
    # sign of every day's excess moves at random. That destroys any real directional link between context and outcome
    # while keeping each day's volatility and within-day dependence. A context must beat the strongest result found
    # in every flipped run.
    rng = np.random.default_rng(seed)
    bases = {h: float(np.nanmean(fwds[h][ok])) for h in hs}
    null_max = []
    for _ in range(n_null):
        flips = rng.choice([-1.0, 1.0], size=days.max() + 1)[days]
        nt = search({h: bases[h] + (fwds[h] - bases[h]) * flips for h in hs})
        null_max.append(max((abs(r["t"]) for r in nt), default=0.0))
    thresh = max(null_max) if null_max else 3.0
    sig = [r for r in tested if abs(r["t"]) > thresh]
    good = [r for r in sig if r["stable"] and abs(r["mean"]) > 2 * cost_atr]
    good.sort(key=lambda r: -abs(r["t"]))
    # drop near-duplicates: a subset/superset of an already kept context with the same sign
    kept = []
    for r in good:
        if any((set(k["idx"]) <= set(r["idx"]) or set(r["idx"]) <= set(k["idx"])) and np.sign(k["mean"]) == np.sign(r["mean"])
               for k in kept):
            continue
        kept.append(r)
        if len(kept) >= keep:
            break
    out = []
    for r in kept:
        conds = [cat[i] for i in r["idx"]]
        out.append({"conds": conds, "direction": 1 if r["mean"] > 0 else -1, "horizon": r["h"], "n": r["n"], "days": r["days"],
                    "mean_atr": round(r["mean"], 4), "t": round(r["t"], 2), "p_bh": float(f"{r['p_bh']:.3g}"),
                    "null_t": round(thresh, 2), "up_rate": round(r["up_rate"], 3),
                    "describe": " AND ".join(describe_condition(c) for c in conds)})
    note(journal, "bias_mining",
         f"{symbol}: tested {len(tested)} context combinations (singles, pairs, triples) for the direction of the next "
         f"{', '.join(f'{h * bar_minutes} min' for h in hs)}, using one observation per day. Repeating the same search {n_null} times on data whose daily "
         f"moves had random signs (where no real pattern can exist), the strongest fake pattern reached |t|={thresh:.2f}; "
         f"{len(sig)} real contexts beat that, {len(good)} of them also held in both halves of the in-sample period, "
         f"on >= {min_days} days, and moved more than 2x the trading cost ({cost_atr:.3f} daily ATR). "
         f"Keeping {len(out)} distinct contexts."
         + (f" Strongest real pattern: {' AND '.join(describe_condition(cat[i]) for i in best['idx'])} over the next "
            f"{best['h'] * bar_minutes} min, |t|={abs(best['t']):.2f}." if (best := max(tested, key=lambda r: abs(r['t']), default=None)) else ""),
         tested=len(tested), null_t=round(thresh, 2), beat_null=len(sig), kept=len(out))
    for o in out:
        note(journal, "bias", f"{symbol}: bias {'LONG' if o['direction'] > 0 else 'SHORT'} when {o['describe']} "
             f"(first appearance each day was followed by {o['mean_atr']:+.3f} ATR over the next {o['horizon'] * bar_minutes} min beyond the normal "
             f"drift, on {o['days']} days, t={o['t']} vs {o['null_t']} needed, moved the right way on "
             f"{(o['up_rate'] if o['direction'] > 0 else 1 - o['up_rate']):.0%} of days).")
    return out


def _sid(symbol, ctx, model, direction, exit_name):
    h = hashlib.sha256(repr(ctx["conds"]).encode()).hexdigest()[:6]
    return f"deep-{symbol.lower()}-{h}-{model}-{'l' if direction > 0 else 's'}-{exit_name}"


def candidates(cfg: dict, symbol: str, contexts: list[dict]) -> list[dict]:
    exec_tf, sess = cfg["research"]["execution_timeframe"], cfg["sessions"]
    out = []
    for ctx in contexts:
        d, h = ctx["direction"], ctx.get("horizon", HORIZON)
        for model, (desc, make) in ENTRY_MODELS.items():
            conds = [dict(c) for c in ctx["conds"]] + make(d)
            if not any(c["f"] == "news_window" for c in conds):
                conds.append(dict(NEWS_FILTER))
            for ename, stop, targets, be in EXITS:
                hyp = (f"Top-down bias on {symbol}: {ctx['describe']} -> {'long' if d > 0 else 'short'} "
                       f"(in-sample: {ctx['mean_atr']:+.3f} daily ATR over the next {h} bars beyond drift, t={ctx['t']} vs "
                       f"{ctx['null_t']} needed against the sign-flip null). "
                       f"Entry model '{model}': {desc}.")
                out.append(validate_spec({
                    "id": _sid(symbol, ctx, model, d, ename), "name": f"{symbol} {'long' if d > 0 else 'short'} bias + {model} ({ename})",
                    "category": "hybrid", "version": 1, "direction": "long" if d > 0 else "short", "instruments": [symbol],
                    "execution_tf": exec_tf, "timeframes": sorted(set(cfg["timeframes"]) | {exec_tf}), "sessions": sess,
                    "entry": {"type": "market", "conditions": conds}, "stop": stop, "targets": targets,
                    "breakeven_after_tp1": be, "max_hold_bars": h * 2, "invalidation": [],
                    "market_conditions": ctx["describe"], "position_sizing": "fixed fractional: risk% of balance, 1% hard cap",
                    "expected_holding": f"up to {h * 2} x {exec_tf} bars", "required_features": sorted({c['f'] for c in conds}),
                    "explanation": f"Bias from higher-timeframe/day context, entry timed by '{model}'.",
                    "hypothesis": hyp, "evidence": "context mined in-sample; strategy pending out-of-sample validation",
                    "weaknesses": "Context thresholds fitted in-sample; entry model is a fixed rule; may be regime-specific.",
                    "deep": {"context": ctx, "entry_model": model, "refinements": []}}))
    return out


def loss_review(spec: dict, trades: list[dict], f_is: pd.DataFrame, journal: list, min_trades: int = 40) -> dict | None:
    """Find one condition under which in-sample losses concentrate; return the spec with it filtered out."""
    if len(trades) < min_trades:
        return None
    r = np.array([t["realized_r"] for t in trades], float)
    X = f_is.reindex(pd.to_datetime([t["signal_time"] for t in trades], utc=True))
    used = {c["f"] for c in spec["entry"]["conditions"]}
    options, n_tests = [], 0
    for c in CONTEXT_DISCRETE + CONTEXT_CONTINUOUS + FILTER_EXTRA:
        if c in used or c not in X:
            continue
        x = X[c].to_numpy(float)
        if np.isnan(x).mean() > 0.2:
            continue
        if c in CONTEXT_DISCRETE:
            buckets = [(x == v, _c(c, "!=", float(v)), f"{c} == {v:g}") for v in np.unique(x[~np.isnan(x)])]
        else:
            q1, q2 = np.nanquantile(x, [1 / 3, 2 / 3])
            buckets = [(x <= q1, _c(c, ">", round(float(q1), 6)), f"{c} <= {q1:.4g}"),
                       (x >= q2, _c(c, "<", round(float(q2), 6)), f"{c} >= {q2:.4g}")]
        for ex, keep_cond, desc in buckets:
            n_tests += 1
            ex = ex & ~np.isnan(x)
            ne, nk = int(ex.sum()), int((~ex).sum())
            if nk < 0.6 * len(r) or ne < 10 or nk < 30:
                continue
            re_, rk = r[ex], r[~ex]
            se = math.sqrt(re_.var(ddof=1) / ne + rk.var(ddof=1) / nk) if ne > 1 and nk > 1 else 0
            t = (re_.mean() - rk.mean()) / se if se > 0 else 0.0
            if rk.mean() > r.mean():
                options.append((rk.mean() * math.sqrt(nk), keep_cond, desc, ne, float(re_.mean()), nk, float(rk.mean()), t,
                                float((re_ < 0).mean())))
    # ~100 buckets are examined, so a single "t <= -2" would find a cause in random losses: Bonferroni threshold
    need = NormalDist().inv_cdf(1 - 0.05 / max(1, n_tests))
    options = [o for o in options if o[7] <= -need]
    if not options:
        note(journal, "loss_review", f"{spec['id']}: reviewed {len(r)} in-sample trades ({(r < 0).mean():.0%} losers); "
             f"losses are not concentrated in any single condition beyond chance (|t| >= {need:.2f} needed across "
             f"{n_tests} checks), so no filter was added.")
        return None
    _, cond, desc, ne, me, nk, mk, t, lose_rate = max(options, key=lambda o: o[0])
    cond["label"] = f"learned: avoid {desc}"
    new = dict(spec)
    new["entry"] = dict(spec["entry"], conditions=spec["entry"]["conditions"] + [cond])
    new["required_features"] = sorted(set(spec["required_features"]) | {cond["f"]})
    rounds = len(spec.get("deep", {}).get("refinements", [])) + 1
    new["id"] = (spec["id"][:74] + f"-f{rounds}")
    new["name"] = f"{spec['name']} + learned filter {rounds}"
    lesson = (f"{ne} in-sample trades taken when {desc} averaged {me:+.2f}R ({lose_rate:.0%} losers) vs {mk:+.2f}R for the "
              f"other {nk} (Welch t={t:.2f}, beyond the {need:.2f} needed for {n_tests} checks). Added filter: avoid {desc}.")
    new["deep"] = dict(spec.get("deep", {}), parent=spec["id"], refinements=spec.get("deep", {}).get("refinements", []) + [lesson])
    new["weaknesses"] = spec["weaknesses"] + " Filter learned from in-sample losses (extra trial, counted in the multiple-testing correction)."
    note(journal, "loss_review", f"{spec['id']}: {lesson}")
    return validate_spec(new)
