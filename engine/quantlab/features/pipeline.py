"""Feature pipeline: per-timeframe features + causal multi-timeframe join."""
from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd

from ..config import DEFAULTS
from ..data.resample import TF_MINUTES, resample
from ..sessions import session_flags
from .context import context_features
from .core import core_features
from .ict import structure, session_levels

# Higher-timeframe columns carried down to the execution timeframe.
HTF_COLS = ["trend", "ema_slope_atr", "dist_ema50_atr", "rsi14", "z20", "atr_rank", "ret3_atr", "close_pos",
            "dir", "ms_trend", "pd_pos", "bos_bull_r12", "bos_bear_r12", "choch_bull_r12", "choch_bear_r12",
            "in_fvg_bull", "in_fvg_bear", "sweep_ssl_r12", "sweep_bsl_r12", "efficiency48", "breakout_up20",
            "breakout_dn20", "body_ratio", "atr"]
FORWARD_PREFIX = "fwd_"   # research labels; never allowed in strategy conditions


def tf_features(bars: pd.DataFrame, session_times: dict) -> pd.DataFrame:
    core = core_features(bars)
    st = structure(bars, core["atr"])
    lv = session_levels(bars, session_times)
    sf = session_flags(bars.index, session_times)
    return pd.concat([bars[["open", "high", "low", "close", "volume", "close_time"]], core, st, lv, sf], axis=1)


def build(m1: pd.DataFrame, exec_tf: str, htfs: list[str], session_times: dict | None = None) -> pd.DataFrame:
    """Features on exec_tf with completed higher-timeframe features joined (prefix e.g. 'h1_')."""
    st = session_times or DEFAULTS["session_times"]
    base = tf_features(resample(m1, exec_tf), st)
    out = base
    for tf in htfs:
        if TF_MINUTES[tf] <= TF_MINUTES[exec_tf]:
            continue
        hf = tf_features(resample(m1, tf), st)[HTF_COLS + ["close_time"]].copy()
        p = _prefix(tf)
        hf.columns = [f"{p}{c}" if c != "close_time" else "htf_close" for c in hf.columns]
        left = out.reset_index()
        merged = pd.merge_asof(left.sort_values("close_time"), hf.sort_values("htf_close"),
                               left_on="close_time", right_on="htf_close", direction="backward")
        out = merged.drop(columns=["htf_close"]).set_index("ts").copy()
    tcols = [c for c in ["trend"] + [f"{_prefix(tf)}trend" for tf in htfs if tf != "1m"] if c in out.columns]
    if len(tcols) > 1:
        tr = out[tcols].fillna(0)
        out = pd.concat([out, pd.DataFrame({
            "mtf_trend_score": tr.sum(axis=1),
            "mtf_aligned_bull": (tr > 0).all(axis=1).astype(np.int8),
            "mtf_aligned_bear": (tr < 0).all(axis=1).astype(np.int8),
            "mtf_conflict": ((tr > 0).any(axis=1) & (tr < 0).any(axis=1)).astype(np.int8)}, index=out.index)], axis=1)
    return pd.concat([out, context_features(out)], axis=1)


def _prefix(tf: str) -> str:
    return {"5m": "m5_", "15m": "m15_", "30m": "m30_", "1h": "h1_", "4h": "h4_", "1d": "d1_"}[tf]


def add_forward_labels(f: pd.DataFrame, horizons=(6, 12, 24)) -> pd.DataFrame:
    """Research-only targets: future close change in ATR units. Never used as features."""
    f = f.copy()
    for h in horizons:
        f[f"{FORWARD_PREFIX}{h}"] = (f["close"].shift(-h) - f["close"]) / f["atr"]
    return f


@lru_cache(maxsize=1)
def feature_registry() -> frozenset:
    """All feature names a strategy spec may reference (built on a synthetic sample)."""
    from ..synthetic import synthetic_m1
    m1 = synthetic_m1("NAS100", days=12, seed=1)
    f = build(m1, "5m", ["15m", "30m", "1h", "4h", "1d"])
    return frozenset(c for c in f.columns if not c.startswith(FORWARD_PREFIX) and c != "close_time")
