-- Object storage in D1 (replaces R2 so the platform needs no payment method on file).
-- Large objects are split into parts to stay under D1's 2 MB row limit.
-- encoding: 'utf8' (JSON, Markdown, CSV stored as text) or 'base64' (Parquet, sent pre-encoded by the engine).
CREATE TABLE IF NOT EXISTS objects (
  key TEXT NOT NULL,
  part INTEGER NOT NULL,
  encoding TEXT NOT NULL,
  content_type TEXT NOT NULL,
  data TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (key, part)
);
