-- QuantLab D1 schema (paper-only research platform)

-- Every saved configuration is a new immutable version; the highest version is current.
CREATE TABLE IF NOT EXISTS config_versions (
  version INTEGER PRIMARY KEY AUTOINCREMENT,
  config TEXT NOT NULL,
  note TEXT,
  restored_from INTEGER,
  created_at TEXT NOT NULL
);

-- Engine records (strategies, trades, experiments, research runs, replays, reports, coverage,
-- equity snapshots, order events, workflow events). Full JSON in `data`; filterable columns indexed.
CREATE TABLE IF NOT EXISTS records (
  kind TEXT NOT NULL,
  id TEXT NOT NULL,
  strategy_id TEXT,
  status TEXT,
  instrument TEXT,
  mode TEXT,
  ts TEXT,
  pnl REAL,
  data TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (kind, id)
);
CREATE INDEX IF NOT EXISTS idx_records_kind_ts ON records (kind, ts);
CREATE INDEX IF NOT EXISTS idx_records_kind_strategy ON records (kind, strategy_id);

-- One row per dashboard/GitHub-triggered workflow run.
CREATE TABLE IF NOT EXISTS workflow_runs (
  request_id TEXT PRIMARY KEY,
  workflow TEXT NOT NULL,
  status TEXT NOT NULL,
  github_run_id TEXT,
  html_url TEXT,
  inputs TEXT,
  config_version INTEGER,
  stage TEXT,
  progress_pct REAL,
  error TEXT,
  data TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_wf_workflow_status ON workflow_runs (workflow, status);

-- Paper account state with optimistic concurrency (version).
CREATE TABLE IF NOT EXISTS paper_state (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  version INTEGER NOT NULL,
  state TEXT,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT NOT NULL,
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  detail TEXT
);
