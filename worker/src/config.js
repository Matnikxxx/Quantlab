// Server-side configuration validation (mirror of engine/quantlab/config.py).
// The 1% risk-per-trade cap is enforced HERE, not only in the browser.
import SHARED from "../../shared/config_defaults.json";

export const LIMITS = SHARED.limits;
export const DEFAULTS = SHARED.defaults;
export const HARD_MAX_RISK = LIMITS.hard_max_risk_per_trade_pct;

const isObj = (v) => v && typeof v === "object" && !Array.isArray(v);

export function deepMerge(base, over) {
  const out = structuredClone(base);
  for (const [k, v] of Object.entries(over || {})) {
    out[k] = isObj(v) && isObj(out[k]) ? deepMerge(out[k], v) : structuredClone(v);
  }
  return out;
}

const TIME = /^([01]\d|2[0-3]):[0-5]\d$/;
const DATE = /^\d{4}-\d{2}-\d{2}$/;

function validTz(tz) {
  try { new Intl.DateTimeFormat("en-GB", { timeZone: tz }); return true; } catch { return false; }
}

export function validateConfig(input) {
  const e = [];
  if (!isObj(input)) return { errors: ["config must be an object"] };
  const known = new Set(Object.keys(DEFAULTS));
  for (const k of Object.keys(input)) if (!known.has(k)) e.push(`unknown setting '${k}'`);
  const c = deepMerge(DEFAULTS, input);
  const subset = (name, v, allowed) => {
    if (!Array.isArray(v) || !v.length) return e.push(`${name} must be a non-empty list`);
    const bad = v.filter((x) => !allowed.includes(x));
    if (bad.length) e.push(`${name}: unsupported values ${JSON.stringify(bad)}`);
    if (new Set(v).size !== v.length) e.push(`${name}: duplicate values`);
  };
  const num = (name, v, lo, hi, int = false) => {
    if (typeof v !== "number" || !Number.isFinite(v)) return e.push(`${name} must be a number`);
    if (int && !Number.isInteger(v)) e.push(`${name} must be an integer`);
    if (v < lo || v > hi) e.push(`${name} must be between ${lo} and ${hi} (got ${v})`);
  };
  const date = (name, v, nullable = true) => {
    if (v === null && nullable) return;
    if (typeof v !== "string" || !DATE.test(v) || isNaN(Date.parse(v))) e.push(`${name} must be an ISO date YYYY-MM-DD`);
  };
  subset("instruments", c.instruments, LIMITS.instruments);
  subset("timeframes", c.timeframes, LIMITS.timeframes);
  subset("sessions", c.sessions, LIMITS.sessions);
  if (!LIMITS.research_types.includes(c.research_type)) e.push(`research_type must be one of ${LIMITS.research_types}`);
  for (const [s, t] of Object.entries(c.session_times || {})) {
    if (!["london", "newyork", "asia"].includes(s)) { e.push(`unknown session '${s}'`); continue; }
    if (!validTz(t.tz)) e.push(`session_times.${s}.tz invalid timezone`);
    for (const k of ["start", "end"]) if (!TIME.test(String(t[k] || ""))) e.push(`session_times.${s}.${k} must be HH:MM`);
  }
  const cap = c.capital;
  num("capital.starting_capital", cap.starting_capital, 10, 10_000_000);
  num("capital.risk_per_trade_pct", cap.risk_per_trade_pct, 0.01, HARD_MAX_RISK);
  if (!LIMITS.sizing_models.includes(cap.sizing)) e.push("capital.sizing must be fixed or compounding");
  num("capital.max_positions", cap.max_positions, 1, 20, true);
  num("capital.max_total_risk_pct", cap.max_total_risk_pct, 0.01, 20);
  num("capital.max_drawdown_pct", cap.max_drawdown_pct, 1, 100);
  const r = c.research;
  date("research.history_start", r.history_start, false);
  for (const k of ["history_end", "backtest_start", "backtest_end"]) date(`research.${k}`, r[k]);
  if (!LIMITS.execution_timeframes.includes(r.execution_timeframe)) e.push("research.execution_timeframe invalid");
  if (!LIMITS.frequencies.includes(r.frequency)) e.push("research.frequency invalid");
  if (!LIMITS.data_refresh.includes(r.data_refresh)) e.push("research.data_refresh invalid");
  if (typeof r.force_fresh !== "boolean") e.push("research.force_fresh must be boolean");
  num("research.min_trades", r.min_trades, 5, 10000, true);
  num("research.oos_fraction", r.oos_fraction, 0.1, 0.6);
  num("research.walk_forward_folds", r.walk_forward_folds, 2, 12, true);
  num("research.max_candidates_per_category", r.max_candidates_per_category, 1, 500, true);
  const t = c.trading;
  for (const k of ["paper_enabled", "replay_enabled"]) if (typeof t[k] !== "boolean") e.push(`trading.${k} must be boolean`);
  if (!Array.isArray(t.approved_strategies) || !t.approved_strategies.every((x) => typeof x === "string" && x.length < 120))
    e.push("trading.approved_strategies must be a list of strategy ids");
  num("trading.monitoring_interval_min", t.monitoring_interval_min, 15, 1440, true);
  const x = c.execution;
  for (const k of ["spread_points", "slippage_points"])
    for (const sym of LIMITS.instruments) num(`execution.${k}.${sym}`, x[k]?.[sym], 0, 100);
  num("execution.commission_per_unit_per_side", x.commission_per_unit_per_side, 0, 100);
  num("execution.entry_delay_bars", x.entry_delay_bars, 0, 10, true);
  num("execution.limit_expiry_bars", x.limit_expiry_bars, 1, 500, true);
  num("execution.leverage", x.leverage, 1, 500);
  if (!["lower_tf_then_conservative", "conservative"].includes(x.ambiguity)) e.push("execution.ambiguity invalid");
  if (c.data?.provider && !["twelvedata", "dukascopy", "csv_import"].includes(c.data.provider)) e.push("data.provider must be twelvedata, dukascopy or csv_import");
  return e.length ? { errors: e } : { config: c };
}
