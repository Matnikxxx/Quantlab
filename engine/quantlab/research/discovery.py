"""Strategy discovery for the three research categories.

ICT            enumerates reproducible templates built from ICT detectors (sweeps, MSS/CHOCH, FVG,
               order/breaker/mitigation blocks, session levels) x HTF bias x stop/target models.
Independent    mines conditional forward returns of non-ICT features (time-of-day, weekday,
               volatility, momentum/mean-reversion, candle anatomy, multi-timeframe trend) and
               their pairwise combinations on IN-SAMPLE data only, with overlap-adjusted t-stats and
               Benjamini-Hochberg FDR control; survivors become strategy specs.  No rule is hand-coded:
               the conditions come from the data.
Hybrid         combines the best ICT setups with the best independent conditions and MTF alignment.

Also: per-concept ICT event studies, multi-timeframe relationship analysis and k-means candle-shape
clustering (fitted in-sample, evaluated out-of-sample).
"""
from __future__ import annotations

import itertools
import math

import numpy as np
import pandas as pd

from ..features.pipeline import FORWARD_PREFIX
from ..strategy.spec import validate_spec
from .validation import benjamini_hochberg

HORIZON = 12

# continuous features mined by quantile bins (non-ICT)
MINE_CONTINUOUS = ["ret1_atr", "ret3_atr", "ret12_atr", "range_atr", "body_ratio", "upper_wick_ratio", "lower_wick_ratio",
                   "close_pos", "ema_slope_atr", "dist_ema50_atr", "rsi14", "z20", "atr_rank", "compression12",
                   "efficiency48", "h1_ret3_atr", "h1_z20", "h1_rsi14", "h4_dist_ema50_atr", "d1_close_pos", "d1_z20"]
MINE_DISCRETE = ["ny_hour", "dow", "vol_regime", "trend", "h1_trend", "h4_trend", "d1_trend", "mtf_trend_score",
                 "up_streak", "down_streak", "breakout_up20", "breakout_dn20", "trend_regime", "mtf_conflict"]

ICT_EVENTS_BULL = ["sweep_ssl", "sweep_pdl", "sweep_asia_low", "sweep_london_low", "choch_bull", "bos_bull", "mss_bull",
                   "fvg_bull_first_touch", "ifvg_bull_retest", "in_ob_bull", "breaker_bull_retest", "mitig_bull_retest",
                   "displacement_bull", "sweep_or_low", "eq_lows"]
ICT_EVENTS_BEAR = ["sweep_bsl", "sweep_pdh", "sweep_asia_high", "sweep_london_high", "choch_bear", "bos_bear", "mss_bear",
                   "fvg_bear_first_touch", "ifvg_bear_retest", "in_ob_bear", "breaker_bear_retest", "mitig_bear_retest",
                   "displacement_bear", "sweep_or_high", "eq_highs"]


def _t(mean, sd, n, horizon=HORIZON):
    """t-statistic with overlap adjustment: forward windows of `horizon` bars overlap, so the
    effective sample is ~ n / horizon (conservative)."""
    neff = max(1.0, n / horizon)
    return mean / (sd / math.sqrt(neff)) if sd > 0 else 0.0


def _p_two_sided(t):
    return math.erfc(abs(t) / math.sqrt(2))


# --------------------------------------------------------------------------- event studies
def ict_event_study(f: pd.DataFrame, horizon: int = HORIZON) -> list[dict]:
    """Forward return (ATR units) after each ICT event; bullish events expect > 0, bearish < 0."""
    fwd = f[f"{FORWARD_PREFIX}{horizon}"]
    base = fwd.mean()
    out = []
    for ev, sign in [(e, 1) for e in ICT_EVENTS_BULL] + [(e, -1) for e in ICT_EVENTS_BEAR]:
        if ev not in f:
            continue
        x = fwd[f[ev] == 1].dropna()
        if len(x) < 30:
            out.append({"concept": ev, "expected_sign": sign, "events": int(len(x)), "note": "too few events"})
            continue
        t = _t(x.mean() - base, x.std(), len(x), horizon)
        out.append({"concept": ev, "expected_sign": sign, "events": int(len(x)),
                    "events_per_1000_bars": round(1000 * len(x) / len(f), 2),
                    "mean_fwd_atr": round(float(x.mean()), 4), "baseline_fwd_atr": round(float(base), 4),
                    "hit_rate_in_expected_direction": round(float((np.sign(x) == sign).mean()), 4),
                    "t_stat_vs_baseline": round(float(t), 3),
                    "supports_hypothesis": bool(sign * (x.mean() - base) > 0 and abs(t) > 2)})
    return out


def mtf_analysis(f: pd.DataFrame, horizon: int = HORIZON) -> list[dict]:
    """Does higher-timeframe context change lower-timeframe forward returns?"""
    fwd = f[f"{FORWARD_PREFIX}{horizon}"]
    rows = []
    pairs = [("trend", "h1_trend"), ("trend", "h4_trend"), ("trend", "d1_trend"), ("h1_trend", "h4_trend"),
             ("h4_trend", "d1_trend"), ("ms_trend", "h1_ms_trend"), ("h1_ms_trend", "h4_ms_trend")]
    for a, b in pairs:
        if a not in f or b not in f:
            continue
        for label, m in (("aligned_bull", (f[a] > 0) & (f[b] > 0)), ("aligned_bear", (f[a] < 0) & (f[b] < 0)),
                         ("ltf_bull_htf_bear", (f[a] > 0) & (f[b] < 0)), ("ltf_bear_htf_bull", (f[a] < 0) & (f[b] > 0))):
            x = fwd[m].dropna()
            if len(x) < 100:
                continue
            t = _t(x.mean(), x.std(), len(x), horizon)
            rows.append({"ltf": a, "htf": b, "state": label, "bars": int(len(x)), "mean_fwd_atr": round(float(x.mean()), 4),
                         "up_rate": round(float((x > 0).mean()), 4), "t_stat": round(float(t), 3)})
    return rows


def kmeans_patterns(f_is: pd.DataFrame, f_oos: pd.DataFrame, k: int = 8, seed: int = 0, horizon: int = HORIZON) -> dict:
    """Cluster 3-bar candle-shape vectors in-sample; report forward returns per cluster IS and OOS."""
    def vec(f):
        cols = []
        for lag in range(3):
            for c in ("ret1_atr", "body_ratio", "upper_wick_ratio", "lower_wick_ratio", "range_atr"):
                cols.append(f[c].shift(lag).rename(f"{c}_{lag}"))
        return pd.concat(cols, axis=1)
    xi, xo = vec(f_is), vec(f_oos)
    yi, yo = f_is[f"{FORWARD_PREFIX}{horizon}"], f_oos[f"{FORWARD_PREFIX}{horizon}"]
    mi, mo = xi.notna().all(axis=1) & yi.notna(), xo.notna().all(axis=1) & yo.notna()
    Xi = xi[mi].to_numpy()
    if len(Xi) < k * 50:
        return {"note": "insufficient data"}
    mu, sd = Xi.mean(0), Xi.std(0) + 1e-9
    Z = (Xi - mu) / sd
    rng = np.random.default_rng(seed)
    C = Z[rng.choice(len(Z), k, replace=False)]
    for _ in range(25):
        lab = ((Z[:, None, :] - C[None]) ** 2).sum(-1).argmin(1)
        C = np.array([Z[lab == j].mean(0) if (lab == j).any() else C[j] for j in range(k)])
    Zo = (xo[mo].to_numpy() - mu) / sd
    lo = ((Zo[:, None, :] - C[None]) ** 2).sum(-1).argmin(1) if len(Zo) else np.array([], int)
    out = []
    for j in range(k):
        a, b = yi[mi].to_numpy()[lab == j], yo[mo].to_numpy()[lo == j]
        out.append({"cluster": j, "is_bars": int(len(a)), "is_mean_fwd_atr": round(float(a.mean()), 4) if len(a) else None,
                    "oos_bars": int(len(b)), "oos_mean_fwd_atr": round(float(b.mean()), 4) if len(b) else None,
                    "sign_persisted": bool(len(a) and len(b) and np.sign(a.mean()) == np.sign(b.mean()))})
    return {"k": k, "clusters": out}


# --------------------------------------------------------------------------- independent mining
def mine_conditions(f_is: pd.DataFrame, session_mask: np.ndarray, horizon: int = HORIZON, min_n: int = 300,
                    top_single: int = 15, fdr: float = 0.1) -> dict:
    fwd = f_is[f"{FORWARD_PREFIX}{horizon}"].to_numpy(float)
    base_ok = session_mask & ~np.isnan(fwd)
    cands = []
    for c in MINE_CONTINUOUS:
        if c not in f_is:
            continue
        x = f_is[c].to_numpy(float)
        ok = base_ok & ~np.isnan(x)
        if ok.sum() < min_n * 5:
            continue
        qs = np.unique(np.nanquantile(x[ok], [0, 0.2, 0.4, 0.6, 0.8, 1.0]).round(4))
        for lo, hi in zip(qs[:-1], qs[1:]):
            cands.append({"f": c, "op": "between", "v": [float(lo), float(hi)]})
    for c in MINE_DISCRETE:
        if c not in f_is:
            continue
        vals = pd.Series(f_is[c].to_numpy(float)[base_ok]).value_counts()
        for v, n in vals.items():
            if n >= min_n and v == v:
                cands.append({"f": c, "op": "==", "v": float(v)})
    from ..strategy.spec import _cond_mask
    singles = []
    for c in cands:
        m = _cond_mask(f_is, c) & base_ok
        n = int(m.sum())
        if n < min_n:
            continue
        y = fwd[m]
        t = _t(y.mean(), y.std(), n, horizon)
        singles.append({"cond": c, "n": n, "mean": float(y.mean()), "t": float(t), "p": _p_two_sided(t), "mask": m})
    adj = benjamini_hochberg([s["p"] for s in singles])
    for s, a in zip(singles, adj):
        s["p_bh"] = a
    singles.sort(key=lambda s: -abs(s["t"]))
    top = singles[:top_single]
    pairs = []
    for a, b in itertools.combinations(top, 2):
        if a["cond"]["f"] == b["cond"]["f"]:
            continue
        m = a["mask"] & b["mask"]
        n = int(m.sum())
        if n < min_n // 2:
            continue
        y = fwd[m]
        t = _t(y.mean(), y.std(), n, horizon)
        pairs.append({"conds": [a["cond"], b["cond"]], "n": n, "mean": float(y.mean()), "t": float(t), "p": _p_two_sided(t)})
    padj = benjamini_hochberg([p["p"] for p in pairs])
    for p, a in zip(pairs, padj):
        p["p_bh"] = a
    pairs.sort(key=lambda p: -abs(p["t"]))
    strip = lambda s: {k: (round(v, 6) if isinstance(v, float) else v) for k, v in s.items() if k != "mask"}
    return {"tested_single": len(singles), "tested_pairs": len(pairs),
            "singles": [strip(s) for s in singles[:40]],
            "pairs": [strip(p) for p in pairs[:40]],
            "significant_single": [strip(s) for s in singles if s["p_bh"] <= fdr][:20],
            "significant_pairs": [strip(p) for p in pairs if p["p_bh"] <= fdr][:20]}


# --------------------------------------------------------------------------- spec builders
def _spec(cid, name, category, direction, instruments, exec_tf, sessions, conds, stop, targets, hold, be,
          hypothesis, evidence, weaknesses, timeframes, explanation, entry=None):
    s = {"id": cid, "name": name, "category": category, "version": 1, "direction": direction,
         "instruments": instruments, "execution_tf": exec_tf, "timeframes": timeframes, "sessions": sessions,
         "entry": entry or {"type": "market", "conditions": conds}, "stop": stop, "targets": targets,
         "breakeven_after_tp1": be, "max_hold_bars": hold, "invalidation": [],
         "market_conditions": "see conditions", "position_sizing": "fixed fractional: risk% of balance, 1% hard cap",
         "expected_holding": f"up to {hold} x {exec_tf} bars",
         "required_features": sorted({c["f"] for c in conds}), "explanation": explanation,
         "hypothesis": hypothesis, "evidence": evidence, "weaknesses": weaknesses}
    if entry is None:
        s["entry"]["conditions"] = conds
    return validate_spec(s)


EXITS = [
    ("a15-2r", {"type": "atr", "mult": 1.5}, [{"r": 2.0, "frac": 1.0}], False),
    ("a1-split", {"type": "atr", "mult": 1.0}, [{"r": 1.0, "frac": 0.5}, {"r": 2.5, "frac": 0.5}], True),
    ("lvl-2r", None, [{"r": 2.0, "frac": 1.0}], False),
]

ICT_TEMPLATES = [
    # name, long conditions, short conditions, level stop feature (long, short), description
    ("asia-sweep-mss", [("sweep_asia_low_r12", "==", 1), ("mss_bull", "==", 1)],
     [("sweep_asia_high_r12", "==", 1), ("mss_bear", "==", 1)], ("swing_low", "swing_high"),
     "Asian-range liquidity is swept, then a displacement-backed market structure shift confirms reversal."),
    ("ssl-sweep-choch", [("sweep_ssl_r12", "==", 1), ("choch_bull", "==", 1)],
     [("sweep_bsl_r12", "==", 1), ("choch_bear", "==", 1)], ("swing_low", "swing_high"),
     "Swing liquidity sweep followed by change of character."),
    ("pd-sweep-choch", [("sweep_pdl_r12", "==", 1), ("choch_bull_r12", "==", 1), ("discount", "==", 1)],
     [("sweep_pdh_r12", "==", 1), ("choch_bear_r12", "==", 1), ("premium", "==", 1)], ("pdl", "pdh"),
     "Previous-day extreme swept, structure flips, entry from discount/premium."),
    ("fvg-trend", [("ms_trend", "==", 1), ("fvg_bull_first_touch", "==", 1), ("discount", "==", 1)],
     [("ms_trend", "==", -1), ("fvg_bear_first_touch", "==", 1), ("premium", "==", 1)], ("fvg_bull_bot", "fvg_bear_top"),
     "First retrace into a fair value gap in the direction of market structure, from discount/premium."),
    ("ob-retest", [("ms_trend", "==", 1), ("in_ob_bull", "==", 1), ("discount", "==", 1)],
     [("ms_trend", "==", -1), ("in_ob_bear", "==", 1), ("premium", "==", 1)], ("ob_bull_bot", "ob_bear_top"),
     "Retest of the order block that launched the latest break of structure."),
    ("breaker", [("breaker_bull_retest", "==", 1)], [("breaker_bear_retest", "==", 1)], ("breaker_bull_bot", "breaker_bear_top"),
     "Failed order block flips into a breaker and is retested."),
    ("ifvg", [("ifvg_bull_retest", "==", 1)], [("ifvg_bear_retest", "==", 1)], ("ifvg_bull_bot", "ifvg_bear_top"),
     "Inverted fair value gap retest."),
    ("mitigation", [("mitig_bull_retest", "==", 1)], [("mitig_bear_retest", "==", 1)], ("mitig_bull_bot", "mitig_bear_top"),
     "Mitigation block retest after a failure swing."),
    ("or-sweep", [("sweep_or_low", "==", 1)], [("sweep_or_high", "==", 1)], ("or_low", "or_high"),
     "New York opening-range extreme swept and reclaimed."),
    ("london-sweep-ny", [("sweep_london_low", "==", 1), ("choch_bull_r12", "==", 1)],
     [("sweep_london_high", "==", 1), ("choch_bear_r12", "==", 1)], ("london_low", "london_high"),
     "New York reverses after sweeping the completed London range."),
]
BIAS = [("nobias", [], []), ("h1", [("h1_trend", ">", 0)], [("h1_trend", "<", 0)]),
        ("d1mo", [("d1_trend", ">", 0), ("above_midnight_open", "==", 0)], [("d1_trend", "<", 0), ("above_midnight_open", "==", 1)])]


def _c(t):
    return {"f": t[0], "op": t[1], "v": t[2]}


def ict_candidates(cfg) -> list[dict]:
    exec_tf, ins, sess = cfg["research"]["execution_timeframe"], cfg["instruments"], cfg["sessions"]
    out = []
    for name, lc, sc, lvl, desc in ICT_TEMPLATES:
        for bname, lb, sb in BIAS:
            for direction, conds, bias, lv in (("long", lc, lb, lvl[0]), ("short", sc, sb, lvl[1])):
                for ename, stop, targets, be in EXITS:
                    st = stop or {"type": "level", "f": lv, "buffer_atr": 0.1, "max_atr": 4.0}
                    cid = f"ict-{name}-{bname}-{direction}-{ename}"
                    out.append(_spec(
                        cid, f"ICT {name} ({direction}, {bname}, {ename})", "ict", direction, ins, exec_tf, sess,
                        [_c(x) for x in conds + bias], st, targets, 48, be,
                        hypothesis=desc, evidence="pending backtest", weaknesses="Discretionary ICT concepts reduced to fixed rules; "
                        "results depend on swing length, displacement and FVG size parameters.",
                        timeframes=sorted({exec_tf, "1h", "1d"}), explanation=desc))
    return out


def independent_candidates(cfg, mined: dict, symbol_hint: str, max_n: int = 20) -> list[dict]:
    exec_tf, ins, sess = cfg["research"]["execution_timeframe"], cfg["instruments"], cfg["sessions"]
    out = []
    rows = [{"conds": [s["cond"]], **s} for s in mined["singles"][:10]] + mined["pairs"][:20]
    for k, r in enumerate(rows):
        direction = "long" if r["mean"] > 0 else "short"
        desc = " AND ".join(f"{c['f']} {c['op']} {c['v']}" for c in r["conds"])
        for ename, stop, targets, be in EXITS[:2]:
            cid = f"ind-{symbol_hint.lower()}-{k:02d}-{direction}-{ename}"
            out.append(_spec(
                cid, f"Independent #{k} {direction} ({ename})", "independent", direction, ins, exec_tf, sess,
                r["conds"], stop, targets, HORIZON * 2, be,
                hypothesis=f"In-sample, bars where {desc} were followed by a mean {r['mean']:+.3f} ATR move over "
                           f"{HORIZON} bars (n={r['n']}, overlap-adjusted t={r['t']:.2f}, BH-adjusted p={r.get('p_bh', float('nan')):.3g}).",
                evidence=f"mined on in-sample {symbol_hint} data only", weaknesses="Statistical pattern without a structural "
                "explanation; may be regime-specific; quantile thresholds fitted in-sample.",
                timeframes=sorted({exec_tf} | {_tf_of(c["f"], exec_tf) for c in r["conds"]}),
                explanation=f"Discovered relationship: {desc} -> {direction}."))
            if len(out) >= max_n:
                return out
    return out


def _tf_of(feature: str, exec_tf: str) -> str:
    for p, tf in (("m15_", "15m"), ("m30_", "30m"), ("h1_", "1h"), ("h4_", "4h"), ("d1_", "1d")):
        if feature.startswith(p):
            return tf
    return exec_tf


def hybrid_candidates(cfg, top_ict: list[dict], mined: dict, max_n: int = 20) -> list[dict]:
    out = []
    for s in top_ict[:5]:
        want = 1 if s["direction"] == "long" else -1
        # only filters whose in-sample edge points the same way as the setup
        filt = [m["cond"] for m in mined["singles"] if np.sign(m["mean"]) == want][:4]
        extras = filt + [{"f": "mtf_aligned_bull" if want > 0 else "mtf_aligned_bear", "op": "==", "v": 1}]
        for k, ex in enumerate(extras):
            if any(c["f"] == ex["f"] for c in s["entry"]["conditions"]):
                continue
            conds = s["entry"]["conditions"] + [ex]
            cid = f"hyb-{s['id'][4:60]}-x{k}"
            out.append(_spec(cid, f"Hybrid {s['name']} + {ex['f']}", "hybrid", s["direction"], s["instruments"],
                             s["execution_tf"], s["sessions"], conds, s["stop"], s["targets"], s["max_hold_bars"],
                             s["breakeven_after_tp1"],
                             hypothesis=f"{s['hypothesis']} Filtered by independently discovered condition {ex['f']} {ex['op']} {ex['v']}.",
                             evidence="pending backtest", weaknesses="Extra filter reduces trade count; filter fitted in-sample.",
                             timeframes=sorted(set(s["timeframes"]) | {_tf_of(ex["f"], s["execution_tf"])}),
                             explanation=f"ICT setup '{s['name']}' combined with statistical filter."))
            if len(out) >= max_n:
                return out
    return out
