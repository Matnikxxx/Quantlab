"""Configuration: defaults, validation and per-run overrides.

The persistent source of truth is D1 (via the Worker API). The Worker validates
on save; this module validates again on load so that the 1% risk cap is
enforced in the engine even if a stored record were tampered with.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

_SHARED = Path(__file__).resolve().parents[2] / "shared" / "config_defaults.json"
_SPEC = json.loads(_SHARED.read_text())
LIMITS = _SPEC["limits"]
DEFAULTS = _SPEC["defaults"]
HARD_MAX_RISK_PCT = float(LIMITS["hard_max_risk_per_trade_pct"])

_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class ConfigError(ValueError):
    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = errors


def deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _subset(name, values, allowed, errors, nonempty=True):
    if not isinstance(values, list) or (nonempty and not values):
        errors.append(f"{name} must be a non-empty list")
        return
    bad = [v for v in values if v not in allowed]
    if bad:
        errors.append(f"{name}: unsupported values {bad}; allowed {allowed}")
    if len(set(values)) != len(values):
        errors.append(f"{name}: duplicate values")


def _num(name, v, lo, hi, errors, integer=False):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        errors.append(f"{name} must be a number")
        return
    if integer and int(v) != v:
        errors.append(f"{name} must be an integer")
    if not (lo <= v <= hi):
        errors.append(f"{name} must be between {lo} and {hi} (got {v})")


def _date(name, v, errors, nullable=True):
    if v is None and nullable:
        return
    try:
        date.fromisoformat(v)
    except Exception:
        errors.append(f"{name} must be an ISO date YYYY-MM-DD")


def validate(cfg: dict) -> dict:
    """Return a normalised config (defaults filled) or raise ConfigError."""
    cfg = deep_merge(DEFAULTS, cfg or {})
    e: list[str] = []
    if cfg["data"]["provider"] not in ("twelvedata", "dukascopy", "csv_import"):
        e.append("data.provider must be twelvedata, dukascopy or csv_import")
    _subset("instruments", cfg["instruments"], LIMITS["instruments"], e)
    _subset("timeframes", cfg["timeframes"], LIMITS["timeframes"], e)
    _subset("sessions", cfg["sessions"], LIMITS["sessions"], e)
    if cfg["research_type"] not in LIMITS["research_types"]:
        e.append(f"research_type must be one of {LIMITS['research_types']}")
    for s, t in cfg["session_times"].items():
        try:
            ZoneInfo(t["tz"])
        except Exception:
            e.append(f"session_times.{s}.tz invalid timezone")
        for k in ("start", "end"):
            if not _TIME.match(str(t.get(k, ""))):
                e.append(f"session_times.{s}.{k} must be HH:MM")
    c = cfg["capital"]
    _num("capital.starting_capital", c["starting_capital"], 10, 10_000_000, e)
    # Hard cap: enforced here regardless of what the UI sent.
    _num("capital.risk_per_trade_pct", c["risk_per_trade_pct"], 0.01, HARD_MAX_RISK_PCT, e)
    if c["sizing"] not in LIMITS["sizing_models"]:
        e.append(f"capital.sizing must be one of {LIMITS['sizing_models']}")
    _num("capital.max_positions", c["max_positions"], 1, 20, e, integer=True)
    _num("capital.max_total_risk_pct", c["max_total_risk_pct"], 0.01, 20, e)
    _num("capital.max_drawdown_pct", c["max_drawdown_pct"], 1, 100, e)
    r = cfg["research"]
    for k in ("history_start", "history_end", "backtest_start", "backtest_end"):
        _date(f"research.{k}", r[k], e, nullable=(k != "history_start"))
    if r["execution_timeframe"] not in LIMITS["execution_timeframes"]:
        e.append(f"research.execution_timeframe must be one of {LIMITS['execution_timeframes']}")
    if r["frequency"] not in LIMITS["frequencies"]:
        e.append("research.frequency invalid")
    if r["data_refresh"] not in LIMITS["data_refresh"]:
        e.append("research.data_refresh invalid")
    if not isinstance(r["force_fresh"], bool):
        e.append("research.force_fresh must be boolean")
    _num("research.min_trades", r["min_trades"], 5, 10000, e, integer=True)
    _num("research.oos_fraction", r["oos_fraction"], 0.1, 0.6, e)
    _num("research.walk_forward_folds", r["walk_forward_folds"], 2, 12, e, integer=True)
    _num("research.max_candidates_per_category", r["max_candidates_per_category"], 1, 500, e, integer=True)
    t = cfg["trading"]
    for k in ("paper_enabled", "replay_enabled"):
        if not isinstance(t[k], bool):
            e.append(f"trading.{k} must be boolean")
    if not isinstance(t["approved_strategies"], list) or not all(isinstance(x, str) for x in t["approved_strategies"]):
        e.append("trading.approved_strategies must be a list of strategy ids")
    _num("trading.monitoring_interval_min", t["monitoring_interval_min"], 15, 1440, e, integer=True)
    x = cfg["execution"]
    for k in ("spread_points", "slippage_points"):
        for sym in LIMITS["instruments"]:
            _num(f"execution.{k}.{sym}", x[k].get(sym, -1), 0, 100, e)
    _num("execution.commission_per_unit_per_side", x["commission_per_unit_per_side"], 0, 100, e)
    _num("execution.entry_delay_bars", x["entry_delay_bars"], 0, 10, e, integer=True)
    _num("execution.limit_expiry_bars", x["limit_expiry_bars"], 1, 500, e, integer=True)
    _num("execution.leverage", x["leverage"], 1, 500, e)
    if x["ambiguity"] not in ("lower_tf_then_conservative", "conservative"):
        e.append("execution.ambiguity must be lower_tf_then_conservative or conservative")
    if e:
        raise ConfigError(e)
    return cfg


def apply_overrides(cfg: dict, overrides: dict) -> dict:
    """Per-run overrides (e.g. workflow_dispatch inputs). Never persisted."""
    return validate(deep_merge(cfg, {k: v for k, v in (overrides or {}).items() if v not in (None, "")}))


def config_hash(cfg: dict) -> str:
    return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:16]
