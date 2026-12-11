import json

import numpy as np
import pandas as pd
import pytest

from quantlab.cloud import LocalBackend
from quantlab.config import validate
from quantlab.features.pipeline import add_forward_labels, build
from quantlab.research import discovery
from quantlab.research.cycle import run_research
from quantlab.research.validation import Validator, benjamini_hochberg
from quantlab.sessions import session_mask
from quantlab.strategy.spec import validate_spec
from quantlab.synthetic import synthetic_m1


def planted(seed, days=150, symbol="NAS100"):
    """Random walk + a planted edge: upward drift between 10:00 and 11:00 New York."""
    def drift(idx):
        h = idx.tz_convert("America/New_York").hour
        return np.where(h == 10, 0.00012, 0.0)
    return synthetic_m1(symbol, days=days, seed=seed, drift=drift)


def test_bh_adjustment():
    adj = benjamini_hochberg([0.01, 0.04, 0.03, 0.5])
    assert adj[0] == pytest.approx(0.04) and adj[3] == pytest.approx(0.5)
    assert all(a >= p for a, p in zip(adj, [0.01, 0.04, 0.03, 0.5]))


def test_miner_finds_planted_edge_and_not_on_noise():
    cfg = validate({})
    f = add_forward_labels(build(planted(1), "5m", ["1h", "4h", "1d"]))
    mask = session_mask(f.index, cfg["sessions"], cfg["session_times"]).to_numpy()
    mined = discovery.mine_conditions(f, mask)
    sig = {(s["cond"]["f"], s["cond"].get("v") if s["cond"]["op"] == "==" else None): s for s in mined["significant_single"]}
    # the 12-bar forward window of 09:xx bars overlaps the planted 10:00-11:00 drift, so both hours qualify
    assert mined["significant_single"][0]["cond"]["f"] == "ny_hour"
    assert sig[("ny_hour", 10.0)]["mean"] > 0
    noise = add_forward_labels(build(synthetic_m1(days=150, seed=9), "5m", ["1h", "4h", "1d"]))
    mined2 = discovery.mine_conditions(noise, session_mask(noise.index, cfg["sessions"], cfg["session_times"]).to_numpy())
    hour_hits = [s for s in mined2["significant_single"] if s["cond"]["f"] == "ny_hour" and abs(s["t"]) > 4]
    assert not hour_hits


def test_validation_passes_planted_edge_and_rejects_noise():
    cfg = validate({"instruments": ["NAS100"]})
    spec = validate_spec({"id": "plant-long", "name": "planted", "category": "independent", "direction": "long",
                          "instruments": ["NAS100"], "execution_tf": "5m", "sessions": ["newyork"],
                          "entry": {"type": "market", "conditions": [{"f": "ny_hour", "op": "==", "v": 10},
                                                                     {"f": "ny_minute_of_day", "op": "<=", "v": 605}]},
                          "stop": {"type": "atr", "mult": 3.0}, "targets": [{"r": 1.0, "frac": 1.0}], "max_hold_bars": 11})
    m1 = planted(2, days=200)
    v = Validator({"NAS100": build(m1, "5m", ["1h", "4h", "1d"])}, cfg, {"NAS100": m1})
    res = v.evaluate(spec, n_trials=5)
    assert res["out_of_sample"]["expectancy_r"] > 0 and res["status"] == "validated", res["reasons"]
    noise = synthetic_m1(days=200, seed=11)
    v2 = Validator({"NAS100": build(noise, "5m", ["1h", "4h", "1d"])}, cfg, {"NAS100": noise})
    res2 = v2.evaluate(spec, n_trials=5)
    assert res2["status"] == "rejected" and res2["reasons"]
    assert {"walk_forward", "cost_sensitivity", "param_stability", "multiple_testing", "regimes"} <= set(res2)


def test_research_cycle_persists_and_skips_known(tmp_path):
    cfg = validate({"instruments": ["NAS100"], "research_type": "independent",
                    "research": {"max_candidates_per_category": 4}})
    b = LocalBackend(tmp_path)
    m1 = {"NAS100": planted(3, days=120)}
    run = run_research(b, cfg, 1, "rk1", m1=m1, use_llm=False)
    assert run["categories"]["independent"]["screened"] > 0
    assert b.query("research_runs") and b.query("experiments")
    assert all(s["status"] in ("validated", "rejected") for s in b.query("strategies"))  # never auto-approved
    run2 = run_research(b, cfg, 1, "rk2", m1=m1, use_llm=False)
    assert run2["categories"]["independent"]["skipped_known"] == run["categories"]["independent"]["screened"]
    assert b.get_object(f"reports/research/rk1.md").startswith(b"# Research report")


def test_ict_candidates_all_valid():
    cfg = validate({})
    c = discovery.ict_candidates(cfg)
    assert len(c) == 180 and len({s["id"] for s in c}) == 180
    assert {s["category"] for s in c} == {"ict"}


def test_deep_mining_finds_planted_bias_and_not_noise():
    from quantlab.research import deep
    cfg = validate({})
    f = build(planted(4, days=200, symbol="EURUSD"), "5m", ["1h", "4h", "1d"])
    ok = session_mask(f.index, cfg["sessions"], cfg["session_times"]).to_numpy()
    j = []
    ctx = deep.mine_contexts(f, ok, cost_atr=0.01, journal=j, symbol="EURUSD")
    # planted drift is 10:00-11:00 New York = inside the London-close kill zone (10:00-12:00 NY)
    assert ctx and ctx[0]["direction"] == 1 and any(c["f"] == "kz_london_close" for c in ctx[0]["conds"])
    assert any(e["stage"] == "bias_mining" for e in j) and j[0]["data"]["null_t"] < ctx[0]["t"]
    for seed in (12, 14, 16):  # pure noise: nothing beats the sign-flipped null
        noise = build(synthetic_m1("EURUSD", days=200, seed=seed), "5m", ["1h", "4h", "1d"])
        ok2 = session_mask(noise.index, cfg["sessions"], cfg["session_times"]).to_numpy()
        assert deep.mine_contexts(noise, ok2, cost_atr=0.01, journal=[], symbol="EURUSD") == []
    specs = deep.candidates(cfg, "EURUSD", ctx[:1])
    assert len(specs) == len(deep.ENTRY_MODELS) * len(deep.EXITS) and all(s["instruments"] == ["EURUSD"] for s in specs)
    assert all(any(c["f"] == "news_window" for c in s["entry"]["conditions"]) for s in specs)


def test_loss_review_learns_planted_losing_condition():
    from quantlab.research import deep
    f = build(synthetic_m1("XAUUSD", days=120, seed=5), "5m", ["1h", "4h", "1d"])
    rng = np.random.default_rng(0)
    times = f.index[::50][:300]
    trades = [{"signal_time": t.isoformat(),
               "realized_r": (-1.0 if f.loc[t, "dow"] == 0 else float(rng.choice([2.0, -1.0], p=[0.4, 0.6])))} for t in times]
    spec = validate_spec({"id": "deep-test-x", "name": "t", "category": "hybrid", "direction": "long", "instruments": ["XAUUSD"],
                          "execution_tf": "5m", "sessions": ["london", "newyork"], "required_features": ["td_bias"],
                          "weaknesses": "", "entry": {"type": "market", "conditions": [{"f": "td_bias", "op": "==", "v": 1}]},
                          "stop": {"type": "atr", "mult": 1.5}, "targets": [{"r": 2.0, "frac": 1.0}]})
    j = []
    new = deep.loss_review(spec, trades, f, j)
    added = new["entry"]["conditions"][-1]
    assert added["f"] == "dow" and added["op"] == "!=" and added["v"] == 0.0 and "learned" in added["label"]
    assert new["deep"]["parent"] == "deep-test-x" and new["deep"]["refinements"]
    flat = [{"signal_time": t["signal_time"], "realized_r": float(rng.choice([2.0, -1.0], p=[0.34, 0.66]))} for t in trades]
    assert deep.loss_review(spec, flat, f, []) is None


def test_hybrid_deep_cycle_writes_journal_and_lessons(tmp_path):
    cfg = validate({"instruments": ["EURUSD"], "research_type": "hybrid", "research": {"max_candidates_per_category": 6}})
    b = LocalBackend(tmp_path)
    run = run_research(b, cfg, 1, "rkd", m1={"EURUSD": planted(6, days=200, symbol="EURUSD")}, use_llm=False)
    c = run["categories"]["hybrid"]
    assert c["generated"] > 0 and c["screened"] >= c["generated"]
    stages = {e["stage"] for e in run["journal"]}
    assert {"plan", "bias_mining", "screen"} <= stages
    assert b"## Research journal" in b.get_object("reports/research/rkd.md")
    assert all(s["status"] in ("validated", "rejected") for s in b.query("strategies"))  # never auto-approved
    if b.query("strategies"):  # every fully validated deep candidate leaves a lesson for later runs
        assert len(json.loads(b.get_object("research/lessons.json"))) == len(b.query("strategies"))
