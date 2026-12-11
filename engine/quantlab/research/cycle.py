"""Research cycle orchestration (manual "Start AI Research" and the monthly cycle)."""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

from .. import ENGINE_VERSION
from ..analytics.metrics import breakdown, monthly_returns, summary
from ..data.resample import TF_MINUTES
from ..data.store import CandleStore
from ..features.pipeline import add_forward_labels, build, feature_registry
from ..sessions import session_mask
from ..strategy.spec import spec_hash
from . import deep, discovery, narrative
from .validation import Validator


class NoDataError(RuntimeError):
    pass


def load_data(backend, cfg, symbols=None, start=None, end=None, cache_dir=".cache", provider=None):
    provider = provider or cfg["data"]["provider"]
    store = CandleStore(backend, cache_dir, provider)
    start = start or date.fromisoformat(cfg["research"]["history_start"])
    end = end or (date.fromisoformat(cfg["research"]["history_end"]) if cfg["research"]["history_end"]
                  else datetime.now(timezone.utc).date())
    m1 = {}
    for s in symbols or cfg["instruments"]:
        df = store.load(s, start, end)
        if len(df):
            m1[s] = df[["open", "high", "low", "close", "volume"]]
    return m1


def features_for(m1: dict, cfg: dict, labels=True) -> dict:
    ex = cfg["research"]["execution_timeframe"]
    htfs = [t for t in cfg["timeframes"] if TF_MINUTES[t] > TF_MINUTES[ex]] or ["1h", "1d"]
    out = {}
    for s, df in m1.items():
        f = build(df, ex, htfs, cfg["session_times"])
        out[s] = add_forward_labels(f) if labels else f
    return out


class Progress:
    def __init__(self, backend, run_key, total_stages):
        self.b, self.k, self.n, self.i = backend, run_key, total_stages, 0
        self.counters = {}

    def stage(self, name, **counters):
        self.i += 1
        self.counters.update(counters)
        self.b.workflow_update(self.k, stage=name, stage_index=self.i, stage_total=self.n,
                               progress_pct=round(100 * (self.i - 1) / self.n, 1), status="running",
                               updated_at=datetime.now(timezone.utc).isoformat(), **self.counters)


def _known_experiments(backend):
    try:
        return {e["spec_hash"] + "|" + e.get("data_window", ""): e for e in backend.query("experiments")}
    except Exception:
        return {}


def run_research(backend, cfg, config_version, run_key, categories=None, force=None, cache_dir=".cache",
                 m1=None, use_llm=True, log=print) -> dict:
    t0 = time.time()
    force = cfg["research"]["force_fresh"] if force is None else force
    cats = categories or (["ict", "independent", "hybrid"] if cfg["research_type"] == "all" else [cfg["research_type"]])
    need = set(cats)
    journal: list[dict] = []
    prog = Progress(backend, run_key, 9)
    prog.stage("loading_data", instruments=cfg["instruments"])
    m1 = m1 if m1 is not None else load_data(backend, cfg, cache_dir=cache_dir)
    if not m1:
        raise NoDataError("No historical candles are stored for the selected instruments. Run the data collection "
                          "workflow first (or import a CSV export).")
    candles = int(sum(len(v) for v in m1.values()))
    prog.stage("building_features", candles_processed=candles)
    feats = features_for(m1, cfg)
    lo = min(f.index[0] for f in feats.values())
    hi = max(f.index[-1] for f in feats.values())
    cut = lo + (hi - lo) * (1 - cfg["research"]["oos_fraction"])
    window = f"{lo.date()}..{hi.date()}"
    prog.stage("statistical_analysis")
    is_frames, studies, mtf, clusters = [], {}, {}, {}
    for s, f in feats.items():
        fis, foos = f[f.index < cut], f[f.index >= cut]
        studies[s] = discovery.ict_event_study(fis)
        mtf[s] = discovery.mtf_analysis(fis)
        clusters[s] = discovery.kmeans_patterns(fis, foos)
        is_frames.append((fis, session_mask(fis.index, cfg["sessions"], cfg["session_times"]).to_numpy()))
    pooled = pd.concat([x for x, _ in is_frames])
    pmask = np.concatenate([m for _, m in is_frames])
    prog.stage("mining_independent_patterns")
    mined = discovery.mine_conditions(pooled, pmask) if need & {"independent", "hybrid"} else {"singles": [], "pairs": []}
    validator = Validator({s: f for s, f in feats.items()}, cfg, m1)
    known = _known_experiments(backend)
    maxc = cfg["research"]["max_candidates_per_category"]
    results = {"categories": {}, "validated": [], "rejected": [], "experiments": 0}
    experiments, strategies, lessons = [], [], []

    def screen(cands, category):
        rows, skipped = [], 0
        for spec in cands:
            h = spec_hash(spec)
            k = h + "|" + window
            if k in known and not force:
                skipped += 1
                continue
            bt = validator.backtest(spec, end=cut)
            tr = [{"signal_time": t["signal_time"], "realized_r": t["realized_r"]} for t in bt.trades] if bt else []
            r = [t["realized_r"] for t in tr]
            rows.append({"spec": spec, "hash": h, "is_trades": len(r), "is_exp": float(np.mean(r)) if r else None, "is_tr": tr})
        return rows, select(rows), skipped

    def select(rows):
        # in-sample screen: enough trades and positive expectancy; rank by expectancy x sqrt(n)
        min_is = max(10, int(cfg["research"]["min_trades"] * (1 - cfg["research"]["oos_fraction"])))
        ok = [x for x in rows if x["is_trades"] >= min_is and (x["is_exp"] or 0) > 0]
        ok.sort(key=lambda x: -x["is_exp"] * np.sqrt(x["is_trades"]))
        return ok[:maxc]

    for cat in ["ict", "independent", "hybrid"]:
        if cat not in need and cat not in cats:
            continue
        prog.stage(f"generating_{cat}", experiments_completed=results["experiments"])
        if cat == "hybrid":
            known_lessons = load_lessons(backend)
            if known_lessons:
                deep.note(journal, "memory", f"Read {len(known_lessons)} lessons from earlier runs "
                          f"({sum(1 for x in known_lessons if x.get('status') == 'validated')} validated, "
                          f"{sum(1 for x in known_lessons if x.get('status') != 'validated')} rejected). Identical strategies "
                          "already tested on the same data window are skipped; everything else is re-tested on its merits.")
        if cat == "ict":
            cands = discovery.ict_candidates(cfg)
        elif cat == "independent":
            cands = discovery.independent_candidates(cfg, mined, "pool", max_n=maxc)
        else:
            cands = deep_candidates(feats, cut, cfg, journal)
        rows, survivors, skipped = screen(cands, cat)
        if cat == "hybrid":
            rows, survivors = deep_refine(rows, survivors, screen, select, feats, cut, journal)
        note_screen(journal, cat, cands, rows, survivors)
        if cat not in cats:
            continue
        n_trials = max(1, len(rows))
        validated, rejected = 0, 0
        for x in rows:
            spec = x["spec"]
            entry = {"id": f"{x['hash']}|{window}", "spec_hash": x["hash"], "data_window": window, "run_key": run_key,
                     "strategy_id": spec["id"], "category": cat, "hypothesis": spec.get("hypothesis"),
                     "is_trades": x["is_trades"], "is_expectancy_r": x["is_exp"], "engine_version": ENGINE_VERSION,
                     "config_version": config_version, "created_at": datetime.now(timezone.utc).isoformat()}
            if x in survivors:
                v = validator.evaluate(spec, n_trials=n_trials)
                if cat == "hybrid":
                    lessons.append(lesson_record(run_key, window, spec, x, v))
                oo = v.get("out_of_sample") or {}
                deep.note(journal, "verdict", f"{spec['id']}: {'VALIDATED - awaiting your approval' if v['status'] == 'validated' else 'rejected'} "
                          f"(in-sample {x['is_trades']} trades {x['is_exp']:+.3f}R; out-of-sample {oo.get('total_trades')} trades "
                          f"{oo.get('expectancy_r')}R, PF {oo.get('profit_factor')})" + ("" if v["status"] == "validated" else
                          f". Why: {'; '.join(v['reasons'][:3])}"))
                status = v["status"]
                entry.update(stage="validated" if status == "validated" else "rejected_validation", reasons=v["reasons"],
                             oos=_lite(v.get("out_of_sample")))
                summary_v = {k: v.get(k) for k in ("split", "period", "in_sample", "out_of_sample", "walk_forward", "regimes",
                                                   "sessions", "instruments", "cost_sensitivity", "param_stability",
                                                   "multiple_testing", "status", "reasons", "meets_preferred_profit_factor")}
                trades = v.get("all_trades", [])
                strategies.append({"spec": spec, "validation": summary_v, "trades": trades, "status": status})
                (results["validated"] if status == "validated" else results["rejected"]).append(
                    {"id": spec["id"], "category": cat, "out_of_sample": _lite(v.get("out_of_sample")), "reasons": v["reasons"]})
                validated += status == "validated"
                rejected += status != "validated"
            else:
                entry.update(stage="rejected_screen", reasons=["in-sample screen: too few trades or non-positive expectancy"
                                                               if x["is_trades"] else "no in-sample trades"])
                rejected += 1
            experiments.append(entry)
            results["experiments"] += 1
        results["categories"][cat] = {"generated": len(cands), "skipped_known": skipped, "screened": len(rows),
                                      "validated_count": validated, "rejected_count": rejected}
        log(f"[{cat}] generated={len(cands)} screened={len(rows)} validated={validated}")
    # optional LLM review + proposals (tested like any other candidate)
    prog.stage("ai_review", experiments_completed=results["experiments"])
    run = {"run_key": run_key, "config_version": config_version, "candles_processed": candles,
           "instruments": list(m1), "data_window": window, "split": cut.isoformat(), **results,
           "ict_event_study": [dict(e, instrument=s) for s, es in studies.items() for e in es],
           "mtf_analysis": [dict(e, instrument=s) for s, es in mtf.items() for e in es],
           "candle_clusters": clusters, "mined_patterns": {k: mined.get(k) for k in ("tested_single", "tested_pairs",
                                                                                      "significant_single", "significant_pairs", "singles", "pairs")}}
    llm = None
    if use_llm:
        try:
            llm = narrative.llm_review({k: run[k] for k in ("categories", "validated", "rejected", "ict_event_study",
                                                           "mtf_analysis", "mined_patterns")}, sorted(feature_registry()))
        except Exception as ex:  # LLM is optional: never fail the research run because of it
            llm = {"error": str(ex)[:300]}
    if llm and llm.get("proposals"):
        specs, bad = narrative.proposals_to_specs(llm["proposals"], cfg, run_key)
        llm["invalid_proposals"] = bad
        for spec in specs:
            v = validator.evaluate(spec, n_trials=max(1, results["experiments"]))
            strategies.append({"spec": spec, "validation": {k: v.get(k) for k in ("out_of_sample", "walk_forward", "status", "reasons")},
                               "trades": v.get("all_trades", []), "status": v["status"]})
            (results["validated"] if v["status"] == "validated" else results["rejected"]).append(
                {"id": spec["id"], "category": spec["category"], "out_of_sample": _lite(v.get("out_of_sample")), "reasons": v["reasons"]})
    run["llm"] = llm or {"note": "No LLM configured (ANTHROPIC_API_KEY unset); deterministic research only."}
    run["journal"] = journal
    run["summary_text"] = narrative.deterministic_summary(run)
    prog.stage("persisting", experiments_completed=results["experiments"], strategies_generated=len(strategies),
               strategies_validated=len(results["validated"]), strategies_rejected=len(results["rejected"]))
    persist(backend, run_key, run, strategies, experiments, cfg)
    if lessons:
        save_lessons(backend, lessons)
    run["duration_s"] = round(time.time() - t0, 1)
    backend.workflow_update(run_key, stage="complete", status="completed", progress_pct=100.0,
                            updated_at=datetime.now(timezone.utc).isoformat())
    return run


def deep_candidates(feats, cut, cfg, journal):
    out = []
    deep.note(journal, "plan", "Top-down research: for each instrument, find when the higher-timeframe and day context "
              f"gives a directional bias (entry timeframe {cfg['research']['execution_timeframe']}, context from "
              f"{', '.join(t for t in cfg['timeframes'] if TF_MINUTES[t] > TF_MINUTES[cfg['research']['execution_timeframe']])}), "
              "then test several "
              "entry models inside that bias. In-sample data only until final validation.")
    for sym, f in feats.items():
        fis = f[f.index < cut]
        if len(fis) < 2000:
            deep.note(journal, "skip", f"{sym}: only {len(fis)} in-sample bars, not enough to mine contexts.")
            continue
        ok = session_mask(fis.index, cfg["sessions"], cfg["session_times"]).to_numpy()
        x = cfg["execution"]
        unit = fis["d1_atr"] if "d1_atr" in fis else fis["atr"]  # same unit as deep.mine_contexts
        cost_atr = (x["spread_points"][sym] + 2 * x["slippage_points"][sym]) / float(np.nanmedian(unit.to_numpy(float)))
        ctx = deep.mine_contexts(fis, ok, cost_atr, journal, sym, bar_minutes=TF_MINUTES[cfg["research"]["execution_timeframe"]])
        out += deep.candidates(cfg, sym, ctx)
    return out


def deep_refine(rows, survivors, screen, select, feats, cut, journal, rounds=2):
    """Learn from in-sample losses of screened candidates; refined versions compete with their originals."""
    pool, replaced = list(survivors), set()
    for _ in range(rounds):
        refined = []
        for x in pool:
            sym = x["spec"]["instruments"][0]
            new = deep.loss_review(x["spec"], x["is_tr"], feats[sym][feats[sym].index < cut], journal)
            if new is not None:
                refined.append(new)
        if not refined:
            break
        new_rows, _, _ = screen(refined, "hybrid")
        by_parent = {}
        for r in new_rows:
            parent = next((p for p in pool if p["spec"]["id"] == r["spec"].get("deep", {}).get("parent")), None)
            if parent and r["is_exp"] is not None and parent["is_exp"] is not None:
                better = r["is_exp"] > parent["is_exp"] and r["is_trades"] >= 0.5 * parent["is_trades"]
                deep.note(journal, "loss_review_result", f"{r['spec']['id']}: in-sample {r['is_trades']} trades {r['is_exp']:+.3f}R vs "
                          f"{parent['is_trades']} trades {parent['is_exp']:+.3f}R before the filter -> "
                          f"{'keep the refinement' if better else 'filter did not help, keep the original'}.")
                if better:
                    by_parent[parent["spec"]["id"]] = r
                    replaced.add(parent["spec"]["id"])
        rows = rows + new_rows
        pool = list(by_parent.values())
        if not pool:
            break
    # a parent whose refinement helped is replaced by it; everything competes under the same screen rule
    return rows, select([r for r in rows if r["spec"]["id"] not in replaced])


def note_screen(journal, cat, cands, rows, survivors):
    best = max(rows, key=lambda r: (r["is_exp"] if r["is_exp"] is not None else -9), default=None)
    deep.note(journal, "screen", f"{cat}: {len(cands)} candidates generated, {len(rows)} back-tested in-sample, "
              f"{len(survivors)} passed the in-sample screen (enough trades and positive expectancy after costs)."
              + (f" Best in-sample: {best['spec']['id']} {best['is_trades']} trades {best['is_exp']:+.3f}R." if best and best["is_exp"] is not None else ""))


LESSONS_KEY = "research/lessons.json"


def load_lessons(backend) -> list:
    try:
        raw = backend.get_object(LESSONS_KEY)
        return json.loads(raw) if raw else []
    except Exception:
        return []


def save_lessons(backend, new: list, keep: int = 2000):
    backend.put_object(LESSONS_KEY, json.dumps((load_lessons(backend) + new)[-keep:], default=str).encode(), "application/json")


def lesson_record(run_key, window, spec, row, v):
    d = spec.get("deep", {})
    return {"run_key": run_key, "data_window": window, "strategy_id": spec["id"], "instrument": spec["instruments"][0],
            "context": d.get("context", {}).get("describe"), "entry_model": d.get("entry_model"), "refinements": d.get("refinements", []),
            "is_trades": row["is_trades"], "is_expectancy_r": row["is_exp"], "oos": _lite(v.get("out_of_sample")),
            "status": v["status"], "reasons": v.get("reasons", [])}


def _lite(m):
    if not m:
        return m
    keys = ("total_trades", "win_rate", "expectancy_r", "profit_factor", "roi_pct", "max_drawdown_pct", "avg_realized_r",
            "avg_planned_rr", "net_profit")
    return {k: m.get(k) for k in keys}


def persist(backend, run_key, run, strategies, experiments, cfg):
    now = datetime.now(timezone.utc).isoformat()
    existing = {s["strategy_id"]: s for s in backend.query("strategies")} if strategies else {}
    recs = []
    cap = cfg["capital"]["starting_capital"]
    for st in strategies:
        spec = st["spec"]
        prev = existing.get(spec["id"])
        version = spec["version"]
        if prev and prev.get("spec_hash") != spec_hash(spec):
            version = int(prev.get("version", 1)) + 1
            spec = dict(spec, version=version)
        key = f"backtests/{spec['id']}/v{version}/trades.json"
        backend.put_object(key, json.dumps(st["trades"], default=str).encode(), "application/json")
        m = summary(st["trades"], cap)
        recs.append({
            "id": f"{spec['id']}@v{version}", "strategy_id": spec["id"], "version": version, "name": spec["name"],
            "category": spec["category"], "spec": spec, "spec_hash": spec_hash(spec),
            # approval is ALWAYS manual: a previously approved strategy keeps its status; new ones are candidates
            "status": prev["status"] if prev and prev.get("status") == "approved" and prev.get("spec_hash") == spec_hash(spec)
            else ("validated" if st["status"] == "validated" else "rejected"),
            "validation": st["validation"], "metrics": m, "breakdown": breakdown(st["trades"], cap),
            "monthly_returns": monthly_returns(st["trades"], cap), "trades_key": key, "run_key": run_key,
            "instruments": spec["instruments"], "timeframes": spec.get("timeframes"), "sessions": spec["sessions"],
            "created_at": prev.get("created_at", now) if prev else now, "updated_at": now})
    if recs:
        backend.upsert("strategies", recs)
    if experiments:
        backend.upsert("experiments", experiments)
    report_key = f"reports/research/{run_key}.json"
    backend.put_object(report_key, json.dumps(run, default=str).encode(), "application/json")
    md_key = f"reports/research/{run_key}.md"
    backend.put_object(md_key, research_markdown(run).encode(), "text/markdown")
    backend.upsert("research_runs", [{"id": run_key, "run_key": run_key, "created_at": now, "candles_processed": run["candles_processed"],
                                      "instruments": run["instruments"], "data_window": run["data_window"],
                                      "categories": run["categories"], "validated": run["validated"],
                                      "rejected_count": len(run["rejected"]), "summary_text": run["summary_text"],
                                      "report_key": report_key, "report_md_key": md_key,
                                      "llm_used": bool(run.get("llm", {}).get("model"))}])
    backend.upsert("reports", [{"id": report_key, "kind": "research", "title": f"Research report {run_key}", "key": report_key,
                                "created_at": now}, {"id": md_key, "kind": "research", "title": f"Research report {run_key} (markdown)",
                                                     "key": md_key, "created_at": now}])


def research_markdown(run) -> str:
    out = [f"# Research report {run['run_key']}", "", "_Historical research. Not financial advice; past results do not "
           "guarantee future performance._", "", "## Summary", "", run["summary_text"], ""]
    out += ["## Categories", "", "| category | generated | skipped (known) | screened | validated | rejected |", "|---|---|---|---|---|---|"]
    for c, v in run["categories"].items():
        out.append(f"| {c} | {v['generated']} | {v['skipped_known']} | {v['screened']} | {v['validated_count']} | {v['rejected_count']} |")
    out += ["", "## Validated (awaiting approval)", ""]
    out += [f"- **{v['id']}** ({v['category']}): {json.dumps(v['out_of_sample'])}" for v in run["validated"]] or ["None."]
    out += ["", "## Rejected after full validation (top 20)", ""]
    out += [f"- {v['id']}: {'; '.join(v['reasons'])}" for v in run["rejected"][:20]] or ["None."]
    out += ["", "## ICT concept event study (in-sample)", "", "| instrument | concept | events | mean fwd (ATR) | hit rate | t | supported |",
            "|---|---|---|---|---|---|---|"]
    for e in run["ict_event_study"]:
        if "mean_fwd_atr" in e:
            out.append(f"| {e['instrument']} | {e['concept']} | {e['events']} | {e['mean_fwd_atr']} | "
                       f"{e['hit_rate_in_expected_direction']} | {e['t_stat_vs_baseline']} | {e['supports_hypothesis']} |")
    out += ["", "## Multi-timeframe relationships (in-sample)", "", "| instrument | LTF | HTF | state | bars | mean fwd | t |", "|---|---|---|---|---|---|---|"]
    for e in run["mtf_analysis"]:
        out.append(f"| {e['instrument']} | {e['ltf']} | {e['htf']} | {e['state']} | {e['bars']} | {e['mean_fwd_atr']} | {e['t_stat']} |")
    mp = run.get("mined_patterns") or {}
    out += ["", f"## Independent pattern mining", "", f"Tested {mp.get('tested_single')} single conditions and "
            f"{mp.get('tested_pairs')} pairs; significant after BH-FDR: {len(mp.get('significant_single') or [])} singles, "
            f"{len(mp.get('significant_pairs') or [])} pairs."]
    if run.get("journal"):
        out += ["", "## Research journal", "", "_What the research engine looked at, the evidence it found and what it decided, in order._", ""]
        out += [f"- **{j['stage']}**: {j['text']}" for j in run["journal"]]
    llm = run.get("llm") or {}
    if llm.get("interpretation"):
        out += ["", f"## AI analyst review ({llm.get('model')})", "", llm["interpretation"], "", "Next experiments:", ""]
        out += [f"- {x}" for x in llm.get("next_experiments", [])]
    return "\n".join(out)


def deterioration(backend, cfg, lookback_days=90) -> list[dict]:
    """Compare recent paper results of approved strategies with their validated out-of-sample expectancy."""
    out = []
    since = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).isoformat()
    for s in backend.query("strategies", status="approved"):
        tr = [t for t in backend.query("trades", strategy_id=s["strategy_id"]) if t.get("mode") == "paper" and t["entry_time"] >= since]
        oos = ((s.get("validation") or {}).get("out_of_sample") or {}).get("expectancy_r")
        rec = np.mean([t["realized_r"] for t in tr]) if tr else None
        flag = bool(tr and len(tr) >= 10 and oos is not None and rec < min(0.0, oos - 0.5))
        out.append({"strategy": s["id"], "recent_paper_trades": len(tr), "recent_expectancy_r": rec,
                    "validated_oos_expectancy_r": oos, "deteriorating": flag})
    return out
