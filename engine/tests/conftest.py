import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from quantlab.config import validate  # noqa: E402


@pytest.fixture
def cfg():
    return validate({})


def bars(rows, start="2024-06-03 08:00", freq="5min", tz="UTC"):
    """rows: list of (o, h, l, c). Returns OHLCV frame with close_time."""
    idx = pd.date_range(start, periods=len(rows), freq=freq, tz=tz, name="ts")
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx, dtype=float)
    df["volume"] = 100.0
    df["close_time"] = df.index + pd.Timedelta(freq)
    return df


def feature_frame(rows, signal_at=(), atr=10.0, start="2024-06-03 08:00", freq="5min", **extra):
    """Minimal feature frame for engine tests: a 'sig' column triggers entries."""
    df = bars(rows, start, freq)
    df["atr"] = atr
    df["sig"] = 0
    for i in signal_at:
        df.iloc[i, df.columns.get_loc("sig")] = 1
    for k, v in extra.items():
        df[k] = v
    return df


@pytest.fixture
def no_registry_check(monkeypatch):
    """Allow test-only feature names (like 'sig') in specs."""
    import quantlab.strategy.spec as sp
    from quantlab.features.pipeline import feature_registry
    reg = set(feature_registry()) | {"sig", "lvl"}
    monkeypatch.setattr(sp, "_features", lambda: reg)
    return reg


def make_spec(**kw):
    s = {"id": "test-strategy", "name": "Test", "category": "ict", "direction": "long", "instruments": ["NAS100"],
         "execution_tf": "5m", "sessions": ["london", "newyork"],
         "entry": {"type": "market", "conditions": [{"f": "sig", "op": "==", "v": 1}]},
         "stop": {"type": "points", "points": 10}, "targets": [{"r": 2.0, "frac": 1.0}], "max_hold_bars": 100}
    s.update(kw)
    return s
