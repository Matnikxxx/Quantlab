// QuantLab dashboard. Talks only to the QuantLab Worker API with the dashboard (admin) token.
// It never holds a GitHub token or any broker credential: workflow dispatch happens server-side,
// and the platform has no live-trading capability at all.
import { simulate, PRESETS, HARD_MAX_RISK_PCT } from "./simulator.js";

// ------------------------------------------------------------------ utilities
const $ = (s, el = document) => el.querySelector(s);
const view = $("#view");
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (v, d = 2) => (v === null || v === undefined || Number.isNaN(Number(v)) ? "–" : Number(v).toLocaleString(undefined, { maximumFractionDigits: d, minimumFractionDigits: d }));
const pct = (v, d = 1) => (v === null || v === undefined ? "–" : `${num(v * 100, d)}%`);
const money = (v) => (v === null || v === undefined ? "–" : `$${num(v, 2)}`);
const cls = (v) => (v > 0 ? "good" : v < 0 ? "bad" : "");
const dt = (s) => (s ? String(s).replace("T", " ").slice(0, 16) : "–");
const badge = (s) => `<span class="badge s-${esc(s)}">${esc(s)}</span>`;
const card = (k, v, c = "") => `<div class="card"><div class="k">${esc(k)}</div><div class="v ${c}">${v}</div></div>`;
const toast = (msg, bad = false) => {
  const d = document.createElement("div"); d.textContent = msg; if (bad) d.className = "bad";
  $("#toast").append(d); setTimeout(() => d.remove(), 6000);
};
const settings = () => ({ url: (localStorage.getItem("ql_api") || window.QUANTLAB_API_URL || "").replace(/\/$/, ""), token: localStorage.getItem("ql_token") || "" });

async function api(path, opts = {}) {
  const { url, token } = settings();
  if (!url || !token) throw new Error("Set the API URL and dashboard token on the Settings page.");
  const res = await fetch(url + path, { ...opts, headers: { Authorization: `Bearer ${token}`, ...(opts.body ? { "content-type": "application/json" } : {}), ...(opts.headers || {}) } });
  if (opts.raw) { if (!res.ok) throw new Error(`HTTP ${res.status}`); return res; }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) { const e = new Error(data.error || `HTTP ${res.status}`); e.status = res.status; throw e; }
  return data;
}
const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body || {}) });
async function download(key, name) {
  const blob = await (await api(`/api/files/${key.split("/").map(encodeURIComponent).join("/")}?download=1`, { raw: true })).blob();
  const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: name || key.split("/").pop() });
  a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
const fileJson = async (key) => (await api(`/api/files/${key.split("/").map(encodeURIComponent).join("/")}`, { raw: true })).json();

// ------------------------------------------------------------------ charts (plain SVG)
function lineChart(series, { h = 220, fmt = (v) => num(v, 0) } = {}) {
  // series: [{name, color, points:[[isoTime, value]]}]
  const pts = series.flatMap((s) => s.points);
  if (pts.length < 2) return `<p class="muted">Not enough data to chart.</p>`;
  const W = 900, H = h, L = 56, R = 10, T = 10, B = 24;
  const xs = pts.map((p) => +new Date(p[0])), ys = pts.map((p) => +p[1]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs) || x0 + 1, y0 = Math.min(...ys), y1 = Math.max(...ys);
  const pad = (y1 - y0) * 0.05 || 1;
  const X = (t) => L + ((+new Date(t) - x0) / (x1 - x0 || 1)) * (W - L - R), Y = (v) => T + (1 - (v - (y0 - pad)) / (y1 - y0 + 2 * pad)) * (H - T - B);
  const grid = [0, 0.25, 0.5, 0.75, 1].map((f) => { const v = y0 - pad + f * (y1 - y0 + 2 * pad); return `<line x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" stroke="#262c35"/><text x="${L - 6}" y="${Y(v) + 3}" text-anchor="end">${esc(fmt(v))}</text>`; }).join("");
  const xl = [0, 0.5, 1].map((f) => { const t = x0 + f * (x1 - x0); return `<text x="${L + f * (W - L - R)}" y="${H - 6}" text-anchor="${f === 0 ? "start" : f === 1 ? "end" : "middle"}">${new Date(t).toISOString().slice(0, 10)}</text>`; }).join("");
  const lines = series.map((s) => `<polyline fill="none" stroke="${s.color}" stroke-width="1.6" points="${s.points.map((p) => `${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join(" ")}"><title>${esc(s.name)}</title></polyline>`).join("");
  const legend = series.length > 1 ? `<div class="small">${series.map((s) => `<span style="color:${s.color}">■</span> ${esc(s.name)}`).join(" &nbsp; ")}</div>` : "";
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(series.map((s) => s.name).join(", "))} chart">${grid}${xl}${lines}</svg>${legend}`;
}
function barChart(obj, { h = 160 } = {}) {
  const ks = Object.keys(obj || {}); if (!ks.length) return `<p class="muted">No data.</p>`;
  const W = 900, H = h, L = 40, B = 22, vs = ks.map((k) => +obj[k] || 0), m = Math.max(...vs.map(Math.abs), 1e-9);
  const bw = (W - L) / ks.length, Y0 = (H - B) / 2;
  const bars = ks.map((k, i) => { const v = vs[i], bh = (Math.abs(v) / m) * (Y0 - 4);
    return `<rect x="${L + i * bw + 1}" y="${v >= 0 ? Y0 - bh : Y0}" width="${Math.max(bw - 2, 1)}" height="${bh}" fill="${v >= 0 ? "#3fb47c" : "#e5534b"}"><title>${esc(k)}: ${num(v)}%</title></rect>`; }).join("");
  const labels = ks.map((k, i) => (ks.length <= 24 || i % Math.ceil(ks.length / 24) === 0 ? `<text x="${L + i * bw + bw / 2}" y="${H - 6}" text-anchor="middle">${esc(k.slice(2))}</text>` : "")).join("");
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="returns by period"><line x1="${L}" x2="${W}" y1="${Y0}" y2="${Y0}" stroke="#262c35"/>${bars}${labels}</svg>`;
}
function candleChart(candles, marks = [], upto = candles.length) {
  const c = candles.slice(0, upto); if (!c.length) return `<p class="muted">No candles.</p>`;
  const W = 900, H = 320, L = 60, T = 8, B = 20, n = candles.length;
  const lo = Math.min(...candles.map((x) => x[3])), hi = Math.max(...candles.map((x) => x[2])), pad = (hi - lo) * 0.04 || 1;
  const Y = (v) => T + (1 - (v - lo + pad) / (hi - lo + 2 * pad)) * (H - T - B), cw = (W - L) / n;
  const body = c.map(([t, o, h, l, cl], i) => { const x = L + i * cw + cw / 2, up = cl >= o, col = up ? "#3fb47c" : "#e5534b";
    return `<line x1="${x}" x2="${x}" y1="${Y(h)}" y2="${Y(l)}" stroke="${col}"/><rect x="${x - Math.max(cw * 0.35, 0.5)}" y="${Y(Math.max(o, cl))}" width="${Math.max(cw * 0.7, 1)}" height="${Math.max(Math.abs(Y(o) - Y(cl)), 1)}" fill="${col}"><title>${esc(dt(t))} O ${o} H ${h} L ${l} C ${cl}</title></rect>`; }).join("");
  const idx = (t) => { const ms = +new Date(t); let k = candles.findIndex((x) => +new Date(x[0]) > ms); return (k === -1 ? n : k) - 1; };
  const mk = marks.filter((m) => idx(m.time) < upto && m.price != null).map((m) => { const i = Math.max(idx(m.time), 0), x = L + i * cw + cw / 2;
    return `<circle cx="${x}" cy="${Y(m.price)}" r="4" fill="${m.color}"><title>${esc(m.label)}</title></circle>`; }).join("");
  const axis = [lo, (lo + hi) / 2, hi].map((v) => `<text x="${L - 6}" y="${Y(v) + 3}" text-anchor="end">${num(v, 1)}</text>`).join("");
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="candlestick chart">${axis}${body}${mk}</svg>`;
}

// ------------------------------------------------------------------ shared fragments
function metricCards(m) {
  if (!m || !m.total_trades) return `<p class="muted">No trades.</p>`;
  return `<div class="grid">${[
    ["Trades", m.total_trades], ["Win rate", pct(m.win_rate)], ["Loss rate", pct(m.loss_rate)],
    ["Expectancy (R)", num(m.expectancy_r, 3), cls(m.expectancy_r)], ["Profit factor", num(m.profit_factor)],
    ["Net profit", money(m.net_profit), cls(m.net_profit)], ["ROI", `${num(m.roi_pct)}%`, cls(m.roi_pct)],
    ["Max drawdown", `${num(m.max_drawdown_pct)}%`], ["Avg planned R:R (target)", num(m.avg_planned_rr)],
    ["Avg realised R (actual)", num(m.avg_realized_r, 3), cls(m.avg_realized_r)], ["Payoff ratio (avg win/avg loss $)", num(m.payoff_ratio)],
    ["Avg win / loss", `${money(m.avg_win)} / ${money(m.avg_loss)}`], ["Max consec. W / L", `${m.max_consecutive_wins ?? "–"} / ${m.max_consecutive_losses ?? "–"}`],
    ["Sharpe (daily, ann.)", num(m.sharpe_daily_annualised)], ["SQN", num(m.sqn)], ["Avg holding", `${num(m.avg_holding_minutes, 0)} min`],
    ["Total costs", money(m.total_costs)],
  ].map(([k, v, c]) => card(k, v, c)).join("")}</div>
  <p class="small muted">Planned R:R is the strategy's target reward:risk at entry. Realised R is what trades actually returned after partial exits, stops and costs. They are different numbers.</p>`;
}
function table(rows, cols, { click } = {}) {
  if (!rows?.length) return `<p class="muted">Nothing yet.</p>`;
  return `<table><thead><tr>${cols.map((c) => `<th>${esc(c[0])}</th>`).join("")}</tr></thead><tbody>${rows.map((r, i) =>
    `<tr ${click ? `class="click" data-i="${i}"` : ""}>${cols.map((c) => `<td class="${c[2] || ""}">${c[1](r)}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
}
const tradeCols = [["Entry", (t) => dt(t.entry_time)], ["Strategy", (t) => esc(t.strategy_id)], ["Inst.", (t) => esc(t.instrument)],
  ["Dir", (t) => esc(t.direction)], ["Entry px", (t) => num(t.entry_price)], ["Exit px", (t) => num(t.exit_price)], ["Size", (t) => num(t.size)],
  ["Planned R:R", (t) => num(t.planned_rr)], ["Realised R", (t) => `<span class="${cls(t.realized_r)}">${num(t.realized_r, 2)}</span>`],
  ["Net P&L", (t) => `<span class="${cls(t.net_pnl)}">${money(t.net_pnl)}</span>`], ["Exit", (t) => esc(t.exit_reason)], ["Session", (t) => esc(t.session)]];
function tradeDetail(t) {
  return `<div class="panel"><h3>Trade ${esc(t.id)}</h3><div class="grid">${[["Signal", dt(t.signal_time)], ["Entry", dt(t.entry_time)], ["Exit", dt(t.exit_time)],
    ["Stop", num(t.stop_loss)], ["Targets", esc((t.take_profits || []).map((x) => num(x)).join(", "))], ["Risk", money(t.risk_amount)],
    ["Gross P&L", money(t.gross_pnl)], ["Spread", money(t.spread_cost)], ["Slippage", money(t.slippage_cost)], ["Fees", money(t.fees)],
    ["% of equity", `${num(t.pnl_pct_equity)}%`], ["Holding", `${num(t.holding_minutes, 0)} min`], ["Outcome", esc(t.execution_outcome)],
    ["Ambiguity", esc(t.ambiguity)]].map(([k, v]) => card(k, v)).join("")}</div>
    <p><b>Why entered:</b> ${esc(t.entry_explanation)}</p><p><b>Why exited:</b> ${esc(t.exit_explanation)}</p>
    ${t.partials?.length ? `<p><b>Partial exits:</b> ${esc(JSON.stringify(t.partials))}</p>` : ""}</div>`;
}
function bindRows(el, rows, fn) { el.querySelectorAll("tr.click").forEach((tr) => tr.addEventListener("click", () => fn(rows[+tr.dataset.i]))); }
async function dispatchUI(type, inputs) {
  try {
    const r = await post(`/api/workflows/${type}/dispatch`, { inputs });
    toast(`Started ${type}: ${r.request_id}${r.github_run_id ? ` (GitHub run ${r.github_run_id})` : ""}`);
    return r;
  } catch (e) { toast(`${type} not started: ${e.message}`, true); }
}
const formData = (form) => Object.fromEntries([...new FormData(form)].filter(([, v]) => v !== ""));
const INST = ["NAS100", "US30", "US500", "EURUSD", "GBPUSD", "XAUUSD"];
const sel = (name, opts, v) => `<select name="${name}">${opts.map((o) => `<option ${o === v ? "selected" : ""}>${o}</option>`).join("")}</select>`;

// ------------------------------------------------------------------ pages
const pages = {
  async overview() {
    const o = await api("/api/overview");
    const st = o.paper?.state, eq = o.equity || [];
    const last = eq[eq.length - 1];
    const lastRun = o.last_paper_run;
    view.innerHTML = `<h1>Overview</h1><p class="muted">Config v${o.config_version}. Paper trading is ${o.paper_enabled ? `<b class="good">enabled</b>` : "<b>disabled</b>"}.
      Paper trading runs on a schedule (GitHub Actions), not continuously. ${lastRun ? `Last paper pass: ${dt(lastRun.updated_at)} (${esc(lastRun.status)}).` : "No paper pass has run yet."}</p>
      <div class="grid">${card("Starting capital", money(o.starting_capital))}${card("Paper balance", money(st?.balance ?? o.starting_capital))}
      ${card("Paper equity", money(last?.equity ?? st?.balance ?? o.starting_capital))}${card("Open positions", st?.positions?.length ?? 0)}
      ${card("Strategies validated", o.strategy_counts?.validated ?? 0)}${card("Approved", o.strategy_counts?.approved ?? 0)}${card("Rejected", o.strategy_counts?.rejected ?? 0)}</div>
      <h2>Paper equity</h2><div class="panel">${lineChart([{ name: "equity", color: "#4c9aff", points: eq.map((e) => [e.time, e.equity]) }, { name: "balance", color: "#8b95a3", points: eq.map((e) => [e.time, e.balance]) }])}</div>
      <h2>Best validated strategy (by out-of-sample expectancy)</h2><div class="panel">${o.best_strategy ? `<a href="#/strategies/${encodeURIComponent(o.best_strategy.id)}">${esc(o.best_strategy.name)}</a> ${badge(o.best_strategy.status)} <span class="muted">${esc(o.best_strategy.category)}</span> · OOS trades ${o.best_strategy.oos?.total_trades ?? "–"}, expectancy ${num(o.best_strategy.oos?.expectancy_r, 3)} R, PF ${num(o.best_strategy.oos?.profit_factor)}` : `<span class="muted">No strategy has passed validation yet.</span>`}</div>
      <h2>Latest research</h2><div class="panel">${o.latest_research ? `${esc(o.latest_research.id)} · ${dt(o.latest_research.created_at)} · ${num(o.latest_research.candles_processed, 0)} candles · ${o.latest_research.validated?.length ?? 0} validated<p class="small">${esc(o.latest_research.summary_text)}</p>` : `<span class="muted">No research run yet.</span>`}</div>
      <h2>Data coverage</h2><div class="panel">${table(o.coverage, [["Source", (c) => esc(c.id)], ["From", (c) => dt(c.first)], ["To", (c) => dt(c.last)], ["1m candles", (c) => num(c.rows_1m, 0)], ["Volume", (c) => esc(c.volume_type)], ["Months", (c) => esc(c.months)], ["Complete months", (c) => esc(c.complete_months)]])}</div>
      <h2>Recent paper trades</h2><div class="panel">${table(o.recent_trades, tradeCols)}</div>
      <h2>Recent workflows</h2><div class="panel">${wfTable(o.workflows)}</div>`;
  },

  async research() {
    const [runs, strat] = await Promise.all([api("/api/records/research_runs?limit=20"), api("/api/strategies?limit=500")]);
    const cats = { ict: "ICT concept research", independent: "Independent AI discovery", hybrid: "Deep top-down (bias + entry models)" };
    view.innerHTML = `<h1>AI Research Lab</h1><p class="muted">Research runs on GitHub Actions. Candidates are generated, screened in-sample, then validated out-of-sample, walk-forward, across regimes, with cost stress and multiple-testing correction. Nothing is approved automatically.</p>
      <div class="panel"><form id="rf" class="row">
        <label>Instruments<input name="instruments" value="NAS100,US30,US500,EURUSD,GBPUSD,XAUUSD"></label>
        <label>Research type${sel("research_type", ["all", "ict", "independent", "hybrid"], "all")}</label>
        <label>Entry timeframe${sel("execution_tf", ["", "1m", "5m", "15m", "30m", "1h"], "")}</label>
        <label>Timeframes<input name="timeframes" placeholder="config default"></label>
        <label>Sessions${sel("sessions", ["", "london", "newyork", "london,newyork"], "")}</label>
        <label>History start<input name="history_start" type="date"></label>
        <label>Risk % (≤1)<input name="risk_pct" type="number" step="0.01" min="0.01" max="1"></label>
        <label>Force fresh${sel("force_fresh", ["false", "true"], "false")}</label>
        <button class="primary">Run research</button></form>
        <p class="small muted">These are one-off overrides for this run only; they do not change saved settings.</p></div>
      <div class="tabs">${Object.entries(cats).map(([k, v], i) => `<button data-c="${k}" class="${i ? "" : "on"}">${v}</button>`).join("")}</div><div id="cat"></div>
      <h2>Research runs</h2><div class="panel" id="runs">${table(runs.records, [["Run", (r) => esc(r.id)], ["When", (r) => dt(r.created_at)], ["Candles", (r) => num(r.candles_processed, 0)],
        ["Instruments", (r) => esc((r.instruments || []).join(", "))], ["Validated", (r) => r.validated?.length ?? 0], ["Rejected", (r) => r.rejected_count],
        ["LLM", (r) => (r.llm_used ? "yes" : "no")], ["Summary", (r) => esc(r.summary_text), "wrap"]], { click: true })}</div>`;
    $("#rf").onsubmit = async (e) => { e.preventDefault(); await dispatchUI("research", formData(e.target)); };
    const showCat = (c) => {
      const rows = strat.records.filter((s) => s.category === c);
      $("#cat").innerHTML = `<div class="panel">${strategyTable(rows)}</div>`;
      bindRows($("#cat"), rows, (s) => (location.hash = `#/strategies/${encodeURIComponent(s.id)}`));
    };
    view.querySelectorAll(".tabs button").forEach((b) => (b.onclick = () => { view.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("on", x === b)); showCat(b.dataset.c); }));
    showCat("ict");
    bindRows($("#runs"), runs.records, async (r) => {
      const md = await (await api(`/api/files/${r.report_md_key.split("/").map(encodeURIComponent).join("/")}`, { raw: true })).text();
      $("#runs").insertAdjacentHTML("beforeend", `<h3>${esc(r.id)}</h3><pre>${esc(md)}</pre>`);
    });
  },

  async strategies(id) {
    if (id) return strategyPage(id);
    const s = await api("/api/strategies?limit=500");
    view.innerHTML = `<h1>Strategy Centre</h1><p class="muted">Ranked by out-of-sample expectancy, then Sharpe. Win rate alone is not a ranking criterion. Tick strategies to compare.</p>
      <div class="row"><label>Status${sel("st", ["all", "validated", "approved", "rejected", "retired"], "all")}</label><label>Category${sel("cat", ["all", "ict", "independent", "hybrid"], "all")}</label><button id="cmp">Compare selected</button></div>
      <div class="panel" id="list"></div><div id="compare"></div>`;
    const draw = () => {
      const st = $("[name=st]").value, cat = $("[name=cat]").value;
      const rows = s.records.filter((r) => (st === "all" || r.status === st) && (cat === "all" || r.category === cat));
      $("#list").innerHTML = strategyTable(rows, true);
      bindRows($("#list"), rows, (r) => (location.hash = `#/strategies/${encodeURIComponent(r.id)}`));
      $("#list").querySelectorAll("input[type=checkbox]").forEach((c) => c.addEventListener("click", (e) => e.stopPropagation()));
    };
    view.querySelectorAll("select").forEach((x) => (x.onchange = draw)); draw();
    $("#cmp").onclick = () => {
      const ids = [...view.querySelectorAll("input.pick:checked")].map((c) => c.value);
      const rows = s.records.filter((r) => ids.includes(r.id));
      if (rows.length < 2) return toast("Select at least two strategies.", true);
      const keys = [["OOS trades", (r) => r.validation?.out_of_sample?.total_trades], ["OOS expectancy R", (r) => num(r.validation?.out_of_sample?.expectancy_r, 3)],
        ["OOS profit factor", (r) => num(r.validation?.out_of_sample?.profit_factor)], ["OOS max DD %", (r) => num(r.validation?.out_of_sample?.max_drawdown_pct)],
        ["Walk-forward positive", (r) => pct(r.validation?.walk_forward?.positive_fraction, 0)], ["All-sample Sharpe", (r) => num(r.metrics?.sharpe_daily_annualised)],
        ["All-sample trades", (r) => r.metrics?.total_trades], ["Win rate", (r) => pct(r.metrics?.win_rate)], ["Avg planned R:R", (r) => num(r.metrics?.avg_planned_rr)],
        ["Avg realised R", (r) => num(r.metrics?.avg_realized_r, 3)], ["Net profit", (r) => money(r.metrics?.net_profit)], ["Status", (r) => badge(r.status)]];
      $("#compare").innerHTML = `<h2>Comparison</h2><div class="panel"><table><tr><th></th>${rows.map((r) => `<th>${esc(r.name)}</th>`).join("")}</tr>${keys.map(([k, f]) => `<tr><td>${esc(k)}</td>${rows.map((r) => `<td>${f(r) ?? "–"}</td>`).join("")}</tr>`).join("")}</table></div>`;
    };
  },

  async simulator() {
    const s = await api("/api/strategies?limit=500");
    const opts = s.records.filter((r) => r.trades_key && r.metrics?.total_trades);
    view.innerHTML = `<h1>Investment Simulator</h1><div class="notice">Historical simulation that replays each strategy's <b>actual recorded trade sequence</b> with your capital, risk and cash flows. It is not actual or guaranteed performance. Risk per trade is capped at ${HARD_MAX_RISK_PCT}%.</div>
      <div class="panel"><form id="sf" class="row">
        <label>Strategy<select name="sid">${opts.map((r) => `<option value="${esc(r.id)}">${esc(r.name)} (${esc(r.status)})</option>`).join("")}</select></label>
        <label>Starting capital<select name="preset">${PRESETS.map((p) => `<option ${p === 1000 ? "selected" : ""}>${p}</option>`).join("")}<option value="custom">custom</option></select></label>
        <label>Custom amount<input name="custom" type="number" min="10" step="1" placeholder="e.g. 2500"></label>
        <label>Risk % per trade<input name="risk" type="number" min="0.01" max="${HARD_MAX_RISK_PCT}" step="0.01" value="1"></label>
        <label>Sizing${sel("sizing", ["compounding", "fixed"], "compounding")}</label>
        <label>From<input name="start" type="date"></label><label>To<input name="end" type="date"></label>
        <label>Monthly deposit<input name="dep" type="number" min="0" step="1" value="0"></label>
        <label>Monthly withdrawal<input name="wd" type="number" min="0" step="1" value="0"></label>
        <button class="primary">Simulate</button></form></div><div id="out"></div>`;
    if (!opts.length) $("#out").innerHTML = `<p class="muted">No backtested strategies yet. Run research first.</p>`;
    const cache = {};
    $("#sf").onsubmit = async (e) => {
      e.preventDefault();
      const f = formData(e.target), rec = opts.find((r) => r.id === f.sid);
      const cap = f.preset === "custom" ? Number(f.custom) : Number(f.preset), risk = Number(f.risk);
      if (!(cap > 0)) return toast("Enter a positive starting capital.", true);
      if (!(risk > 0 && risk <= HARD_MAX_RISK_PCT)) return toast(`Risk must be between 0 and ${HARD_MAX_RISK_PCT}%.`, true);
      const trades = cache[rec.trades_key] ||= await fileJson(rec.trades_key);
      const flows = [];
      if (trades.length && (Number(f.dep) || Number(f.wd))) {
        const a = new Date((f.start || trades[0].entry_time).slice(0, 7) + "-01T00:00:00Z"), b = new Date(f.end || trades[trades.length - 1].exit_time);
        for (let d = new Date(Date.UTC(a.getUTCFullYear(), a.getUTCMonth() + 1, 1)); d <= b; d = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1))) {
          const amt = (Number(f.dep) || 0) - (Number(f.wd) || 0);
          if (amt) flows.push({ date: d.toISOString().slice(0, 10), amount: amt });
        }
      }
      let r;
      try { r = simulate(trades, cap, risk, f.sizing, flows, f.start || null, f.end || null); } catch (err) { return toast(err.message, true); }
      $("#out").innerHTML = `<div class="grid">${[["Starting balance", money(r.starting_balance)], ["Ending balance", money(r.ending_balance), cls(r.total_profit)],
        ["Total profit", money(r.total_profit), cls(r.total_profit)], ["ROI on contributions", `${num(r.roi_pct)}%`, cls(r.roi_pct)], ["Net deposits", money(r.net_contributions)],
        ["Trades executed", r.trades_executed], ["Trades skipped", r.trades_skipped], ["Win / loss", `${r.winning_trades} / ${r.losing_trades}`],
        ["Win rate", pct(r.win_rate)], ["Avg profit/trade", money(r.avg_profit_per_trade)], ["Avg planned R:R", num(r.avg_planned_rr)], ["Avg realised R", num(r.avg_realized_r, 3)],
        ["Profit factor", num(r.profit_factor)], ["Max drawdown", `${money(r.max_drawdown)} (${num(r.max_drawdown_pct)}%)`],
        ["Capital utilisation avg / max", `${num(r.capital_utilisation_avg_pct)}% / ${num(r.capital_utilisation_max_pct)}%`]].map(([k, v, c]) => card(k, v, c)).join("")}</div>
        <h2>Balance</h2><div class="panel">${lineChart([{ name: "balance", color: "#4c9aff", points: r.equity_curve }])}</div>
        <h2>Monthly returns (%)</h2><div class="panel">${barChart(r.monthly_returns_pct)}</div>
        <h2>Annual returns (%)</h2><div class="panel">${table(Object.entries(r.annual_returns_pct), [["Year", (x) => esc(x[0])], ["Return", (x) => `<span class="${cls(x[1])}">${num(x[1])}%</span>`]])}</div>
        ${r.skipped.length ? `<h2>Skipped</h2><div class="panel">${table(r.skipped, [["Trade / cash flow", (x) => esc(x.id || JSON.stringify(x.cash_flow))], ["Reason", (x) => esc(x.reason)]])}</div>` : ""}
        <p class="small muted">${esc(r.disclaimer)}</p>`;
    };
  },

  async paper() {
    const [p, cfg, trades, wf] = await Promise.all([api("/api/paper"), api("/api/config"), api("/api/trades?mode=paper&limit=50"), api("/api/workflows?limit=30")]);
    const st = p.state, on = cfg.config.trading.paper_enabled, approved = cfg.config.trading.approved_strategies;
    const lastRun = wf.runs.find((r) => r.workflow === "paper");
    view.innerHTML = `<h1>Paper Trading</h1>
      <div class="notice">Simulated orders only. There is no broker connection and no live-trading mode. Paper passes run every ${cfg.config.trading.monitoring_interval_min} minutes during configured sessions via GitHub Actions; scheduled runs can start late, so this is periodic polling, not continuous monitoring.</div>
      <div class="row"><span>Status: ${on ? `<b class="good">enabled</b>` : `<b>disabled</b>${st?.positions?.length ? " (winding down: open positions are still managed, no new entries)" : ""}`}</span>
        <button id="start" class="primary" ${on ? "disabled" : ""}>Start paper trading</button><button id="stop" class="danger" ${on ? "" : "disabled"}>Stop paper trading</button>
        <button id="now">Run a pass now</button></div>
      <p class="small muted">Approved strategies traded: ${approved.length ? approved.map(esc).join(", ") : "none. Approve a validated strategy in the Strategy Centre first."}<br>
        Last pass: ${lastRun ? `${dt(lastRun.updated_at)} ${badge(lastRun.status)} ${lastRun.error ? esc(lastRun.error) : ""}` : "never"} · State version ${p.version} · updated ${dt(p.updated_at)}</p>
      <div class="grid">${card("Balance", money(st?.balance ?? cfg.config.capital.starting_capital))}${card("Peak", money(st?.peak))}${card("Open positions", st?.positions?.length ?? 0)}${card("Pending orders", st?.pending?.length ?? 0)}${card("Drawdown halt", st?.halted ? "YES" : "no", st?.halted ? "bad" : "")}</div>
      <h2>Equity</h2><div class="panel">${lineChart([{ name: "equity", color: "#4c9aff", points: p.equity.map((e) => [e.time, e.equity]) }, { name: "balance", color: "#8b95a3", points: p.equity.map((e) => [e.time, e.balance]) }])}</div>
      <h2>Open positions</h2><div class="panel">${table(st?.positions || [], [["Strategy", (x) => esc(x.stream)], ["Dir", (x) => (x.dir > 0 ? "long" : "short")], ["Entry", (x) => num(x.entry)], ["Since", (x) => dt(x.entry_bar_time)],
        ["Stop", (x) => num(x.stop)], ["Targets", (x) => esc(x.targets.map((t) => `${num(t.price)}${t.done ? "✓" : ""}`).join(", "))], ["Units", (x) => num(x.units)], ["Open risk", (x) => money(x.open_risk)], ["Last close", (x) => num(x.last_close)]])}</div>
      <h2>Pending orders</h2><div class="panel">${table(st?.pending || [], [["Order", (x) => esc(x.id)], ["Type", (x) => esc(x.type)], ["Signal", (x) => dt(x.signal_time)], ["Limit", (x) => num(x.limit)]])}</div>
      <h2>Paper trades</h2><div class="panel" id="pt">${table(trades.records, tradeCols, { click: true })}</div>`;
    bindRows($("#pt"), trades.records, (t) => $("#pt").insertAdjacentHTML("beforeend", tradeDetail(t)));
    $("#start").onclick = async () => {
      if (!confirm("Start PAPER trading with the approved strategies? (Simulated only; no real orders exist in this system.)")) return;
      try { const r = await post("/api/paper/start"); toast(r.run?.error ? `Enabled, but first pass not started: ${r.run.error}` : "Paper trading enabled."); pages.paper(); } catch (e) { toast(e.message, true); }
    };
    $("#stop").onclick = async () => { try { await post("/api/paper/stop"); toast("Paper trading disabled. Open positions will be managed until they close."); pages.paper(); } catch (e) { toast(e.message, true); } };
    $("#now").onclick = () => dispatchUI("paper", {});
  },

  async replay(id) {
    const [reps, strat] = await Promise.all([api("/api/records/replays?limit=50"), api("/api/strategies?limit=500")]);
    view.innerHTML = `<h1>Historical Replay</h1><p class="muted">Replays one session bar by bar with only the data available at each bar (no future leakage), and explains entries, exits and missed setups.</p>
      <div class="panel"><form id="rp" class="row">
        <label>Strategy<select name="strategy">${strat.records.map((r) => `<option value="${esc(r.id)}">${esc(r.name)} (${esc(r.status)})</option>`).join("")}</select></label>
        <label>Instrument${sel("instrument", INST, "NAS100")}</label><label>Date<input name="date" type="date" required></label>
        <label>Session${sel("session", ["newyork", "london", "both"], "newyork")}</label><label>Display TF${sel("display_tf", ["5m", "1m", "15m", "30m", "1h"], "5m")}</label>
        <button class="primary">Generate replay</button></form></div>
      <div class="panel" id="rl">${table(reps.records, [["Created", (r) => dt(r.created_at)], ["Strategy", (r) => esc(r.strategy_id)], ["Inst.", (r) => esc(r.instrument)], ["Date", (r) => esc(r.date)],
        ["Session", (r) => esc(r.session)], ["Result", (r) => badge(r.status)], ["Explanation", (r) => esc(r.explanation), "wrap"]], { click: true })}</div><div id="player"></div>`;
    $("#rp").onsubmit = async (e) => { e.preventDefault(); await dispatchUI("replay", formData(e.target)); };
    bindRows($("#rl"), reps.records, (r) => player(r));
    if (id) { const r = reps.records.find((x) => x.id === id); if (r) player(r); }
  },

  async journal() {
    view.innerHTML = `<h1>Trade Journal</h1><form id="jf" class="row">
      <label>Mode${sel("mode", ["paper", "backtest", "replay", ""], "paper")}</label><label>Strategy<input name="strategy_id"></label>
      <label>Instrument${sel("instrument", ["", ...INST], "")}</label><label>Outcome${sel("outcome", ["", "win", "loss"], "")}</label>
      <label>From<input name="from" type="date"></label><label>To<input name="to" type="date"></label><label>Search<input name="q"></label>
      <button class="primary">Filter</button><button type="button" id="csv">Download CSV</button></form><div class="panel" id="jt"></div><div class="row" id="pg"></div>`;
    let offset = 0;
    const load = async () => {
      const q = new URLSearchParams({ ...formData($("#jf")), limit: "100", offset: String(offset) });
      const r = await api(`/api/trades?${q}`);
      $("#jt").innerHTML = `<p class="small muted">${r.total} trade(s)</p>${table(r.records, tradeCols, { click: true })}`;
      bindRows($("#jt"), r.records, (t) => $("#jt").insertAdjacentHTML("afterbegin", tradeDetail(t)));
      $("#pg").innerHTML = `${offset ? `<button id="prev">Previous</button>` : ""}${offset + 100 < r.total ? `<button id="next">Next</button>` : ""}`;
      $("#prev")?.addEventListener("click", () => { offset -= 100; load(); }); $("#next")?.addEventListener("click", () => { offset += 100; load(); });
    };
    $("#jf").onsubmit = (e) => { e.preventDefault(); offset = 0; load(); };
    $("#csv").onclick = async () => {
      const blob = await (await api(`/api/trades.csv?${new URLSearchParams(formData($("#jf")))}`, { raw: true })).blob();
      const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: "trades.csv" }); a.click();
    };
    load();
  },

  async reports() {
    const r = await api("/api/records/reports?limit=200");
    view.innerHTML = `<h1>Research Reports</h1><div class="panel"><form id="gf" class="row">
        <label>Report${sel("kind", ["all", "trades", "strategies", "compare", "simulation"], "all")}</label><label>Strategies<input name="strategies" placeholder="approved or ids"></label>
        <label>Sizing${sel("sizing", ["compounding", "fixed"], "compounding")}</label><label>Capital<input name="capital" type="number" min="10"></label>
        <label>Risk % (≤1)<input name="risk_pct" type="number" step="0.01" min="0.01" max="1"></label><button class="primary">Generate</button></form></div>
      <div class="panel" id="rt">${table(r.records, [["Created", (x) => dt(x.created_at)], ["Kind", (x) => esc(x.kind)], ["Title", (x) => esc(x.title), "wrap"], ["", (x) => `<button data-k="${esc(x.key)}">Download</button>`]])}</div>`;
    $("#gf").onsubmit = async (e) => { e.preventDefault(); await dispatchUI("report", formData(e.target)); };
    view.querySelectorAll("button[data-k]").forEach((b) => (b.onclick = () => download(b.dataset.k).catch((e) => toast(e.message, true))));
  },

  async workflows() {
    const r = await api("/api/workflows?limit=100");
    view.innerHTML = `<h1>Workflow Monitor</h1><p class="muted">Status is reconciled with the GitHub Actions API on each refresh. Logs live on GitHub.</p>
      <div class="panel"><h3>Data collection</h3><form id="cf" class="row"><label>Instruments<input name="instruments" value="NAS100,US30,US500,EURUSD,GBPUSD,XAUUSD"></label>
        <label>Start<input name="start" type="date"></label><label>End<input name="end" type="date"></label><label>Max days<input name="max_days" type="number" min="1" max="9999"></label><button class="primary">Collect data</button></form>
        <h3>Backtest</h3><form id="bf" class="row"><label>Strategies<input name="strategies" value="approved"></label><label>Instruments<input name="instruments"></label>
        <label>Risk % (≤1)<input name="risk_pct" type="number" step="0.01" min="0.01" max="1"></label><label>Capital<input name="capital" type="number" min="10"></label><button class="primary">Backtest</button></form>
        <h3>Monthly research cycle</h3><form id="mf" class="row"><label>Research type${sel("research_type", ["all", "ict", "independent", "hybrid"], "all")}</label><button class="primary">Run monthly cycle</button></form></div>
      <div class="row"><button id="rf">Refresh</button></div><div class="panel" id="wt">${wfTable(r.runs, true)}</div><div id="wd"></div>`;
    $("#cf").onsubmit = async (e) => { e.preventDefault(); await dispatchUI("collect", formData(e.target)); pages.workflows(); };
    $("#bf").onsubmit = async (e) => { e.preventDefault(); await dispatchUI("backtest", formData(e.target)); pages.workflows(); };
    $("#mf").onsubmit = async (e) => { e.preventDefault(); await dispatchUI("monthly", formData(e.target)); pages.workflows(); };
    $("#rf").onclick = () => pages.workflows();
    bindRows($("#wt"), r.runs, async (run) => {
      const d = await api(`/api/workflows/${encodeURIComponent(run.request_id)}`);
      $("#wd").innerHTML = `<div class="panel"><h3>${esc(run.request_id)}</h3><pre>${esc(JSON.stringify(d.run, null, 2))}</pre>${d.events.length ? `<h3>Events</h3><pre>${esc(JSON.stringify(d.events, null, 2))}</pre>` : ""}</div>`;
    });
    view.querySelectorAll("button[data-cancel]").forEach((b) => (b.onclick = async (e) => {
      e.stopPropagation();
      if (!confirm(`Cancel ${b.dataset.cancel}?`)) return;
      try { await post(`/api/workflows/${encodeURIComponent(b.dataset.cancel)}/cancel`); toast("Cancelled."); pages.workflows(); } catch (err) { toast(err.message, true); }
    }));
  },

  async settings() {
    const { url, token } = settings();
    view.innerHTML = `<h1>Settings</h1><div class="panel"><h3>Connection</h3><form id="cn" class="row">
      <label>Worker API URL<input name="url" value="${esc(url)}" size="40" placeholder="https://quantlab-api.example.workers.dev"></label>
      <label>Dashboard token<input name="token" type="password" value="${esc(token)}" size="30" autocomplete="off"></label><button class="primary">Save</button></form>
      <p class="small muted">The dashboard token is stored in this browser's local storage. It only authorises the QuantLab API; it is not a GitHub or broker credential. GitHub access stays server-side in the Worker.</p></div><div id="cfg"></div>`;
    $("#cn").onsubmit = (e) => { e.preventDefault(); const f = new FormData(e.target); localStorage.setItem("ql_api", f.get("url").trim()); localStorage.setItem("ql_token", f.get("token").trim()); toast("Saved."); pages.settings(); };
    if (!url || !token) return;
    const [c, h] = await Promise.all([api("/api/config"), api("/api/config/history")]);
    const k = c.config;
    $("#cfg").innerHTML = `<div class="panel"><h3>Configuration (version ${c.version})</h3><form id="qf" class="row">
        <label>Starting capital<input name="cap" type="number" min="10" value="${k.capital.starting_capital}"></label>
        <label>Risk % per trade (max 1)<input name="risk" type="number" min="0.01" max="1" step="0.01" value="${k.capital.risk_per_trade_pct}"></label>
        <label>Sizing${sel("sizing", ["compounding", "fixed"], k.capital.sizing)}</label>
        <label>Max open positions<input name="maxpos" type="number" min="1" max="20" value="${k.capital.max_positions}"></label>
        <label>Max total risk %<input name="maxrisk" type="number" min="0.1" step="0.1" value="${k.capital.max_total_risk_pct}"></label>
        <label>Instruments<input name="inst" value="${esc(k.instruments.join(","))}"></label>
        <label>Sessions<input name="sess" value="${esc(k.sessions.join(","))}"></label>
        <label>Research type${sel("rtype", ["all", "ict", "independent", "hybrid"], k.research_type)}</label>
        <label>History start<input name="hs" type="date" value="${esc(k.research.history_start)}"></label>
        <label>Paper interval (min)<input name="iv" type="number" min="5" value="${k.trading.monitoring_interval_min}"></label>
        <label>Note<input name="note" placeholder="why this change"></label><button class="primary">Save new version</button></form>
        <h3>Full configuration (JSON)</h3><textarea id="raw" spellcheck="false">${esc(JSON.stringify(k, null, 2))}</textarea>
        <div class="row"><button id="val">Validate JSON</button><button id="saveraw" class="primary">Save JSON as new version</button></div>
        <p class="small muted">All changes are validated server-side (risk per trade can never exceed 1%). Every save creates a new version; nothing is overwritten.</p></div>
      <h2>Version history</h2><div class="panel">${table(h.versions, [["Version", (v) => v.version], ["Saved", (v) => dt(v.created_at)], ["Note", (v) => esc(v.note), "wrap"],
        ["", (v) => (v.version === c.version ? "current" : `<button data-v="${v.version}">Restore</button>`)]])}</div>`;
    const save = async (config, note) => { try { const r = await api("/api/config", { method: "PUT", body: JSON.stringify({ config, note }) }); toast(`Saved version ${r.version}.`); pages.settings(); } catch (e) { toast(e.message, true); } };
    $("#qf").onsubmit = (e) => {
      e.preventDefault(); const f = formData(e.target), n = structuredClone(k);
      Object.assign(n.capital, { starting_capital: +f.cap, risk_per_trade_pct: +f.risk, sizing: f.sizing, max_positions: +f.maxpos, max_total_risk_pct: +f.maxrisk });
      n.instruments = f.inst.split(",").map((x) => x.trim()).filter(Boolean); n.sessions = f.sess.split(",").map((x) => x.trim()).filter(Boolean);
      n.research_type = f.rtype; n.research.history_start = f.hs; n.trading.monitoring_interval_min = +f.iv;
      save(n, f.note || "settings form");
    };
    const parsed = () => { try { return JSON.parse($("#raw").value); } catch (e) { toast(`Invalid JSON: ${e.message}`, true); } };
    $("#val").onclick = async () => { const j = parsed(); if (!j) return; try { await post("/api/config/validate", { config: j }); toast("Valid."); } catch (e) { toast(e.message, true); } };
    $("#saveraw").onclick = () => { const j = parsed(); if (j) save(j, "JSON editor"); };
    view.querySelectorAll("button[data-v]").forEach((b) => (b.onclick = async () => {
      if (!confirm(`Restore configuration version ${b.dataset.v}? This creates a new version.`)) return;
      try { const r = await post("/api/config/restore", { version: +b.dataset.v }); toast(`Restored as version ${r.version}.`); pages.settings(); } catch (e) { toast(e.message, true); }
    }));
  },
};

function strategyTable(rows, pick = false) {
  const oos = (r) => r.validation?.out_of_sample || {};
  rows = [...rows].sort((a, b) => (oos(b).expectancy_r ?? -1e9) - (oos(a).expectancy_r ?? -1e9) || (b.metrics?.sharpe_daily_annualised ?? -1e9) - (a.metrics?.sharpe_daily_annualised ?? -1e9));
  return table(rows, [...(pick ? [["", (r) => `<input type="checkbox" class="pick" value="${esc(r.id)}" aria-label="select ${esc(r.name)}">`]] : []),
    ["Strategy", (r) => esc(r.name)], ["Version", (r) => `v${r.version}`], ["Category", (r) => esc(r.category)], ["Status", (r) => badge(r.status)],
    ["OOS trades", (r) => oos(r).total_trades ?? "–"], ["OOS exp. R", (r) => `<span class="${cls(oos(r).expectancy_r)}">${num(oos(r).expectancy_r, 3)}</span>`],
    ["OOS PF", (r) => num(oos(r).profit_factor)], ["WF positive", (r) => pct(r.validation?.walk_forward?.positive_fraction, 0)],
    ["Win rate", (r) => pct(r.metrics?.win_rate)], ["Max DD", (r) => `${num(r.metrics?.max_drawdown_pct)}%`], ["Instruments", (r) => esc((r.instruments || []).join(","))]], { click: true });
}

async function strategyPage(id) {
  const s = await api(`/api/strategies/${encodeURIComponent(id)}`);
  const v = s.validation || {};
  view.innerHTML = `<p><a href="#/strategies">← Strategy Centre</a></p><h1>${esc(s.name)} <span class="muted">v${s.version}</span> ${badge(s.status)}</h1>
    <p class="muted">${esc(s.category)} · ${esc((s.instruments || []).join(", "))} · sessions ${esc((s.sessions || []).join(", "))} · from research run ${esc(s.run_key)}</p>
    ${v.reasons?.length ? `<div class="notice error"><b>Validation failed:</b> ${v.reasons.map(esc).join("; ")}</div>` : ""}
    <div class="row">${s.status !== "approved" ? `<button id="ap" class="primary">Approve for paper trading</button>` : ""}
      ${s.status !== "rejected" ? `<button id="rj" class="danger">Reject</button>` : ""}${s.status === "approved" ? `<button id="rt" class="danger">Retire</button>` : ""}
      <a href="#/replay"><button>Replay a session</button></a><button id="dl">Download trades (JSON)</button></div>
    <h2>Out-of-sample (held-out) results</h2>${metricCards(v.out_of_sample)}
    <h2>Full-sample backtest</h2>${metricCards(s.metrics)}
    <h2>Equity (backtest, starting capital)</h2><div class="panel" id="eq"><span class="muted">loading trades…</span></div>
    <h2>Monthly returns (%)</h2><div class="panel">${barChart(Object.fromEntries(Object.entries(s.monthly_returns || {}).map(([k, x]) => [k, typeof x === "object" ? x.return_pct ?? x.pnl : x])))}</div>
    <h2>Validation</h2><div class="panel"><div class="grid">${[["Walk-forward positive windows", pct(v.walk_forward?.positive_fraction, 0)],
      ["Parameter stability", pct(v.param_stability?.positive_fraction, 0)], ["Cost ×1.5 expectancy R", num(v.cost_sensitivity?.["x1.5"]?.expectancy_r, 3)],
      ["Cost ×2 expectancy R", num(v.cost_sensitivity?.["x2.0"]?.expectancy_r, 3)], ["OOS p-value", num(v.multiple_testing?.oos_p_value, 4)],
      ["Bonferroni-adjusted p", num(v.multiple_testing?.bonferroni_p, 4)], ["Trials tested", v.multiple_testing?.n_trials ?? "–"]].map(([a, b]) => card(a, b)).join("")}</div>
      <h3>By regime</h3>${table(Object.entries(v.regimes || {}), [["Regime", (x) => esc(x[0])], ["Trades", (x) => x[1].trades], ["Expectancy R", (x) => num(x[1].expectancy_r, 3)]])}
      <h3>By session</h3>${table(Object.entries(v.sessions || {}), [["Session", (x) => esc(x[0])], ["Trades", (x) => x[1].trades], ["Expectancy R", (x) => num(x[1].expectancy_r, 3)]])}
      <h3>Walk-forward windows</h3><pre>${esc(JSON.stringify(v.walk_forward, null, 2))}</pre></div>
    <h2>Breakdowns</h2><div class="panel">${Object.entries(s.breakdown || {}).map(([k, rows]) => `<h3>${esc(k)}</h3>${table(Array.isArray(rows) ? rows : Object.entries(rows).map(([g, x]) => ({ group: g, ...x })),
      [["Group", (r) => esc(r.group ?? r[k] ?? r.key)], ["Trades", (r) => r.trades], ["Win rate", (r) => pct(r.win_rate)], ["Net P&L", (r) => money(r.net_profit)], ["PF", (r) => num(r.profit_factor)], ["Exp. R", (r) => num(r.expectancy_r, 3)]])}`).join("")}</div>
    <h2>Specification</h2><div class="panel"><pre>${esc(JSON.stringify(s.spec, null, 2))}</pre></div>
    <h2>Trades</h2><div class="panel" id="tr"></div>`;
  const act = async (a, body) => { try { await post(`/api/strategies/${encodeURIComponent(s.id)}/${a}`, body); toast(`Strategy ${a}d.`); strategyPage(id); } catch (e) {
    if (a === "approve" && e.status === 422 && confirm(`${e.message}\n\nApprove anyway for PAPER trading, acknowledging it did not pass validation?`)) return act(a, { ...body, acknowledge_unvalidated: true });
    toast(e.message, true); } };
  $("#ap")?.addEventListener("click", () => { const note = prompt("Approval note (optional):", ""); if (note !== null) act("approve", { note }); });
  $("#rj")?.addEventListener("click", () => { const note = prompt("Reason for rejection:", ""); if (note !== null) act("reject", { note }); });
  $("#rt")?.addEventListener("click", () => { const note = prompt("Reason for retiring:", ""); if (note !== null) act("retire", { note }); });
  $("#dl").onclick = () => download(s.trades_key, `${s.id}-trades.json`).catch((e) => toast(e.message, true));
  if (!s.trades_key) return;
  const trades = await fileJson(s.trades_key).catch(() => []);
  const sorted = [...trades].sort((a, b) => (a.exit_time < b.exit_time ? -1 : 1));
  let bal = s.metrics?.starting_capital ?? 1000;
  $("#eq").innerHTML = lineChart([{ name: "balance", color: "#4c9aff", points: sorted.map((t) => [t.exit_time, (bal += t.net_pnl)]) }]);
  $("#tr").innerHTML = `<p class="small muted">${trades.length} trades${trades.length > 300 ? " (latest 300 shown; download for all)" : ""}</p>${table(sorted.slice(-300).reverse(), tradeCols, { click: true })}`;
  bindRows($("#tr"), sorted.slice(-300).reverse(), (t) => $("#tr").insertAdjacentHTML("afterbegin", tradeDetail(t)));
}

async function player(rec) {
  const r = await fileJson(rec.key);
  const n = r.candles.length;
  const marks = [...(r.trades || []).flatMap((t) => [{ time: t.entry_time, price: t.entry_price, color: "#4c9aff", label: `entry ${t.direction} ${t.entry_price}: ${t.entry_explanation}` },
    { time: t.exit_time, price: t.exit_price, color: t.net_pnl >= 0 ? "#3fb47c" : "#e5534b", label: `exit ${t.exit_reason} ${t.exit_price}: ${t.exit_explanation}` }]),
  ...(r.rejected_setups || []).map((x) => ({ time: x.time, price: x.close, color: "#d9a53a", label: `near miss: ${x.failed_condition} was false` }))];
  $("#player").innerHTML = `<div class="panel"><h3>${esc(rec.strategy_id)} · ${esc(rec.instrument)} · ${esc(rec.date)} ${esc(rec.session)} ${badge(r.status)}</h3>
    <p>${esc(r.explanation)}</p><div class="row"><button id="pb">⏮</button><button id="pp">▶ Play</button><button id="pn">⏭</button>
    <input id="ps" type="range" min="1" max="${n}" value="${n}" aria-label="replay position" style="flex:1"><span id="pt" class="small muted"></span></div>
    <div id="pc"></div><h3>Events up to this bar</h3><div id="pe"></div>
    <h3>Condition counts (bars where each condition was true)</h3><pre>${esc(JSON.stringify(r.condition_true_counts, null, 2))}</pre></div>`;
  const draw = () => {
    const k = +$("#ps").value, cut = r.candles[k - 1]?.[0];
    $("#pt").textContent = `${k}/${n} · ${dt(cut)}`;
    $("#pc").innerHTML = candleChart(r.candles, marks, k);
    const ev = (r.events || []).filter((e) => e.time <= cut);
    $("#pe").innerHTML = table(ev.slice(-40).reverse(), [["Time", (e) => dt(e.time)], ["Event", (e) => esc(e.kind)], ["Detail", (e) => esc(e.reason || e.label || (e.price ? `@ ${e.price}` : "") || ""), "wrap"]]);
  };
  let timer = null;
  $("#ps").oninput = draw;
  $("#pb").onclick = () => { $("#ps").value = 1; draw(); };
  $("#pn").onclick = () => { $("#ps").value = Math.min(n, +$("#ps").value + 1); draw(); };
  $("#pp").onclick = () => {
    if (timer) { clearInterval(timer); timer = null; $("#pp").textContent = "▶ Play"; return; }
    if (+$("#ps").value >= n) $("#ps").value = 1;
    $("#pp").textContent = "⏸ Pause";
    timer = setInterval(() => { if (+$("#ps").value >= n || !document.body.contains($("#ps"))) { clearInterval(timer); timer = null; return; } $("#ps").value = +$("#ps").value + 1; draw(); }, 250);
  };
  draw();
}

function wfTable(runs, cancel = false) {
  return table(runs, [["Request", (r) => esc(r.request_id)], ["Workflow", (r) => esc(r.workflow)], ["Status", (r) => badge(r.status)],
    ["Progress", (r) => `<div class="bar" title="${num(r.progress_pct, 0)}%"><i style="width:${Math.max(0, Math.min(100, +r.progress_pct || 0))}%"></i></div>`],
    ["Stage", (r) => esc(r.stage)], ["Started", (r) => dt(r.created_at)], ["Updated", (r) => dt(r.updated_at)], ["Config", (r) => (r.config_version ? `v${r.config_version}` : "–")],
    ["Logs", (r) => (r.html_url && /^https:\/\/github\.com\//.test(r.html_url) ? `<a href="${esc(r.html_url)}" target="_blank" rel="noopener noreferrer">GitHub</a>` : "–")],
    ["Error", (r) => `<span class="bad">${esc(r.error)}</span>`, "wrap"],
    ...(cancel ? [["", (r) => (["dispatched", "queued", "running"].includes(r.status) ? `<button class="danger" data-cancel="${esc(r.request_id)}">Cancel</button>` : "")]] : [])], { click: cancel });
}

// ------------------------------------------------------------------ router
async function route() {
  const [, page = "overview", arg] = location.hash.split("/");
  const fn = pages[page] || pages.overview;
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.getAttribute("href") === `#/${page}`));
  $("#nav").classList.remove("open");
  const { url, token } = settings();
  $("#conn").textContent = url ? new URL(url).host : "not connected";
  if ((!url || !token) && page !== "settings") { location.hash = "#/settings"; return; }
  view.innerHTML = `<p class="muted">Loading…</p>`;
  try { await fn(arg && decodeURIComponent(arg)); } catch (e) {
    view.innerHTML = `<div class="notice error">${esc(e.message)}${e.status === 401 ? " Check the dashboard token on the Settings page." : ""}</div>`;
  }
  view.focus({ preventScroll: true });
}
$("#menu").onclick = () => $("#nav").classList.toggle("open");
window.addEventListener("hashchange", route);
route();
