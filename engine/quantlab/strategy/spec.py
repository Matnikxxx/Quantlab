"""Structured strategy specifications and their safe, vectorised evaluation.

A strategy is DATA, not code. AI- or research-generated strategies can only
combine whitelisted features with whitelisted comparison operators; nothing in a
spec is ever executed as Python. `validate_spec` must pass before a spec may be
backtested or paper traded.

Example:
{
  "id": "ict-asia-sweep-mss-long", "name": "...", "category": "ict", "version": 1,
  "direction": "long", "instruments": ["NAS100"], "execution_tf": "5m",
  "timeframes": ["5m", "1h"], "sessions": ["london"],
  "entry": {"type": "market",
            "conditions": [{"f": "sweep_asia_low_r12", "op": "==", "v": 1},
                           {"f": "mss_bull", "op": "==", "v": 1},
                           {"f": "h1_trend", "op": ">", "v": 0}]},
  "stop": {"type": "atr", "mult": 1.5},
  "targets": [{"r": 1.0, "frac": 0.5}, {"r": 2.0, "frac": 0.5}],
  "breakeven_after_tp1": true, "max_hold_bars": 48,
  "invalidation": [{"f": "choch_bear", "op": "==", "v": 1}]
}
"""
from __future__ import annotations

import copy
import hashlib
import json
import re

import numpy as np
import pandas as pd

from ..config import LIMITS

OPS = {"==", "!=", ">", ">=", "<", "<=", "between", "in"}
CATEGORIES = {"ict", "independent", "hybrid"}
STOP_TYPES = {"atr", "level", "points"}
ENTRY_TYPES = {"market", "limit"}
_ID = re.compile(r"^[a-z0-9][a-z0-9\-_.]{2,79}$")
MAX_CONDITIONS = 12


class SpecError(ValueError):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = errors


def _features():
    from ..features.pipeline import feature_registry
    return feature_registry()


def _check_conditions(name, conds, feats, e):
    if not isinstance(conds, list):
        e.append(f"{name} must be a list")
        return
    if len(conds) > MAX_CONDITIONS:
        e.append(f"{name}: at most {MAX_CONDITIONS} conditions")
    for i, c in enumerate(conds):
        if not isinstance(c, dict) or set(c) - {"f", "op", "v", "label"}:
            e.append(f"{name}[{i}] must be {{f, op, v}}")
            continue
        if c.get("f") not in feats:
            e.append(f"{name}[{i}]: unknown feature {c.get('f')!r}")
        if c.get("op") not in OPS:
            e.append(f"{name}[{i}]: operator {c.get('op')!r} not allowed")
        v = c.get("v")
        if isinstance(v, dict):
            if set(v) != {"f"} or v["f"] not in feats:
                e.append(f"{name}[{i}]: feature reference must be {{'f': <known feature>}}")
        elif c.get("op") == "between":
            if not (isinstance(v, list) and len(v) == 2 and all(isinstance(x, (int, float)) for x in v) and v[0] <= v[1]):
                e.append(f"{name}[{i}]: between needs [lo, hi]")
        elif c.get("op") == "in":
            if not (isinstance(v, list) and v and all(isinstance(x, (int, float)) for x in v)):
                e.append(f"{name}[{i}]: in needs a list of numbers")
        elif isinstance(v, bool) or not isinstance(v, (int, float)):
            e.append(f"{name}[{i}]: value must be a number")


def validate_spec(spec: dict) -> dict:
    e: list[str] = []
    feats = _features()
    s = copy.deepcopy(spec)
    s.setdefault("version", 1)
    s.setdefault("breakeven_after_tp1", False)
    s.setdefault("invalidation", [])
    s.setdefault("max_hold_bars", 48)
    s.setdefault("one_position_per_instrument", True)
    if not _ID.match(str(s.get("id", ""))):
        e.append("id must be 3-80 chars [a-z0-9-_.]")
    if not s.get("name"):
        e.append("name required")
    if s.get("category") not in CATEGORIES:
        e.append(f"category must be one of {sorted(CATEGORIES)}")
    if s.get("direction") not in ("long", "short"):
        e.append("direction must be long or short")
    if not isinstance(s.get("version"), int) or s["version"] < 1:
        e.append("version must be a positive integer")
    ins = s.get("instruments")
    if not isinstance(ins, list) or not ins or any(x not in LIMITS["instruments"] for x in ins):
        e.append(f"instruments must be a non-empty subset of {LIMITS['instruments']}")
    if s.get("execution_tf") not in LIMITS["execution_timeframes"]:
        e.append(f"execution_tf must be one of {LIMITS['execution_timeframes']}")
    tfs = s.get("timeframes", [s.get("execution_tf")])
    if not isinstance(tfs, list) or any(t not in LIMITS["timeframes"] for t in tfs):
        e.append("timeframes invalid")
    sess = s.get("sessions")
    if not isinstance(sess, list) or not sess or any(x not in LIMITS["sessions"] for x in sess):
        e.append("sessions must be a non-empty subset of ['london','newyork']")
    entry = s.get("entry") or {}
    if entry.get("type") not in ENTRY_TYPES:
        e.append("entry.type must be market or limit")
    conds = entry.get("conditions")
    if not conds:
        e.append("entry.conditions must contain at least one condition")
    _check_conditions("entry.conditions", conds or [], feats, e)
    if entry.get("type") == "limit":
        ref = entry.get("limit_ref")
        if ref not in feats:
            e.append("limit entry needs limit_ref = a known price feature (e.g. fvg_bull_top)")
        exp = entry.get("expiry_bars", 6)
        if not isinstance(exp, int) or not 1 <= exp <= 500:
            e.append("entry.expiry_bars must be 1..500")
    _check_conditions("invalidation", s["invalidation"], feats, e)
    st = s.get("stop") or {}
    if st.get("type") not in STOP_TYPES:
        e.append(f"stop.type must be one of {sorted(STOP_TYPES)}")
    elif st["type"] == "atr" and not (isinstance(st.get("mult"), (int, float)) and 0.1 <= st["mult"] <= 20):
        e.append("stop.mult must be 0.1..20 ATR")
    elif st["type"] == "points" and not (isinstance(st.get("points"), (int, float)) and st["points"] > 0):
        e.append("stop.points must be > 0")
    elif st["type"] == "level":
        if st.get("f") not in feats:
            e.append("stop.f must be a known price-level feature")
        if not isinstance(st.get("buffer_atr", 0.0), (int, float)) or not 0 <= st.get("buffer_atr", 0.0) <= 5:
            e.append("stop.buffer_atr must be 0..5")
        if not isinstance(st.get("max_atr", 5.0), (int, float)) or not 0.1 <= st.get("max_atr", 5.0) <= 20:
            e.append("stop.max_atr must be 0.1..20")
    tg = s.get("targets")
    if not isinstance(tg, list) or not 1 <= len(tg) <= 4:
        e.append("targets must list 1-4 targets")
    else:
        rs = [t.get("r") for t in tg]
        fr = [t.get("frac") for t in tg]
        if any(not isinstance(r, (int, float)) or not 0.2 <= r <= 20 for r in rs):
            e.append("target r must be 0.2..20")
        elif rs != sorted(rs):
            e.append("targets must be in ascending r")
        if any(not isinstance(f, (int, float)) or not 0 < f <= 1 for f in fr) or abs(sum(fr) - 1) > 1e-6:
            e.append("target fractions must be >0 and sum to 1")
    if not isinstance(s["max_hold_bars"], int) or not 1 <= s["max_hold_bars"] <= 5000:
        e.append("max_hold_bars must be 1..5000")
    if e:
        raise SpecError(e)
    return s


def spec_hash(spec: dict) -> str:
    core = {k: spec[k] for k in ("direction", "instruments", "execution_tf", "sessions", "entry", "stop", "targets",
                                 "breakeven_after_tp1", "max_hold_bars", "invalidation") if k in spec}
    return hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()[:16]


def _cond_mask(f: pd.DataFrame, c: dict) -> np.ndarray:
    x = f[c["f"]].to_numpy(dtype=float)
    v = c["v"]
    if isinstance(v, dict):
        v = f[v["f"]].to_numpy(dtype=float)
    op = c["op"]
    with np.errstate(invalid="ignore"):
        if op == "==":
            m = x == v
        elif op == "!=":
            m = x != v
        elif op == ">":
            m = x > v
        elif op == ">=":
            m = x >= v
        elif op == "<":
            m = x < v
        elif op == "<=":
            m = x <= v
        elif op == "between":
            m = (x >= v[0]) & (x <= v[1])
        elif op == "in":
            m = np.isin(x, v)
        else:  # unreachable after validation
            raise SpecError([f"bad op {op}"])
    return m & ~np.isnan(x)


def condition_matrix(f: pd.DataFrame, conds: list) -> np.ndarray:
    """bool[n_bars, n_conditions]."""
    if not conds:
        return np.zeros((len(f), 0), bool)
    return np.column_stack([_cond_mask(f, c) for c in conds])


def describe_condition(c: dict) -> str:
    v = c["v"]
    vs = v["f"] if isinstance(v, dict) else v
    return c.get("label") or f"{c['f']} {c['op']} {vs}"
