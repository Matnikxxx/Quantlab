// Investment simulator: JavaScript port of engine/quantlab/analytics/simulator.py, used by the
// dashboard for interactive what-if runs. Parity with the Python version is enforced by
// engine/tests/test_simulator_parity.py. Replays the ACTUAL recorded trade sequence; it never
// scales a headline ROI. Historical simulation only, not actual or guaranteed performance.
export const HARD_MAX_RISK_PCT = 1.0;
export const PRESETS = [100, 500, 1000, 5000];
// contract point values (engine/quantlab/instruments.py); all use min size / step 0.01
const POINT_VALUE = { NAS100: 1, US30: 1, US500: 1, EURUSD: 100000, GBPUSD: 100000, XAUUSD: 100 };
const STEP = 0.01;
const pointValue = (sym) => { if (!(sym in POINT_VALUE)) throw new Error(`unsupported instrument ${sym}`); return POINT_VALUE[sym]; };
const r4 = (x) => Math.round(x * 1e4) / 1e4;
const ms = (s) => { const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(s) ? s : s + "Z"); return d.getTime(); };

export function simulate(trades, startingCapital, riskPct, sizing = "compounding", cashFlows = [], start = null, end = null, leverage = 20) {
  if (!(riskPct > 0 && riskPct <= HARD_MAX_RISK_PCT)) throw new Error(`risk_pct must be in (0, ${HARD_MAX_RISK_PCT}]`);
  if (!["fixed", "compounding"].includes(sizing)) throw new Error("sizing must be fixed or compounding");
  if (!(startingCapital > 0)) throw new Error("starting capital must be positive");
  let tr = trades.filter((t) => t.size && t.risk_amount);
  if (start) tr = tr.filter((t) => t.entry_time >= start);
  if (end) tr = tr.filter((t) => t.entry_time < end);
  const ev = [];
  tr.forEach((t, k) => {
    const et = ms(t.entry_time), xt = ms(t.exit_time);
    ev.push([et, 1, k, 1]);
    ev.push([xt, 0, k, xt <= et ? 2 : 0]);
  });
  for (const f of cashFlows || []) ev.push([ms(f.date.length === 10 ? f.date + "T00:00:00" : f.date), -1, f, -1]);
  ev.sort((a, b) => a[0] - b[0] || a[3] - b[3]);
  let bal = Number(startingCapital), contributed = bal;
  const openUnits = new Map(), openMargin = new Map();
  const curve = [[ev.length ? ev[0][0] : Date.now(), bal]];
  const executed = [], skipped = [], util = [], flows = []; // flows: [ts, balanceBefore, pnl, cashFlow]
  const sumMargin = () => [...openMargin.values()].reduce((a, b) => a + b, 0);
  for (const [ts, kind, ref] of ev) {
    if (kind === -1) {
      const amt = Number(ref.amount);
      if (amt < 0 && -amt > bal - sumMargin()) { skipped.push({ cash_flow: ref, reason: "withdrawal exceeds free balance" }); continue; }
      flows.push([ts, bal, 0, amt]); bal += amt; contributed += amt; curve.push([ts, bal]);
      continue;
    }
    const t = tr[ref];
    if (kind === 1) {
      const base = sizing === "compounding" ? bal : startingCapital;
      const perUnitRisk = t.risk_amount / t.size;
      let units = Math.floor((base * riskPct / 100) / perUnitRisk / STEP + 1e-9) * STEP;
      const mpu = t.entry_price * pointValue(t.instrument) / leverage;
      const free = bal - sumMargin();
      units = Math.min(units, Math.floor(Math.max(free, 0) / mpu / STEP + 1e-9) * STEP);
      if (units < STEP) { skipped.push({ id: t.id, reason: "below minimum size or insufficient margin" }); continue; }
      openUnits.set(ref, units); openMargin.set(ref, units * mpu);
      util.push(bal > 0 ? sumMargin() / bal : 0);
    } else {
      if (!openUnits.has(ref)) continue;
      const units = openUnits.get(ref);
      openUnits.delete(ref); openMargin.delete(ref);
      const pnl = t.net_pnl / t.size * units;
      flows.push([ts, bal, pnl, 0]);
      bal += pnl;
      executed.push({ id: t.id, entry_time: t.entry_time, exit_time: t.exit_time, units: r4(units), pnl: r4(pnl), r: t.realized_r,
        planned_rr: t.planned_rr, balance: r4(bal) });
      curve.push([ts, bal]);
    }
  }
  const pnl = executed.map((e) => e.pnl);
  const gp = pnl.filter((p) => p > 0).reduce((a, b) => a + b, 0);
  const gl = pnl.filter((p) => p < 0).reduce((a, b) => a + b, 0);
  const profit = bal - contributed;
  let peak = -Infinity, mdd = 0, mddPct = 0;
  for (const [, b] of curve) { peak = Math.max(peak, b); mdd = Math.max(mdd, peak - b); mddPct = Math.max(mddPct, (peak - b) / peak); }
  // time-weighted: chain each trade's P&L / balance before it, so deposits/withdrawals are not returns
  const periodReturns = (key) => { const m = new Map();
    for (const [ts, before, p] of flows) { const k = key(new Date(ts)); m.set(k, (m.get(k) ?? 1) * (before > 0 ? 1 + p / before : 1)); }
    return Object.fromEntries([...m].map(([k, g]) => [k, r4(100 * (g - 1))])); };
  const n = executed.length, avg = (a) => (a.length ? r4(a.reduce((x, y) => x + y, 0) / a.length) : null);
  return {
    disclaimer: "Historical simulation using recorded backtest trades and modelled costs. Not actual or guaranteed performance.",
    starting_balance: startingCapital, ending_balance: r4(bal), net_contributions: r4(contributed - startingCapital),
    total_profit: r4(profit), roi_pct: contributed ? r4(100 * profit / contributed) : null,
    trades_executed: n, trades_skipped: skipped.length, skipped: skipped.slice(0, 50),
    winning_trades: pnl.filter((p) => p > 0).length, losing_trades: pnl.filter((p) => p < 0).length,
    win_rate: n ? r4(pnl.filter((p) => p > 0).length / n) : null,
    avg_profit_per_trade: avg(pnl), avg_realized_r: avg(executed.map((e) => e.r)), avg_planned_rr: avg(executed.map((e) => e.planned_rr)),
    profit_factor: gl < 0 ? r4(gp / -gl) : null,
    max_drawdown: r4(mdd), max_drawdown_pct: r4(mddPct * 100),
    capital_utilisation_avg_pct: util.length ? Math.round(10000 * util.reduce((a, b) => a + b, 0) / util.length) / 100 : 0,
    capital_utilisation_max_pct: util.length ? Math.round(10000 * Math.max(...util)) / 100 : 0,
    monthly_returns_pct: periodReturns((d) => d.toISOString().slice(0, 7)),
    annual_returns_pct: periodReturns((d) => String(d.getUTCFullYear())),
    equity_curve: curve.map(([t, b]) => [new Date(t).toISOString(), r4(b)]),
    settings: { risk_pct: riskPct, sizing, cash_flows: cashFlows || [], start, end },
  };
}
