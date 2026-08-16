-- Engineering Accreditation Agent schema (SQLite)
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS term (
  term_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  name_en TEXT,
  definition TEXT NOT NULL,
  version TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS standard_clause (
  clause_id TEXT PRIMARY KEY,
  parent_id TEXT,
  level INTEGER NOT NULL,
  chapter TEXT NOT NULL,
  title TEXT NOT NULL,
  text TEXT NOT NULL,
  focus_lab INTEGER NOT NULL DEFAULT 0,
  version TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS evidence_type (
  evidence_code TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  bind_clauses TEXT NOT NULL, -- JSON array
  required_level TEXT NOT NULL,
  version TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS judgment_rule (
  rule_id TEXT PRIMARY KEY,
  bind_clauses TEXT NOT NULL, -- JSON array
  rule_type TEXT NOT NULL,
  expression TEXT NOT NULL,
  severity TEXT NOT NULL,
  title TEXT NOT NULL,
  suggestion TEXT NOT NULL,
  version TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS weight_profile (
  profile_id TEXT PRIMARY KEY,
  scene TEXT NOT NULL,
  version TEXT NOT NULL,
  description TEXT,
  weights_json TEXT NOT NULL,
  clause_group_map_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS course (
  course_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  course_type TEXT NOT NULL, -- lab / practice / theory
  total_credits REAL,
  practice_credits REAL,
  math_science_credits REAL,
  source_path TEXT,
  imported_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS course_entity (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  course_id TEXT NOT NULL REFERENCES course(course_id) ON DELETE CASCADE,
  entity_type TEXT NOT NULL, -- outcome/skill/course_doc/experiment/knowledge/resource/assignment
  entity_key TEXT NOT NULL,
  title TEXT,
  meta_json TEXT,
  UNIQUE(course_id, entity_type, entity_key)
);

CREATE TABLE IF NOT EXISTS course_file (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  course_id TEXT NOT NULL REFERENCES course(course_id) ON DELETE CASCADE,
  entity_type TEXT,
  entity_key TEXT,
  rel_path TEXT NOT NULL,
  tags_json TEXT
);

CREATE TABLE IF NOT EXISTS course_link (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  course_id TEXT NOT NULL REFERENCES course(course_id) ON DELETE CASCADE,
  from_type TEXT NOT NULL,
  from_key TEXT NOT NULL,
  to_type TEXT NOT NULL,
  to_key TEXT NOT NULL,
  link_type TEXT NOT NULL DEFAULT 'supports'
);

CREATE TABLE IF NOT EXISTS analysis_run (
  run_id INTEGER PRIMARY KEY AUTOINCREMENT,
  course_id TEXT NOT NULL REFERENCES course(course_id) ON DELETE CASCADE,
  profile_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  summary_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS analysis_finding (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER NOT NULL REFERENCES analysis_run(run_id) ON DELETE CASCADE,
  rule_id TEXT NOT NULL,
  passed INTEGER NOT NULL,
  severity TEXT NOT NULL,
  conclusion TEXT NOT NULL,
  bind_clauses TEXT NOT NULL,
  process TEXT NOT NULL,
  weight_contribution REAL,
  suggestion TEXT NOT NULL,
  detail_json TEXT
);
