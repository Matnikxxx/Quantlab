"""Command-line entry point used by GitHub Actions (and locally).

    python -m quantlab <command> [options]

Every command loads the saved configuration from D1 (via the Worker), applies per-run overrides
(workflow_dispatch inputs) WITHOUT persisting them, records the configuration version + overrides
on the workflow record, and reports stage/progress/errors.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from datetime import date, datetime, timezone


from . import ENGINE_VERSION, cloud
from .config import apply_overrides, config_hash, validate


def _csv(v):
    return [x.strip() for x in v.split(",") if x.strip()] if v else None


def overrides_from_args(a) -> dict:
    o = {}
    if getattr(a, "instruments", None):
        o["instruments"] = _csv(a.instruments)
    if getattr(a, "timeframes", None):
        o["timeframes"] = _csv(a.timeframes)
    if getattr(a, "sessions", None):
        o["sessions"] = ["london", "newyork"] if a.sessions == "both" else _csv(a.sessions)
    if getattr(a, "research_type", None):
        o["research_type"] = a.research_type
    cap = {}
    if getattr(a, "risk_pct", None):
        cap["risk_per_trade_pct"] = float(a.risk_pct)
    if getattr(a, "capital", None):
        cap["starting_capital"] = float(a.capital)
    if cap:
        o["capital"] = cap
    r = {}
    if getattr(a, "history_start", None):
        r["history_start"] = a.history_start
    if getattr(a, "force_fresh", None):
        r["force_fresh"] = a.force_fresh == "true"
    if getattr(a, "execution_tf", None):
        r["execution_timeframe"] = a.execution_tf
    if r:
        o["research"] = r
    return o


def run_key_for(a) -> str:
    return (getattr(a, "request_id", None) or os.environ.get("QUANTLAB_REQUEST_ID") or
            (f"gh-{os.environ['GITHUB_RUN_ID']}-{os.environ.get('GITHUB_RUN_ATTEMPT', '1')}" if os.environ.get("GITHUB_RUN_ID")
             else f"local-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}"))


def main(argv=None):
    p = argparse.ArgumentParser(prog="quantlab", description="QuantLab research & PAPER trading engine")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--request-id")
        sp.add_argument("--instruments")
        sp.add_argument("--timeframes")
        sp.add_argument("--sessions")
        sp.add_argument("--research-type", choices=["ict", "independent", "hybrid", "all"])
        sp.add_argument("--risk-pct")
        sp.add_argument("--capital")
        sp.add_argument("--history-start")
        sp.add_argument("--execution-tf", choices=["1m", "5m", "15m", "30m", "1h"],
                        help="entry timeframe; higher timeframes up to 1d give the top-down context")
        sp.add_argument("--force-fresh", choices=["true", "false"])
        sp.add_argument("--cache-dir", default=os.environ.get("QUANTLAB_CACHE", ".cache"))
        return sp

    c = common(sub.add_parser("collect", help="incremental historical data collection"))
    c.add_argument("--start")
    c.add_argument("--end")
    c.add_argument("--max-days", type=int)
    c = common(sub.add_parser("import-csv", help="import a user-supplied candle export"))
    c.add_argument("--symbol", required=True)
    c.add_argument("--path", required=True)
    c.add_argument("--tz", default="UTC")
    c.add_argument("--volume-type", default="tick", choices=["actual", "tick", "unavailable"])
    c = common(sub.add_parser("research", help="AI strategy discovery + validation"))
    c.add_argument("--no-llm", action="store_true")
    c = common(sub.add_parser("monthly", help="monthly cycle: update data, research, deterioration check"))
    c.add_argument("--no-llm", action="store_true")
    c = common(sub.add_parser("backtest", help="re-run full validation backtest for strategies"))
    c.add_argument("--strategies", required=True, help="comma-separated strategy record ids (id@vN) or 'approved'")
    c = common(sub.add_parser("replay", help="historical session replay"))
    c.add_argument("--strategy", required=True)
    c.add_argument("--instrument", required=True)
    c.add_argument("--date", required=True)
    c.add_argument("--session", default="both", choices=["london", "newyork", "both"])
    c.add_argument("--display-tf", default="5m")
    common(sub.add_parser("paper", help="one live paper-trading evaluation pass"))
    c = common(sub.add_parser("report", help="generate downloadable reports"))
    c.add_argument("--kind", default="all", choices=["all", "trades", "strategies", "compare", "simulation"])
    c.add_argument("--strategies")
    c.add_argument("--start")
    c.add_argument("--end")
    c.add_argument("--sizing", choices=["fixed", "compounding"])
    sub.add_parser("feature-list", help="print the whitelisted strategy features")
    a = p.parse_args(argv)

    if a.cmd == "feature-list":
        from .features.pipeline import feature_registry
        print("\n".join(sorted(feature_registry())))
        return 0

    backend = cloud.from_env()
    rk = run_key_for(a)
    stored = backend.get_config()
    overrides = overrides_from_args(a)
    try:
        cfg = apply_overrides(validate(stored.get("config") or {}), overrides)
    except Exception as ex:
        backend.workflow_update(rk, status="failed", error=f"invalid configuration: {ex}", workflow=a.cmd)
        print(f"invalid configuration: {ex}", file=sys.stderr)
        return 2
    meta = {"workflow": a.cmd, "config_version": stored.get("version", 0), "config_hash": config_hash(cfg),
            "overrides": overrides, "engine_version": ENGINE_VERSION, "github_run_id": os.environ.get("GITHUB_RUN_ID"),
            "github_run_url": (f"{os.environ.get('GITHUB_SERVER_URL')}/{os.environ.get('GITHUB_REPOSITORY')}/actions/runs/"
                               f"{os.environ.get('GITHUB_RUN_ID')}") if os.environ.get("GITHUB_RUN_ID") else None,
            "started_at": datetime.now(timezone.utc).isoformat()}
    backend.workflow_update(rk, status="running", stage="starting", **meta)
    try:
        result = dispatch(a, backend, cfg, stored.get("version", 0), rk)
        backend.workflow_update(rk, status="completed", stage="complete", progress_pct=100.0,
                                finished_at=datetime.now(timezone.utc).isoformat(),
                                result_summary=json.dumps(result, default=str)[:4000])
        print(json.dumps(result, default=str, indent=1)[:20000])
        return 0
    except Exception as ex:
        tb = traceback.format_exc()
        backend.workflow_update(rk, status="failed", error=f"{type(ex).__name__}: {ex}", diagnostic=tb[-3000:],
                                finished_at=datetime.now(timezone.utc).isoformat())
        print(tb, file=sys.stderr)
        return 1


def dispatch(a, backend, cfg, cfg_version, rk):
    from .data.providers import get_provider
    if a.cmd == "collect":
        from .data.collect import collect
        start = date.fromisoformat(a.start or cfg["research"]["history_start"])
        end = date.fromisoformat(a.end) if a.end else None
        n = [0]

        def prog(sym, d):
            n[0] += 1
            if n[0] % 20 == 0:
                backend.workflow_update(rk, stage=f"downloading {sym} {d}", days_fetched=n[0], instruments=cfg["instruments"])
        rep = collect(backend, cfg["instruments"], start, end, provider=get_provider(cfg["data"]["provider"]),
                      cache_dir=a.cache_dir, progress=prog, max_days=a.max_days)
        backend.upsert("coverage", [dict(v["coverage"], id=f"{rep['provider']}:{s}", updated_at=datetime.now(timezone.utc).isoformat())
                                    for s, v in rep["symbols"].items()])
        if rep["outage"]:
            raise RuntimeError(f"provider errors (data saved up to the failure, month not marked complete): "
                               f"{[e for v in rep['symbols'].values() for e in v['errors']][:5]}")
        return rep
    if a.cmd == "import-csv":
        from .data.collect import import_csv
        from .data.store import CandleStore
        rep = import_csv(backend, a.symbol, a.path, a.tz, a.volume_type, a.cache_dir)
        cov = CandleStore(backend, a.cache_dir, "csv_import").coverage(a.symbol)
        backend.upsert("coverage", [dict(cov, id=f"csv_import:{a.symbol}", updated_at=datetime.now(timezone.utc).isoformat())])
        return rep
    if a.cmd in ("research", "monthly"):
        from .research.cycle import deterioration, run_research
        out = {}
        if a.cmd == "monthly":
            from .data.collect import collect
            backend.workflow_update(rk, stage="updating_data")
            out["data"] = collect(backend, cfg["instruments"], date.fromisoformat(cfg["research"]["history_start"]),
                                  provider=get_provider(cfg["data"]["provider"]), cache_dir=a.cache_dir)
            out["data"].pop("symbols", None)
        run = run_research(backend, cfg, cfg_version, rk, cache_dir=a.cache_dir, use_llm=not a.no_llm)
        out["research"] = {k: run[k] for k in ("summary_text", "categories", "validated", "candles_processed", "data_window")}
        if a.cmd == "monthly":
            out["deterioration"] = deterioration(backend, cfg)
            backend.put_object(f"reports/monthly/{rk}.json", json.dumps(out, default=str).encode(), "application/json")
            backend.upsert("reports", [{"id": f"reports/monthly/{rk}.json", "kind": "monthly", "title": f"Monthly research {rk}",
                                        "key": f"reports/monthly/{rk}.json", "created_at": datetime.now(timezone.utc).isoformat()}])
        return out
    if a.cmd == "backtest":
        from .research.cycle import features_for, load_data, persist
        from .research.validation import Validator
        recs = _select(backend, a.strategies)
        m1 = load_data(backend, cfg, cache_dir=a.cache_dir)
        v = Validator(features_for(m1, cfg, labels=False), cfg, m1)
        strategies = []
        for r in recs:
            backend.workflow_update(rk, stage=f"backtesting {r['id']}")
            res = v.evaluate(r["spec"], n_trials=1)
            strategies.append({"spec": r["spec"], "status": res["status"], "trades": res.get("all_trades", []),
                               "validation": {k: res.get(k) for k in ("in_sample", "out_of_sample", "walk_forward", "regimes",
                                                                      "cost_sensitivity", "param_stability", "multiple_testing",
                                                                      "status", "reasons")}})
        persist_backtests(backend, strategies, cfg, rk)
        return {"backtested": [s["spec"]["id"] for s in strategies], "status": {s["spec"]["id"]: s["status"] for s in strategies}}
    if a.cmd == "replay":
        from .replay import replay
        from .research.cycle import load_data
        from datetime import timedelta
        rec = _select(backend, a.strategy)[0]
        d = date.fromisoformat(a.date)
        m1 = load_data(backend, cfg, [a.instrument], start=d - timedelta(days=14), end=d + timedelta(days=1), cache_dir=a.cache_dir)
        if a.instrument not in m1:
            raise RuntimeError(f"no stored data for {a.instrument} around {d}")
        res = replay(cfg, rec["spec"], a.instrument, d, a.session, a.display_tf, m1[a.instrument])
        key = f"replays/{rk}.json"
        backend.put_object(key, json.dumps(res, default=str).encode(), "application/json")
        backend.upsert("replays", [{"id": rk, "key": key, "strategy_id": rec["id"], "instrument": a.instrument, "date": a.date,
                                    "session": a.session, "status": res["status"], "explanation": res["explanation"],
                                    "trades": len(res["trades"]), "created_at": datetime.now(timezone.utc).isoformat()}])
        return {k: res[k] for k in ("status", "explanation")} | {"trades": len(res["trades"]), "key": key}
    if a.cmd == "paper":
        from .paper import run_paper
        return run_paper(backend, cfg, cfg_version, rk, provider=get_provider(cfg["data"]["provider"]), cache_dir=a.cache_dir)
    if a.cmd == "report":
        return make_reports(a, backend, cfg, rk)
    raise ValueError(a.cmd)


def _select(backend, which):
    recs = backend.query("strategies")
    if which == "approved":
        return [r for r in recs if r.get("status") == "approved"]
    ids = set(_csv(which))
    sel = [r for r in recs if r["id"] in ids or r["strategy_id"] in ids]
    if not sel:
        raise RuntimeError(f"strategy not found: {which}")
    return sel


def persist_backtests(backend, strategies, cfg, rk):
    from .analytics.metrics import breakdown, monthly_returns, summary
    now = datetime.now(timezone.utc).isoformat()
    cap = cfg["capital"]["starting_capital"]
    recs = []
    for s in strategies:
        spec = s["spec"]
        rid = f"{spec['id']}@v{spec['version']}"
        key = f"backtests/{spec['id']}/v{spec['version']}/trades.json"
        backend.put_object(key, json.dumps(s["trades"], default=str).encode(), "application/json")
        prev = next(iter(backend.query("strategies", id=rid)), {})
        recs.append(dict(prev, id=rid, strategy_id=spec["id"], version=spec["version"], name=spec["name"], category=spec["category"],
                         spec=spec, validation=s["validation"], metrics=summary(s["trades"], cap),
                         breakdown=breakdown(s["trades"], cap), monthly_returns=monthly_returns(s["trades"], cap),
                         trades_key=key, updated_at=now, last_backtest_run=rk,
                         status=prev.get("status") if prev.get("status") == "approved" else ("validated" if s["status"] == "validated" else "rejected")))
    backend.upsert("strategies", recs)


def make_reports(a, backend, cfg, rk):
    from .analytics.simulator import simulate
    from .reports import compare, simulation_report, strategy_report, trades_csv
    now = datetime.now(timezone.utc)
    cap, risk = cfg["capital"]["starting_capital"], cfg["capital"]["risk_per_trade_pct"]
    sizing = a.sizing or cfg["capital"]["sizing"]
    made = []

    def save(key, body, ctype, kind, title):
        backend.put_object(key, body.encode(), ctype)
        backend.upsert("reports", [{"id": key, "kind": kind, "title": title, "key": key, "created_at": now.isoformat()}])
        made.append(key)
    if a.kind in ("all", "trades"):
        tr = backend.query("trades")
        save(f"reports/trades/paper-trades-{now:%Y%m%dT%H%M}.csv", trades_csv(tr), "text/csv", "trades", "Paper trade history (CSV)")
    recs = _select(backend, a.strategies) if a.strategies else [r for r in backend.query("strategies") if r.get("status") in ("approved", "validated")]
    trades_by = {}
    for r in recs:
        raw = backend.get_object(r["trades_key"]) if r.get("trades_key") else None
        trades_by[r["id"]] = json.loads(raw) if raw else []
    if a.kind in ("all", "strategies"):
        for r in recs:
            save(f"reports/strategies/{r['id']}-{now:%Y%m%d}.md", strategy_report(r, trades_by[r["id"]], cap), "text/markdown",
                 "strategy", f"Strategy report {r['id']}")
            save(f"reports/backtests/{r['id']}-trades-{now:%Y%m%d}.csv", trades_csv(trades_by[r["id"]]), "text/csv", "backtest",
                 f"Backtest trades {r['id']} (CSV)")
    if a.kind in ("all", "compare") and recs:
        cmp_ = compare(recs, trades_by, cap, risk, sizing, a.start, a.end)
        save(f"reports/compare/compare-{now:%Y%m%dT%H%M}.json", json.dumps(cmp_, default=str), "application/json", "comparison",
             "Strategy comparison")
    if a.kind in ("all", "simulation"):
        for r in recs:
            sim = simulate(trades_by[r["id"]], cap, risk, sizing, start=a.start, end=a.end)
            save(f"reports/simulations/{r['id']}-{now:%Y%m%d}.md", simulation_report(sim, r["id"]), "text/markdown",
                 "simulation", f"Investment simulation {r['id']}")
    return {"reports": made}


if __name__ == "__main__":
    sys.exit(main())
