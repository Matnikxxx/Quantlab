// QuantLab API Worker — secure gateway between the dashboard, D1 and GitHub Actions.
// PAPER-ONLY: this Worker has no broker integration. Its only outbound calls go to the GitHub
// Actions API (to start/inspect/cancel workflows). Heavy research runs in GitHub Actions, not here.
import { validateConfig, deepMerge, DEFAULTS } from "./config.js";

const WORKFLOWS = {
  collect: { file: "data.yml", inputs: ["instruments", "start", "end", "max_days"] },
  research: { file: "research.yml", inputs: ["instruments", "research_type", "timeframes", "sessions", "history_start", "force_fresh", "risk_pct", "capital", "execution_tf"] },
  monthly: { file: "monthly.yml", inputs: ["research_type", "force_fresh"] },
  backtest: { file: "backtest.yml", inputs: ["strategies", "instruments", "sessions", "risk_pct", "capital"] },
  replay: { file: "replay.yml", inputs: ["strategy", "instrument", "date", "session", "display_tf"] },
  paper: { file: "paper.yml", inputs: [] },
  report: { file: "reports.yml", inputs: ["kind", "strategies", "start", "end", "sizing", "risk_pct", "capital"] },
};
const INPUT_RULES = {
  instruments: /^(NAS100|US30|US500|EURUSD|GBPUSD|XAUUSD)(,(NAS100|US30|US500|EURUSD|GBPUSD|XAUUSD)){0,5}$/,
  timeframes: /^(1m|5m|15m|30m|1h|4h|1d)(,(1m|5m|15m|30m|1h|4h|1d)){0,6}$/,
  sessions: /^(london|newyork|both|london,newyork)$/,
  research_type: /^(ict|independent|hybrid|all)$/,
  history_start: /^\d{4}-\d{2}-\d{2}$/, start: /^\d{4}-\d{2}-\d{2}$/, end: /^\d{4}-\d{2}-\d{2}$/, date: /^\d{4}-\d{2}-\d{2}$/,
  force_fresh: /^(true|false)$/, max_days: /^\d{1,4}$/, capital: /^\d{2,8}(\.\d{1,2})?$/,
  risk_pct: /^(0(\.\d{1,2})?|1(\.0{1,2})?)$/,           // hard cap: <= 1%
  strategies: /^(approved|[a-z0-9][a-z0-9\-_.@]{2,99}(,[a-z0-9][a-z0-9\-_.@]{2,99}){0,19})$/,
  strategy: /^[a-z0-9][a-z0-9\-_.@]{2,99}$/, instrument: /^(NAS100|US30|US500|EURUSD|GBPUSD|XAUUSD)$/, session: /^(london|newyork|both)$/,
  display_tf: /^(1m|5m|15m|30m|1h)$/, execution_tf: /^(1m|5m|15m|30m|1h)$/, kind: /^(all|trades|strategies|compare|simulation)$/, sizing: /^(fixed|compounding)$/,
};
const TERMINAL = new Set(["completed", "failed", "cancelled"]);
const KINDS = new Set(["strategies", "trades", "experiments", "research_runs", "replays", "reports", "coverage", "equity", "events", "orders"]);
const FILE_PREFIXES = ["reports/", "backtests/", "replays/"];
const now = () => new Date().toISOString();

// ------------------------------------------------------------------ helpers
function cors(env, req) {
  const origin = req.headers.get("Origin");
  const allowed = (env.ALLOWED_ORIGINS || "").split(",").map((s) => s.trim()).filter(Boolean);
  const h = { "Vary": "Origin" };
  if (origin && allowed.includes(origin)) {
    h["Access-Control-Allow-Origin"] = origin;
    h["Access-Control-Allow-Headers"] = "Authorization, Content-Type";
    h["Access-Control-Allow-Methods"] = "GET, POST, PUT, OPTIONS";
    h["Access-Control-Max-Age"] = "600";
  }
  return h;
}
const SEC = { "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store" };
const json = (body, status = 200, extra = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", ...SEC, ...extra } });
const err = (status, message, extra) => json({ error: message, ...(extra || {}) }, status);

async function safeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || !b) return false;
  const enc = new TextEncoder();
  const [ha, hb] = await Promise.all([crypto.subtle.digest("SHA-256", enc.encode(a)), crypto.subtle.digest("SHA-256", enc.encode(b))]);
  return crypto.subtle.timingSafeEqual(ha, hb);
}
function bearer(req) {
  const h = req.headers.get("Authorization") || "";
  return h.startsWith("Bearer ") ? h.slice(7) : "";
}
async function body(req, max = 1_000_000) {
  const len = Number(req.headers.get("content-length") || 0);
  if (len > max) throw new HttpError(413, "request body too large");
  const text = await req.text();
  if (text.length > max) throw new HttpError(413, "request body too large");
  try { return JSON.parse(text || "{}"); } catch { throw new HttpError(400, "invalid JSON"); }
}
class HttpError extends Error { constructor(status, msg) { super(msg); this.status = status; } }
async function audit(env, actor, action, detail) {
  await env.DB.prepare("INSERT INTO audit_log (at, actor, action, detail) VALUES (?, ?, ?, ?)")
    .bind(now(), actor, action, JSON.stringify(detail || {}).slice(0, 4000)).run();
}

// ------------------------------------------------------------------ config
async function currentConfig(env) {
  const row = await env.DB.prepare("SELECT version, config, created_at, note FROM config_versions ORDER BY version DESC LIMIT 1").first();
  if (!row) return { version: 0, config: structuredClone(DEFAULTS), created_at: null, note: "defaults (never saved)" };
  return { version: row.version, config: JSON.parse(row.config), created_at: row.created_at, note: row.note };
}
async function saveConfig(env, cfg, note, restoredFrom = null) {
  const v = validateConfig(cfg);
  if (v.errors) throw new HttpError(422, "invalid configuration: " + v.errors.join("; "));
  const res = await env.DB.prepare("INSERT INTO config_versions (config, note, restored_from, created_at) VALUES (?, ?, ?, ?) RETURNING version")
    .bind(JSON.stringify(v.config), (note || "").slice(0, 300), restoredFrom, now()).first();
  return { version: res.version, config: v.config };
}

// ------------------------------------------------------------------ records
function columns(kind, r) {
  return [r.strategy_id ?? (kind === "strategies" ? r.strategy_id : null), r.status ?? null, r.instrument ?? null, r.mode ?? r.kind ?? null,
    r.entry_time ?? r.time ?? r.created_at ?? r.updated_at ?? r.date ?? null, typeof r.net_pnl === "number" ? r.net_pnl : null];
}
async function upsertRecords(env, kind, records) {
  if (!KINDS.has(kind)) throw new HttpError(400, "unknown record kind");
  if (!Array.isArray(records) || records.length > 100) throw new HttpError(400, "records must be an array of at most 100");
  const stmt = env.DB.prepare(`INSERT INTO records (kind, id, strategy_id, status, instrument, mode, ts, pnl, data, updated_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(kind, id) DO UPDATE SET strategy_id=excluded.strategy_id,
    status=excluded.status, instrument=excluded.instrument, mode=excluded.mode, ts=excluded.ts, pnl=excluded.pnl,
    data=excluded.data, updated_at=excluded.updated_at`);
  const batch = records.map((r) => {
    if (!r || typeof r.id !== "string" || r.id.length > 300) throw new HttpError(400, "each record needs a string id");
    return stmt.bind(kind, r.id, ...columns(kind, r), JSON.stringify(r), now());
  });
  if (batch.length) await env.DB.batch(batch);
  return batch.length;
}
async function queryRecords(env, kind, p) {
  if (!KINDS.has(kind)) throw new HttpError(400, "unknown record kind");
  const where = ["kind = ?"], args = [kind];
  const eq = { strategy_id: "strategy_id", status: "status", instrument: "instrument", mode: "mode", id: "id" };
  for (const [q, col] of Object.entries(eq)) if (p.get(q)) { where.push(`${col} = ?`); args.push(p.get(q)); }
  if (p.get("from")) { where.push("ts >= ?"); args.push(p.get("from")); }
  if (p.get("to")) { where.push("ts < ?"); args.push(p.get("to")); }
  if (p.get("outcome") === "win") where.push("pnl > 0");
  if (p.get("outcome") === "loss") where.push("pnl < 0");
  if (p.get("q")) { where.push("data LIKE ?"); args.push(`%${p.get("q").slice(0, 60).replace(/[%_]/g, "")}%`); }
  const limit = Math.min(Math.max(parseInt(p.get("limit") || "200", 10) || 200, 1), 1000);
  const offset = Math.max(parseInt(p.get("offset") || "0", 10) || 0, 0);
  const order = p.get("order") === "asc" ? "ASC" : "DESC";
  const sql = `SELECT data FROM records WHERE ${where.join(" AND ")} ORDER BY ts ${order}, id LIMIT ? OFFSET ?`;
  const rows = await env.DB.prepare(sql).bind(...args, limit, offset).all();
  const total = await env.DB.prepare(`SELECT COUNT(*) AS n FROM records WHERE ${where.join(" AND ")}`).bind(...args).first();
  return { records: rows.results.map((r) => JSON.parse(r.data)), total: total.n, limit, offset };
}

// ------------------------------------------------------------------ GitHub Actions
function gh(env, path, init = {}) {
  if (!env.GITHUB_TOKEN || !env.GITHUB_OWNER || !env.GITHUB_REPO) throw new HttpError(503, "GitHub integration not configured (GITHUB_TOKEN/OWNER/REPO)");
  const base = env.GITHUB_API || "https://api.github.com";
  return fetch(`${base}/repos/${env.GITHUB_OWNER}/${env.GITHUB_REPO}${path}`, {
    ...init, headers: { "Authorization": `Bearer ${env.GITHUB_TOKEN}`, "Accept": "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "quantlab-worker", "content-type": "application/json", ...(init.headers || {}) },
  });
}
function mapGhStatus(run) {
  if (run.status !== "completed") return run.status === "queued" || run.status === "waiting" || run.status === "pending" ? "queued" : "running";
  return run.conclusion === "success" ? "completed" : run.conclusion === "cancelled" ? "cancelled" : "failed";
}
async function dispatch(env, type, rawInputs, actor) {
  const wf = WORKFLOWS[type];
  if (!wf) throw new HttpError(404, "unknown workflow type");
  const inputs = {};
  for (const [k, v] of Object.entries(rawInputs || {})) {
    if (v === null || v === undefined || v === "") continue;
    if (!wf.inputs.includes(k)) throw new HttpError(422, `input '${k}' not allowed for ${type}`);
    const s = String(v);
    if (!INPUT_RULES[k].test(s)) throw new HttpError(422, `invalid value for '${k}'`);
    inputs[k] = s;
  }
  if (type === "replay" && !(inputs.strategy && inputs.instrument && inputs.date)) throw new HttpError(422, "replay needs strategy, instrument and date");
  if (type === "backtest" && !inputs.strategies) throw new HttpError(422, "backtest needs strategies");
  // duplicate-run protection (GitHub concurrency groups are a second layer)
  if (!["replay", "report"].includes(type)) {
    const active = await env.DB.prepare(`SELECT request_id FROM workflow_runs WHERE workflow = ? AND status IN ('dispatched','queued','running')
      AND updated_at > ? LIMIT 1`).bind(type, new Date(Date.now() - 6 * 3600e3).toISOString()).first();
    if (active) throw new HttpError(409, `a ${type} run is already active (${active.request_id})`);
  }
  const cfg = await currentConfig(env);
  const request_id = `${type}-${Date.now().toString(36)}-${crypto.randomUUID().slice(0, 8)}`;
  await env.DB.prepare(`INSERT INTO workflow_runs (request_id, workflow, status, inputs, config_version, created_at, updated_at)
    VALUES (?, ?, 'dispatching', ?, ?, ?, ?)`).bind(request_id, type, JSON.stringify(inputs), cfg.version, now(), now()).run();
  const res = await gh(env, `/actions/workflows/${wf.file}/dispatches`, {
    method: "POST", body: JSON.stringify({ ref: env.GITHUB_REF || "main", inputs: { request_id, ...inputs }, return_run_details: true }),
  });
  if (res.status !== 200 && res.status !== 204) {
    const text = (await res.text()).slice(0, 500);
    await env.DB.prepare("UPDATE workflow_runs SET status='failed', error=?, updated_at=? WHERE request_id=?")
      .bind(`GitHub dispatch failed: HTTP ${res.status} ${text}`, now(), request_id).run();
    throw new HttpError(502, `GitHub dispatch failed: HTTP ${res.status}`, { detail: text });
  }
  let runId = null, htmlUrl = null;
  if (res.status === 200) {
    const d = await res.json().catch(() => ({}));
    runId = d.workflow_run_id ?? d.run_id ?? d.id ?? null;
    htmlUrl = d.html_url ?? null;
  }
  await env.DB.prepare("UPDATE workflow_runs SET status='dispatched', github_run_id=?, html_url=?, updated_at=? WHERE request_id=?")
    .bind(runId ? String(runId) : null, htmlUrl, now(), request_id).run();
  await audit(env, actor, "dispatch", { type, request_id, inputs, runId });
  return { request_id, workflow: type, github_run_id: runId, html_url: htmlUrl, config_version: cfg.version, status: "dispatched" };
}
function wfRow(r) {
  return { ...JSON.parse(r.data || "{}"), request_id: r.request_id, workflow: r.workflow, status: r.status, github_run_id: r.github_run_id,
    html_url: r.html_url, inputs: JSON.parse(r.inputs || "{}"), config_version: r.config_version, stage: r.stage,
    progress_pct: r.progress_pct, error: r.error, created_at: r.created_at, updated_at: r.updated_at };
}
async function refreshRuns(env, rows) {
  // reconcile up to 8 non-terminal runs with GitHub (free plan: 50 subrequests per invocation)
  const pending = rows.filter((r) => !TERMINAL.has(r.status) && r.github_run_id).slice(0, 8);
  await Promise.all(pending.map(async (r) => {
    try {
      const res = await gh(env, `/actions/runs/${r.github_run_id}`);
      if (res.status !== 200) return;
      const run = await res.json();
      const st = mapGhStatus(run);
      // the engine reports "completed" itself; GitHub is authoritative for failures/cancellation
      const status = st === "running" || st === "queued" ? (r.status === "dispatched" ? st : r.status) : (r.status === "completed" ? "completed" : st);
      r.status = status; r.html_url = r.html_url || run.html_url;
      if (st === "failed" && !r.error) r.error = `GitHub run concluded '${run.conclusion}'. See the Actions log.`;
      await env.DB.prepare("UPDATE workflow_runs SET status=?, html_url=?, error=?, updated_at=? WHERE request_id=?")
        .bind(r.status, r.html_url, r.error, now(), r.request_id).run();
    } catch (_) { /* keep last known state */ }
  }));
  return rows;
}

// ------------------------------------------------------------------ objects (D1, chunked)
// Stored in D1 instead of R2 so the platform needs no payment method on file. Text objects (JSON,
// Markdown, CSV) are stored as-is; binary ones (Parquet) arrive base64-encoded from the engine, so the
// Worker never re-encodes large payloads (10 ms CPU budget on the free plan).
const PART = 500_000; // characters per row: well under D1's 2 MB row limit
const MAX_OBJECT = 40_000_000;
async function objPut(env, key, data, encoding, contentType) {
  const parts = Math.max(1, Math.ceil(data.length / PART)), ts = now();
  const stmts = [env.DB.prepare("DELETE FROM objects WHERE key = ? AND part >= ?").bind(key, parts)];
  for (let i = 0; i < parts; i++)
    stmts.push(env.DB.prepare("INSERT OR REPLACE INTO objects (key, part, encoding, content_type, data, updated_at) VALUES (?, ?, ?, ?, ?, ?)")
      .bind(key, i, encoding, contentType, data.slice(i * PART, (i + 1) * PART), ts));
  await env.DB.batch(stmts); // atomic: readers never see a half-written object
}
async function objGet(env, key) {
  const r = await env.DB.prepare("SELECT encoding, content_type, data FROM objects WHERE key = ? ORDER BY part").bind(key).all();
  if (!r.results.length) return null;
  return { encoding: r.results[0].encoding, content_type: r.results[0].content_type, data: r.results.map((x) => x.data).join("") };
}

// ------------------------------------------------------------------ routes
async function engineRoutes(req, env, url, parts) {
  const sub = parts[2];
  if (sub === "config" && req.method === "GET") return json(await currentConfig(env));
  if (sub === "objects") {
    const key = decodeURIComponent(url.pathname.slice("/api/engine/objects/".length));
    if (!key || key.includes("..") || key.length > 512) return err(400, "bad key");
    if (req.method === "GET") {
      const obj = await objGet(env, key);
      if (!obj) return err(404, "not found");
      return new Response(obj.data, { headers: { "content-type": obj.content_type, "x-encoding": obj.encoding, ...SEC } });
    }
    if (req.method === "PUT") {
      if (Number(req.headers.get("content-length") || 0) > MAX_OBJECT) return err(413, "object too large");
      const enc = req.headers.get("x-encoding") === "base64" ? "base64" : "utf8";
      await objPut(env, key, await req.text(), enc, req.headers.get("x-content-type") || "application/octet-stream");
      return json({ ok: true, key });
    }
  }
  if (sub === "records" && req.method === "POST") {
    const b = await body(req, 5_000_000);
    return json({ ok: true, written: await upsertRecords(env, b.kind, b.records) });
  }
  if (sub === "records" && req.method === "GET") {
    return json(await queryRecords(env, url.searchParams.get("kind"), url.searchParams));
  }
  if (sub === "workflow" && req.method === "POST") {
    const b = await body(req);
    const key = String(b.run_key || "").slice(0, 120);
    if (!key) return err(400, "run_key required");
    const row = await env.DB.prepare("SELECT * FROM workflow_runs WHERE request_id = ?").bind(key).first();
    const data = { ...(row ? JSON.parse(row.data || "{}") : {}), ...b };
    for (const k of ["run_key", "status", "stage", "progress_pct", "error"]) delete data[k];
    const status = ["running", "completed", "failed", "cancelled"].includes(b.status) ? b.status : (row?.status || "running");
    await env.DB.prepare(`INSERT INTO workflow_runs (request_id, workflow, status, github_run_id, html_url, config_version, stage,
      progress_pct, error, data, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
      ON CONFLICT(request_id) DO UPDATE SET status=excluded.status, github_run_id=COALESCE(excluded.github_run_id, workflow_runs.github_run_id),
      html_url=COALESCE(excluded.html_url, workflow_runs.html_url), config_version=COALESCE(excluded.config_version, workflow_runs.config_version),
      stage=COALESCE(excluded.stage, workflow_runs.stage), progress_pct=COALESCE(excluded.progress_pct, workflow_runs.progress_pct),
      error=COALESCE(excluded.error, workflow_runs.error), data=excluded.data, updated_at=excluded.updated_at`)
      .bind(key, row?.workflow || b.workflow || "unknown", status, b.github_run_id ?? null, b.github_run_url ?? null,
        b.config_version ?? null, b.stage ?? null, typeof b.progress_pct === "number" ? b.progress_pct : null, b.error ?? null,
        JSON.stringify(data).slice(0, 60000), row?.created_at || now(), now()).run();
    return json({ ok: true });
  }
  if (sub === "paper-state" && req.method === "GET") {
    const r = await env.DB.prepare("SELECT version, state FROM paper_state WHERE id = 1").first();
    return json({ version: r ? r.version : 0, state: r && r.state ? JSON.parse(r.state) : null });
  }
  if (sub === "paper-state" && req.method === "PUT") {
    const b = await body(req, 5_000_000);
    const ev = Number(b.expected_version);
    if (!Number.isInteger(ev) || ev < 0) return err(400, "expected_version required");
    // optimistic concurrency: only succeeds if nobody else wrote in between
    const res = ev === 0
      ? await env.DB.prepare("INSERT INTO paper_state (id, version, state, updated_at) VALUES (1, 1, ?, ?) ON CONFLICT(id) DO NOTHING")
        .bind(JSON.stringify(b.state), now()).run()
      : await env.DB.prepare("UPDATE paper_state SET version = version + 1, state = ?, updated_at = ? WHERE id = 1 AND version = ?")
        .bind(JSON.stringify(b.state), now(), ev).run();
    if (!res.meta.changes) return err(409, "paper state version conflict");
    return json({ ok: true, version: ev + 1 });
  }
  return err(404, "not found");
}

async function apiRoutes(req, env, url, parts) {
  const p = url.searchParams;
  const [, a, b, c] = parts;
  const actor = "dashboard";
  if (a === "config" && !b && req.method === "GET") return json(await currentConfig(env));
  if (a === "config" && !b && req.method === "PUT") {
    const bd = await body(req);
    const saved = await saveConfig(env, bd.config, bd.note);
    await audit(env, actor, "config_save", { version: saved.version });
    return json(saved);
  }
  if (a === "config" && b === "validate" && req.method === "POST") {
    const v = validateConfig((await body(req)).config);
    return json(v.errors ? { valid: false, errors: v.errors } : { valid: true }, v.errors ? 422 : 200);
  }
  if (a === "config" && b === "history") {
    const r = await env.DB.prepare("SELECT version, note, restored_from, created_at, config FROM config_versions ORDER BY version DESC LIMIT 100").all();
    return json({ versions: r.results.map((x) => ({ ...x, config: JSON.parse(x.config) })) });
  }
  if (a === "config" && b === "restore" && req.method === "POST") {
    const v = Number((await body(req)).version);
    const row = await env.DB.prepare("SELECT config FROM config_versions WHERE version = ?").bind(v).first();
    if (!row) return err(404, "version not found");
    const saved = await saveConfig(env, JSON.parse(row.config), `restored from v${v}`, v);
    await audit(env, actor, "config_restore", { from: v, version: saved.version });
    return json(saved);
  }
  if (a === "strategies" && b && ["approve", "reject", "retire"].includes(c) && req.method === "POST") {
    const row = await env.DB.prepare("SELECT data FROM records WHERE kind='strategies' AND id=?").bind(b).first();
    if (!row) return err(404, "strategy not found");
    const s = JSON.parse(row.data);
    const bd = await body(req);
    if (c === "approve" && s.status !== "validated" && !(bd.acknowledge_unvalidated === true))
      return err(422, `strategy status is '${s.status}'; only validated strategies can be approved (send acknowledge_unvalidated=true to override explicitly)`);
    s.status = c === "approve" ? "approved" : c === "reject" ? "rejected" : "retired";
    s.status_changed_at = now();
    s.status_note = String(bd.note || "").slice(0, 300);
    await upsertRecords(env, "strategies", [s]);
    const cfg = await currentConfig(env);
    const list = new Set(cfg.config.trading.approved_strategies);
    c === "approve" ? list.add(s.id) : list.delete(s.id);
    const saved = await saveConfig(env, deepMerge(cfg.config, { trading: { approved_strategies: [...list] } }), `strategy ${s.id} ${s.status}`);
    await audit(env, actor, `strategy_${c}`, { id: s.id, config_version: saved.version });
    return json({ strategy: s, config_version: saved.version });
  }
  if (a === "records" && b) return json(await queryRecords(env, b, p));
  if (a === "strategies" && !b) return json(await queryRecords(env, "strategies", p));
  if (a === "strategies" && b && !c) {
    const row = await env.DB.prepare("SELECT data FROM records WHERE kind='strategies' AND id=?").bind(b).first();
    return row ? json(JSON.parse(row.data)) : err(404, "strategy not found");
  }
  if (a === "trades" && !b) return json(await queryRecords(env, "trades", p));
  if (a === "trades.csv") {
    const q = new URLSearchParams(p); q.set("limit", "1000");
    const { records } = await queryRecords(env, "trades", q);
    const cols = ["id", "mode", "strategy_id", "strategy_version", "strategy_name", "category", "instrument", "direction", "signal_time",
      "entry_time", "entry_price", "exit_time", "exit_price", "stop_loss", "take_profits", "size", "risk_amount", "planned_rr", "realized_r",
      "gross_pnl", "net_pnl", "spread_cost", "slippage_cost", "fees", "pnl_pct_equity", "holding_minutes", "session", "exit_reason",
      "execution_outcome", "entry_explanation", "exit_explanation"];
    const esc = (v) => { const s = v === null || v === undefined ? "" : typeof v === "object" ? JSON.stringify(v) : String(v);
      const safe = /^[=+\-@]/.test(s) ? "'" + s : s; // spreadsheet formula injection guard
      return /[",\n]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe; };
    const csv = [cols.join(",")].concat(records.map((r) => cols.map((k) => esc(r[k])).join(","))).join("\n");
    return new Response(csv, { headers: { "content-type": "text/csv", "content-disposition": "attachment; filename=trades.csv", ...SEC } });
  }
  if (a === "files") {
    const key = decodeURIComponent(url.pathname.slice("/api/files/".length));
    if (!FILE_PREFIXES.some((x) => key.startsWith(x)) || key.includes("..")) return err(403, "file not downloadable");
    const obj = await objGet(env, key);
    if (!obj) return err(404, "not found");
    const name = key.split("/").pop();
    const data = obj.encoding === "base64" ? Uint8Array.from(atob(obj.data), (c) => c.charCodeAt(0)) : obj.data;
    return new Response(data, { headers: { "content-type": obj.content_type,
      ...(p.get("download") ? { "content-disposition": `attachment; filename="${name}"` } : {}), ...SEC } });
  }
  if (a === "paper" && !b) {
    const r = await env.DB.prepare("SELECT version, state, updated_at FROM paper_state WHERE id = 1").first();
    const eq = await queryRecords(env, "equity", new URLSearchParams({ limit: "500" }));
    return json({ version: r?.version || 0, state: r?.state ? JSON.parse(r.state) : null, updated_at: r?.updated_at || null, equity: eq.records.reverse() });
  }
  if (a === "paper" && (b === "start" || b === "stop") && req.method === "POST") {
    const cfg = await currentConfig(env);
    const saved = await saveConfig(env, deepMerge(cfg.config, { trading: { paper_enabled: b === "start" } }), `paper trading ${b}`);
    await audit(env, actor, `paper_${b}`, { version: saved.version });
    let run = null;
    if (b === "start") run = await dispatch(env, "paper", {}, actor).catch((e) => ({ error: e.message, status: e.status }));
    // stopping never cancels a running pass mid-write: the next pass winds down (exits only, no new entries)
    return json({ paper_enabled: b === "start", config_version: saved.version, run });
  }
  if (a === "overview") {
    const [cfg, paper, trades, runs, research, cov, strategies, eq] = await Promise.all([
      currentConfig(env), env.DB.prepare("SELECT version, state, updated_at FROM paper_state WHERE id = 1").first(),
      queryRecords(env, "trades", new URLSearchParams({ mode: "paper", limit: "10" })),
      env.DB.prepare("SELECT * FROM workflow_runs ORDER BY updated_at DESC LIMIT 8").all(),
      queryRecords(env, "research_runs", new URLSearchParams({ limit: "1" })),
      queryRecords(env, "coverage", new URLSearchParams({ limit: "20" })),
      queryRecords(env, "strategies", new URLSearchParams({ limit: "500" })),
      queryRecords(env, "equity", new URLSearchParams({ limit: "500" })),
    ]);
    const val = strategies.records.filter((s) => ["validated", "approved"].includes(s.status));
    const oosExp = (s) => s.validation?.out_of_sample?.expectancy_r ?? -Infinity;
    const best = val.sort((x, y) => oosExp(y) - oosExp(x))[0] || null;
    const counts = {};
    for (const s of strategies.records) counts[s.status] = (counts[s.status] || 0) + 1;
    const lastPaper = runs.results.find((r) => r.workflow === "paper");
    return json({ config_version: cfg.version, paper_enabled: cfg.config.trading.paper_enabled,
      starting_capital: cfg.config.capital.starting_capital, paper: paper ? { version: paper.version, updated_at: paper.updated_at, state: JSON.parse(paper.state || "null") } : null,
      recent_trades: trades.records, workflows: runs.results.map(wfRow), latest_research: research.records[0] || null, coverage: cov.records,
      best_strategy: best && { id: best.id, name: best.name, category: best.category, status: best.status, oos: best.validation?.out_of_sample },
      strategy_counts: counts, equity: eq.records.reverse(), last_paper_run: lastPaper ? wfRow(lastPaper) : null });
  }
  if (a === "workflows" && !b && req.method === "GET") {
    const r = await env.DB.prepare("SELECT * FROM workflow_runs ORDER BY created_at DESC LIMIT ?").bind(Math.min(parseInt(p.get("limit") || "50", 10) || 50, 200)).all();
    const rows = r.results;
    if (p.get("refresh") !== "0" && env.GITHUB_TOKEN) await refreshRuns(env, rows);
    return json({ runs: rows.map(wfRow) });
  }
  if (a === "workflows" && b && c === "dispatch" && req.method === "POST") return json(await dispatch(env, b, (await body(req)).inputs, actor));
  if (a === "workflows" && b && !c) {
    const r = await env.DB.prepare("SELECT * FROM workflow_runs WHERE request_id = ?").bind(b).first();
    if (!r) return err(404, "run not found");
    await refreshRuns(env, [r]);
    const events = await queryRecords(env, "events", new URLSearchParams({ q: b, limit: "100" }));
    return json({ run: wfRow(r), events: events.records });
  }
  if (a === "workflows" && b && c === "cancel" && req.method === "POST") {
    const r = await env.DB.prepare("SELECT * FROM workflow_runs WHERE request_id = ?").bind(b).first();
    if (!r) return err(404, "run not found");
    if (TERMINAL.has(r.status)) return err(409, `run already ${r.status}`);
    if (!r.github_run_id) return err(409, "GitHub run id not known yet; try again in a few seconds");
    const res = await gh(env, `/actions/runs/${r.github_run_id}/cancel`, { method: "POST" });
    if (res.status !== 202) return err(502, `GitHub cancel failed: HTTP ${res.status}`);
    await env.DB.prepare("UPDATE workflow_runs SET status='cancelled', updated_at=? WHERE request_id=?").bind(now(), b).run();
    await audit(env, actor, "cancel", { request_id: b });
    return json({ ok: true, status: "cancelled" });
  }
  if (a === "audit") {
    const r = await env.DB.prepare("SELECT * FROM audit_log ORDER BY id DESC LIMIT 200").all();
    return json({ entries: r.results });
  }
  return err(404, "not found");
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    const ch = cors(env, req);
    if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: ch });
    let parts;
    try { parts = url.pathname.split("/").filter(Boolean).map(decodeURIComponent); } // ["api", ...]
    catch (_) { return new Response(JSON.stringify({ error: "bad path" }), { status: 400, headers: { "content-type": "application/json", ...ch } }); }
    let res;
    try {
      if (parts[0] !== "api") res = err(404, "not found");
      else if (parts[1] === "health") res = json({ ok: true, service: "quantlab-api", paper_only: true, time: now() });
      else if (parts[1] === "engine") {
        res = (await safeEqual(bearer(req), env.ENGINE_TOKEN)) ? await engineRoutes(req, env, url, parts) : err(401, "unauthorised");
      } else {
        res = (await safeEqual(bearer(req), env.ADMIN_TOKEN)) ? await apiRoutes(req, env, url, parts) : err(401, "unauthorised");
      }
    } catch (e) {
      res = e instanceof HttpError ? err(e.status, e.message) : err(500, "internal error");
      if (!(e instanceof HttpError)) console.error(e);
    }
    const h = new Headers(res.headers);
    for (const [k, v] of Object.entries(ch)) h.set(k, v);
    return new Response(res.body, { status: res.status, headers: h });
  },
};
