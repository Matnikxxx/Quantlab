import pytest

from conftest import make_spec
from quantlab.config import DEFAULTS, ConfigError, apply_overrides, validate
from quantlab.strategy.spec import SpecError, spec_hash, validate_spec


def test_defaults_valid():
    c = validate({})
    assert c["capital"]["risk_per_trade_pct"] == 1.0 and c["capital"]["starting_capital"] == 1000


@pytest.mark.parametrize("bad", [
    {"capital": {"risk_per_trade_pct": 1.01}}, {"capital": {"risk_per_trade_pct": 5}}, {"instruments": ["BTCUSD"]},
    {"timeframes": []}, {"session_times": {"london": {"tz": "Mars/Base", "start": "08:00", "end": "16:30"}}},
    {"trading": {"monitoring_interval_min": 1}}, {"research_type": "magic"}, {"capital": {"max_positions": 0}}])
def test_invalid_config_rejected(bad):
    with pytest.raises(ConfigError):
        validate(bad)


def test_overrides_do_not_mutate_saved():
    saved = validate({})
    run = apply_overrides(saved, {"instruments": ["US30"], "capital": {"risk_per_trade_pct": 0.5}})
    assert run["instruments"] == ["US30"] and saved["instruments"] == DEFAULTS["instruments"]
    with pytest.raises(ConfigError):
        apply_overrides(saved, {"capital": {"risk_per_trade_pct": 2}})


def test_spec_valid_and_hash_stable(no_registry_check):
    s = validate_spec(make_spec())
    assert spec_hash(s) == spec_hash(validate_spec(make_spec(name="other name")))


@pytest.mark.parametrize("patch", [
    {"entry": {"type": "market", "conditions": [{"f": "__import__('os').system('x')", "op": "==", "v": 1}]}},
    {"entry": {"type": "market", "conditions": [{"f": "fwd_12", "op": ">", "v": 0}]}},       # future label
    {"entry": {"type": "market", "conditions": [{"f": "close", "op": "eval", "v": 1}]}},
    {"entry": {"type": "market", "conditions": [{"f": "close", "op": ">", "v": "1; drop"}]}},
    {"entry": {"type": "market", "conditions": []}},
    {"targets": [{"r": 2, "frac": 0.6}]}, {"targets": [{"r": 3, "frac": 0.5}, {"r": 1, "frac": 0.5}]},
    {"stop": {"type": "python", "code": "x"}}, {"category": "secret"}, {"id": "../../etc"},
    {"instruments": ["BTCUSD"]}])
def test_spec_rejects_unsafe_or_invalid(patch, no_registry_check):
    with pytest.raises(SpecError):
        validate_spec(make_spec(**patch))
