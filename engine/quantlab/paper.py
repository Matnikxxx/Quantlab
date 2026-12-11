"""Live-market PAPER trading. Simulated fills only; there is no broker connection in this codebase.

Each scheduled run:
  1. loads config + approved strategies (a strategy must be BOTH approved in the Strategy Centre
     and selected in trading.approved_strategies);
  2. loads persisted state (balance, open positions, per-stream watermarks, processed signal ids);
  3. fetches fresh candles (stored history + latest provider data), validates them and drops the
     still-forming bar;
  4. refuses to act on stale data (provider outage / delay) and records why;
  5. runs the same Simulator used by backtests over bars AFTER each stream's watermark;
  6. writes closed trades / events (idempotent ids) THEN the new state with optimistic concurrency.
If a run is interrupted before step 6 finishes, the next run starts from the old state and produces
the same trade ids, so upserts cannot duplicate trades or double-count P&L.
Stopping paper trading (trading.paper_enabled = false) stops new entries; open positions keep being
managed to their exits so no simulated position is left inconsistent.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd

from .backtest.engine import AccountRules, ExecModel, Simulator, Stream
from .data.validate import is_fresh, validate_candles
from .research.cycle import features_for, load_data

WARMUP_DAYS = 15


def _streams(cfg, specs, feats, m1):
    out = []
    for spec in specs:
        for sym in spec["instruments"]:
            if sym in feats and sym in cfg["instruments"]:
                out.append(Stream(spec, sym, feats[sym], ExecModel.from_config(cfg, sym), m1=m1.get(sym),
                                  session_times=cfg["session_times"]))
    return out


def run_paper(backend, cfg, config_version, run_key, provider=None, now=None, m1=None, cache_dir=".cache") -> dict:
    now = now or pd.Timestamp.now(tz="UTC")
    st = backend.get_paper_state()
    state, version = st.get("state"), st.get("version", 0)
    report = {"run_key": run_key, "time": now.isoformat(), "config_version": config_version}
    approved_ids = set(cfg["trading"]["approved_strategies"])
    recs = [s for s in backend.query("strategies") if s.get("status") == "approved" and
            (s["id"] in approved_ids or s["strategy_id"] in approved_ids)]
    open_positions = (state or {}).get("positions", [])
    if not cfg["trading"]["paper_enabled"] and not open_positions:
        report.update(status="disabled", detail="Paper trading is disabled in configuration; no open positions.")
        return report
    if not recs and not open_positions:
        report.update(status="idle", detail="No approved strategies selected for paper trading.")
        return report
    specs = [r["spec"] for r in recs]
    # keep managing strategies that still have open positions even if de-selected
    held = {p["stream"].split(":")[0] for p in open_positions}
    for s in backend.query("strategies"):
        if f"{s['strategy_id']}@v{s['version']}" in held and s["spec"] not in specs:
            specs.append(s["spec"])
    symbols = sorted({sym for s in specs for sym in s["instruments"] if sym in cfg["instruments"]})
    if m1 is None:
        start = (now - timedelta(days=WARMUP_DAYS)).date()
        m1 = load_data(backend, cfg, symbols, start=start, end=now.date(), cache_dir=cache_dir)
        if provider is not None:
            for sym in symbols:
                try:
                    recent = provider.fetch_recent(sym, now.to_pydatetime(), hours=6)
                except Exception as ex:
                    report.setdefault("provider_errors", []).append(f"{sym}: {ex}")
                    continue
                if len(recent):
                    base = m1.get(sym)
                    merged = pd.concat([x for x in (base, recent) if x is not None and len(x)])
                    m1[sym] = merged[~merged.index.duplicated(keep="last")].sort_index()
    clean, quality = {}, {}
    for sym, df in m1.items():
        c, q = validate_candles(df, sym, now=now)
        clean[sym], quality[sym] = c[["open", "high", "low", "close", "volume"]], q.to_dict()
    report["data"] = {s: {"last_bar": q["last"], "stale_minutes": q["stale_minutes"], "rows": q["rows_out"]} for s, q in quality.items()}
    max_stale = max(30, 2 * cfg["trading"]["monitoring_interval_min"])
    stale = [s for s in symbols if s not in clean or clean[s].empty or not is_fresh(clean[s].index[-1], now, max_stale,
                                                                                                rth_only=_rth(provider, s))]
    if stale:
        report.update(status="data_stale", detail=f"Latest data too old or missing for {stale}; no simulated decisions were "
                      "made this run (provider outage or delayed feed).")
        backend.upsert("events", [{"id": f"paper:{run_key}:stale", "run_key": run_key, "kind": "data_stale",
                                   "time": now.isoformat(), "detail": report["detail"]}])
        return report
    feats = features_for(clean, cfg, labels=False)
    streams = _streams(cfg, specs, feats, clean)
    rules = AccountRules.from_config(cfg)
    if state is None:
        state = {"balance": rules.starting_capital, "initial": rules.starting_capital, "peak": rules.starting_capital,
                 "watermarks": {}, "positions": [], "pending": [], "seen": [], "started_at": now.isoformat()}
    # first activation of a stream: start from the latest closed bar (no back-filling into the past)
    for s in streams:
        key = f"{s.spec['id']}@v{s.spec['version']}:{s.symbol}"
        if key not in state["watermarks"] and len(s.f):
            state["watermarks"][key] = s.f.index[-1].isoformat()
    sim = Simulator(streams, rules, mode="paper", state=state)
    if not cfg["trading"]["paper_enabled"]:
        for s in sim.streams:
            s.signal[:] = False  # winding down: manage exits only
    sim.run()
    for t in sim.trades:
        t["run_key"] = run_key
        t["config_version"] = config_version
    if sim.trades:
        backend.upsert("trades", sim.trades)
    ev = [dict(e, id=f"{e.get('order_id', '')}:{e['kind']}:{e['time']}:{e.get('label', '')}", run_key=run_key) for e in sim.events]
    if ev:
        backend.upsert("orders", ev)
    new_state = sim.state()
    new_state["started_at"] = state.get("started_at", now.isoformat())
    new_state["last_run"] = now.isoformat()
    unreal = sim._mtm()
    backend.upsert("equity", [{"id": f"paper:{now.strftime('%Y%m%dT%H%M')}", "time": now.isoformat(), "balance": round(sim.balance, 4),
                               "equity": round(sim.balance + unreal, 4), "unrealized": round(unreal, 4),
                               "open_positions": len(sim.positions), "run_key": run_key}])
    v = backend.put_paper_state(new_state, version)
    report.update(status="ok", state_version=v, new_trades=len(sim.trades), events=len(sim.events),
                  open_positions=len(sim.positions), balance=round(sim.balance, 4), equity=round(sim.balance + unreal, 4),
                  strategies=[s["id"] for s in specs], winding_down=not cfg["trading"]["paper_enabled"])
    return report


def _rth(provider, symbol) -> bool:
    """Regular-US-hours-only data (ETF proxies) is closed outside 09:30-16:00 New York."""
    if hasattr(provider, "hours_for"):
        return provider.hours_for(symbol) == "rth"
    return getattr(provider, "session_hours", "") == "rth"
