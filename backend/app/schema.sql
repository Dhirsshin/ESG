-- Platform / observability tables
CREATE TABLE IF NOT EXISTS agents(
  name TEXT PRIMARY KEY, description TEXT, input_schema TEXT, output_schema TEXT,
  tools TEXT, version TEXT, status TEXT DEFAULT 'idle', last_error TEXT, last_run_at TEXT);

CREATE TABLE IF NOT EXISTS workflow_runs(
  id TEXT PRIMARY KEY, objective TEXT, status TEXT, params TEXT, pipeline TEXT,
  checkpoint TEXT, failed_node TEXT, error TEXT, started_at TEXT, ended_at TEXT);

CREATE TABLE IF NOT EXISTS agent_runs(           -- one row per ATTEMPT
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, agent TEXT, attempt INTEGER,
  status TEXT, input TEXT, output TEXT, error TEXT,
  tokens_in INTEGER DEFAULT 0, tokens_out INTEGER DEFAULT 0, cost REAL DEFAULT 0,
  latency_ms INTEGER, retries INTEGER DEFAULT 0, started_at TEXT, ended_at TEXT);

CREATE TABLE IF NOT EXISTS llm_calls(
  id INTEGER PRIMARY KEY AUTOINCREMENT, agent_run_id INTEGER, run_id TEXT, agent TEXT,
  model TEXT, tokens_in INTEGER, tokens_out INTEGER, latency_ms INTEGER, cost REAL,
  status TEXT, error TEXT, at TEXT);

CREATE TABLE IF NOT EXISTS tool_calls(
  id INTEGER PRIMARY KEY AUTOINCREMENT, agent_run_id INTEGER, run_id TEXT, agent TEXT,
  tool TEXT, args TEXT, latency_ms INTEGER, status TEXT, error TEXT, at TEXT);

CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, entity TEXT, entity_id TEXT,
  action TEXT, actor TEXT, detail TEXT, at TEXT);

-- Domain tables (filled by later phases)
CREATE TABLE IF NOT EXISTS documents(
  id INTEGER PRIMARY KEY AUTOINCREMENT, filename TEXT, hash TEXT UNIQUE, type TEXT,
  source_type TEXT DEFAULT 'primary', company TEXT, period TEXT, path TEXT, uploaded_at TEXT);

CREATE TABLE IF NOT EXISTS chunks(
  id INTEGER PRIMARY KEY AUTOINCREMENT, doc_id INTEGER, text TEXT, page_or_cell TEXT,
  facility TEXT, period TEXT, content_hash TEXT, dup_group TEXT, meta TEXT);

CREATE TABLE IF NOT EXISTS metrics(
  id INTEGER PRIMARY KEY AUTOINCREMENT, doc_id INTEGER, run_id TEXT, name TEXT, value REAL,
  unit TEXT, normalized_value REAL, normalized_unit TEXT, period TEXT, facility TEXT,
  boundary TEXT, actual_or_estimated TEXT, ref TEXT, quote_snippet TEXT, confidence REAL);

CREATE TABLE IF NOT EXISTS questionnaires(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, framework TEXT, source_file TEXT);
CREATE TABLE IF NOT EXISTS questions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, questionnaire_id INTEGER, q_ref TEXT, text TEXT,
  section TEXT, expected_type TEXT, unit TEXT);

CREATE TABLE IF NOT EXISTS answers(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, question_id INTEGER, value TEXT,
  unit TEXT, status TEXT, confidence REAL, agent_run_id INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS evidence(
  id INTEGER PRIMARY KEY AUTOINCREMENT, answer_id INTEGER, chunk_id INTEGER, metric_id INTEGER,
  url TEXT, retrieved_at TEXT, is_primary INTEGER DEFAULT 1, dup_group TEXT, quote TEXT);

CREATE TABLE IF NOT EXISTS emission_factors(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, value REAL, unit TEXT, region TEXT,
  source TEXT, year INTEGER, version TEXT);
CREATE TABLE IF NOT EXISTS calculations(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, name TEXT, inputs TEXT, formula TEXT,
  ef_id INTEGER, ef_version TEXT, result REAL, unit TEXT, at TEXT);

CREATE TABLE IF NOT EXISTS compliance_findings(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, requirement_id TEXT, status TEXT,
  reason TEXT, evidence_ids TEXT);
CREATE TABLE IF NOT EXISTS conflicts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, metric_key TEXT, conflict_type TEXT,
  candidates TEXT, status TEXT DEFAULT 'open', resolved_value TEXT, resolved_by TEXT, resolved_at TEXT);
CREATE TABLE IF NOT EXISTS approvals(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, conflict_id INTEGER, user TEXT,
  decision TEXT, note TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS web_sources(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, url TEXT, fetched_at TEXT,
  robots_ok INTEGER, http_status INTEGER, content_hash TEXT);

CREATE INDEX IF NOT EXISTS idx_agent_runs_run ON agent_runs(run_id);
CREATE INDEX IF NOT EXISTS idx_audit_run ON audit_log(run_id);
CREATE INDEX IF NOT EXISTS idx_metrics_name ON metrics(name, period, facility);
