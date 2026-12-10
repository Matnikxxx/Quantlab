"""Downloadable reports. Every number is recomputed from stored trade records."""
from __future__ import annotations

import csv
import io
import json

from .analytics.metrics import breakdown, monthly_returns, summary
from .analytics.simulator import simulate

TRADE_COLUMNS = ["id", "mode", "strategy_id", "strategy_version", "strategy_name", "category", "instrument", "direction",
                 "signal_time", "entry_time", "entry_price", "exit_time", "exit_price", "stop_loss", "take_profits", "size",
                 "capital_allocated", "notional", "risk_amount", "planned_rr", "realized_r", "gross_pnl", "net_pnl",
                 "spread_cost", "slippage_cost", "fees", "pnl_pct_equity", "balance_before", "balance_after",
                 "holding_minutes", "session", "execution_tf", "entry_type", "ambiguity", "exit_reason", "execution_outcome",
                 "conditions_satisfied", "conditions_violated", "entry_explanation", "exit_explanation", "partials"]


def trades_csv(trades: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=TRADE_COLUMNS, extrasaction="ignore")
    w.writeheader()
    for t in sorted(trades, key=lambda x: x["entry_time"]):
        w.writerow({k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in t.items()})
    return buf.getvalue()


def _fmt(v):
    return "-" if v is None else (f"{v:,.4f}" if isinstance(v, float) else str(v))


def strategy_report(rec: dict, trades: list[dict], capital: float) -> str:
    m = summary(trades, capital)
    spec = rec["spec"]
    val = rec.get("validation") or {}
    lines = [f"# Strategy report: {spec['name']}", "", f"ID `{spec['id']}` v{rec['version']} - category **{spec['category']}** - "
             f"status **{rec['status']}**", "", "_Historical backtest/simulation. Not actual trading results._", "",
             "## Rules", "", f"- Direction: {spec['direction']}; instruments: {', '.join(spec['instruments'])}; execution TF "
             f"{spec['execution_tf']}; sessions: {', '.join(spec['sessions'])}",
             "- Entry: " + " AND ".join(f"`{c['f']} {c['op']} {c['v']}`" for c in spec["entry"]["conditions"]),
             f"- Stop: `{json.dumps(spec['stop'])}`; targets: `{json.dumps(spec['targets'])}`; breakeven after TP1: "
             f"{spec.get('breakeven_after_tp1')}; max hold {spec['max_hold_bars']} bars",
             f"- Hypothesis: {spec.get('hypothesis', '')}", f"- Known weaknesses: {spec.get('weaknesses', '')}", "",
             "## Performance (all trades, net of modelled costs)", "", "| metric | value |", "|---|---|"]
    labels = {"total_trades": "Total trades", "win_rate": "Win rate", "loss_rate": "Loss rate", "avg_planned_rr": "Avg planned R:R",
              "avg_realized_r": "Avg realised R (mean of trade R multiples)", "payoff_ratio": "Payoff ratio (avg win $ / avg loss $)",
              "avg_win": "Avg winning trade $", "avg_loss": "Avg losing trade $", "gross_profit": "Gross profit",
              "gross_loss": "Gross loss", "net_profit": "Net profit", "total_costs": "Total costs", "profit_factor": "Profit factor",
              "expectancy": "Expectancy $/trade", "roi_pct": "ROI %", "max_drawdown_pct": "Max drawdown %",
              "max_consecutive_wins": "Max consecutive wins", "max_consecutive_losses": "Max consecutive losses",
              "avg_holding_minutes": "Avg holding (min)", "sharpe_daily_annualised": "Sharpe (daily, annualised)"}
    lines += [f"| {lab} | {_fmt(m.get(k))} |" for k, lab in labels.items()]
    for sec in ("in_sample", "out_of_sample"):
        if val.get(sec):
            v = val[sec]
            lines += ["", f"### {sec.replace('_', ' ').title()}", "",
                      f"trades {v.get('total_trades')}, win rate {v.get('win_rate')}, expectancy {v.get('expectancy_r')}R, "
                      f"PF {v.get('profit_factor')}, max DD {v.get('max_drawdown_pct')}%"]
    if val.get("walk_forward"):
        lines += ["", "### Walk-forward", "", "```", json.dumps(val["walk_forward"], indent=1), "```"]
    if val.get("reasons"):
        lines += ["", "### Validation gate failures", ""] + [f"- {r}" for r in val["reasons"]]
    bd = breakdown(trades, capital)
    for dim in ("instrument", "session", "weekday", "month"):
        if dim in bd:
            lines += ["", f"### By {dim}", "", "| key | trades | win rate | net | exp R | PF |", "|---|---|---|---|---|---|"]
            lines += [f"| {k} | {v['trades']} | {v['win_rate']} | {v['net_profit']} | {v['expectancy_r']} | {v['profit_factor']} |"
                      for k, v in bd[dim].items()]
    mr = monthly_returns(trades, capital)
    if mr:
        lines += ["", "### Monthly returns %", "", " ".join(f"{k}: {v:+.2f}" for k, v in mr.items())]
    return "\n".join(lines)


def simulation_report(sim: dict, strategy_id: str) -> str:
    lines = [f"# Investment simulation: {strategy_id}", "", f"_{sim['disclaimer']}_", "", "| metric | value |", "|---|---|"]
    for k in ("starting_balance", "ending_balance", "net_contributions", "total_profit", "roi_pct", "trades_executed",
              "trades_skipped", "winning_trades", "losing_trades", "win_rate", "avg_profit_per_trade", "avg_realized_r",
              "avg_planned_rr", "profit_factor", "max_drawdown", "max_drawdown_pct", "capital_utilisation_avg_pct",
              "capital_utilisation_max_pct"):
        lines.append(f"| {k} | {_fmt(sim.get(k))} |")
    lines += ["", "Monthly returns %: " + ", ".join(f"{k} {v:+.2f}" for k, v in sim["monthly_returns_pct"].items()),
              "", f"Settings: `{json.dumps(sim['settings'])}`"]
    return "\n".join(lines)


def compare(records: list[dict], trades_by_id: dict, capital: float, risk_pct: float, sizing: str, start=None, end=None) -> list[dict]:
    """Identical capital, period, risk and (stored) execution assumptions for every strategy."""
    out = []
    for r in records:
        tr = trades_by_id.get(r["id"], [])
        sim = simulate(tr, capital, risk_pct, sizing, start=start, end=end)
        m = summary([t for t in tr if (not start or t["entry_time"] >= start) and (not end or t["entry_time"] < end)], capital)
        val = r.get("validation") or {}
        out.append({"id": r["id"], "name": r["name"], "category": r["category"], "status": r["status"],
                    "roi_pct": sim["roi_pct"], "ending_balance": sim["ending_balance"], "win_rate": m.get("win_rate"),
                    "avg_realized_r": m.get("avg_realized_r"), "avg_planned_rr": m.get("avg_planned_rr"),
                    "profit_factor": m.get("profit_factor"), "max_drawdown_pct": sim["max_drawdown_pct"],
                    "trades": m.get("total_trades"), "expectancy_r": m.get("expectancy_r"),
                    "sharpe": m.get("sharpe_daily_annualised"), "oos": (val.get("out_of_sample") or {}),
                    "walk_forward_positive_fraction": (val.get("walk_forward") or {}).get("positive_fraction"),
                    "equity_curve": sim["equity_curve"][:: max(1, len(sim["equity_curve"]) // 300)],
                    "monthly_returns_pct": sim["monthly_returns_pct"]})
    # rank by out-of-sample expectancy then risk-adjusted return, never by win rate alone
    out.sort(key=lambda x: (-(x["oos"].get("expectancy_r") or -9), -(x["sharpe"] or -9)))
    return out
