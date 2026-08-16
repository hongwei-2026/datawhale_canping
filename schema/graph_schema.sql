-- v2 能力图谱关系数据库（对齐《数据库方案设计》）
PRAGMA foreign_keys = ON;

-- ========== A. 标准层 ==========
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
  bind_clauses TEXT NOT NULL,
  required_level TEXT NOT NULL,
  version TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS judgment_rule (
  rule_id TEXT PRIMARY KEY,
  bind_clauses TEXT NOT NULL,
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

-- ========== B. 图谱层 ==========
CREATE TABLE IF NOT EXISTS program (
  program_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  school TEXT,
  discipline_category TEXT,
  standard_version TEXT NOT NULL DEFAULT 'CEEAA-2024',
  total_credits REAL,
  practice_credits REAL,
  math_science_credits REAL,
  status TEXT NOT NULL DEFAULT 'active',
  notes TEXT
);

CREATE TABLE IF NOT EXISTS program_objective (
  objective_id TEXT PRIMARY KEY,
  program_id TEXT NOT NULL REFERENCES program(program_id) ON DELETE CASCADE,
  code TEXT,
  title TEXT,
  statement TEXT NOT NULL,
  bind_clause TEXT DEFAULT '4.2.1'
);

CREATE TABLE IF NOT EXISTS graduation_requirement (
  gr_id TEXT PRIMARY KEY,
  program_id TEXT NOT NULL REFERENCES program(program_id) ON DELETE CASCADE,
  code TEXT NOT NULL,
  clause_id TEXT NOT NULL,
  title TEXT NOT NULL,
  statement TEXT NOT NULL,
  is_required_cover INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS indicator (
  indicator_id TEXT PRIMARY KEY,
  gr_id TEXT NOT NULL REFERENCES graduation_requirement(gr_id) ON DELETE CASCADE,
  code TEXT NOT NULL,
  statement TEXT NOT NULL,
  measure_hint TEXT
);

CREATE TABLE IF NOT EXISTS skill (
  skill_id TEXT PRIMARY KEY,
  program_id TEXT NOT NULL REFERENCES program(program_id) ON DELETE CASCADE,
  code TEXT,
  name TEXT NOT NULL,
  category TEXT,
  description TEXT,
  related_clauses TEXT
);

CREATE TABLE IF NOT EXISTS course (
  course_id TEXT PRIMARY KEY,
  program_id TEXT NOT NULL REFERENCES program(program_id) ON DELETE CASCADE,
  course_code TEXT,
  name TEXT NOT NULL,
  course_type TEXT NOT NULL DEFAULT 'lab',
  credits REAL,
  semester TEXT,
  source_dir TEXT,
  has_syllabus INTEGER NOT NULL DEFAULT 0,
  notes TEXT
);

CREATE TABLE IF NOT EXISTS course_objective (
  co_id TEXT PRIMARY KEY,
  course_id TEXT NOT NULL REFERENCES course(course_id) ON DELETE CASCADE,
  code TEXT,
  statement TEXT NOT NULL,
  bind_clause TEXT DEFAULT '4.7.1'
);

CREATE TABLE IF NOT EXISTS assessment_scheme (
  scheme_id TEXT PRIMARY KEY,
  course_id TEXT NOT NULL REFERENCES course(course_id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  method TEXT,
  data_available INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS experiment (
  experiment_id TEXT PRIMARY KEY,
  course_id TEXT NOT NULL REFERENCES course(course_id) ON DELETE CASCADE,
  code TEXT,
  name TEXT NOT NULL,
  seq INTEGER,
  hours REAL,
  difficulty TEXT,
  safety_required INTEGER NOT NULL DEFAULT 0,
  needs_tools INTEGER NOT NULL DEFAULT 0,
  description TEXT,
  source_file_hint TEXT
);

CREATE TABLE IF NOT EXISTS knowledge_point (
  kp_id TEXT PRIMARY KEY,
  program_id TEXT REFERENCES program(program_id) ON DELETE SET NULL,
  course_id TEXT REFERENCES course(course_id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  description TEXT,
  related_clause TEXT DEFAULT '4.3.1'
);

CREATE TABLE IF NOT EXISTS resource (
  resource_id TEXT PRIMARY KEY,
  program_id TEXT REFERENCES program(program_id) ON DELETE SET NULL,
  course_id TEXT REFERENCES course(course_id) ON DELETE SET NULL,
  name TEXT NOT NULL,
  resource_type TEXT NOT NULL,
  safety_doc INTEGER NOT NULL DEFAULT 0,
  bind_clauses TEXT,
  notes TEXT
);

CREATE TABLE IF NOT EXISTS student_work (
  work_id TEXT PRIMARY KEY,
  course_id TEXT NOT NULL REFERENCES course(course_id) ON DELETE CASCADE,
  experiment_id TEXT REFERENCES experiment(experiment_id) ON DELETE SET NULL,
  work_type TEXT NOT NULL,
  title TEXT,
  student_label TEXT,
  term TEXT,
  bind_clauses TEXT DEFAULT '["4.1.3","4.7.1"]'
);

CREATE TABLE IF NOT EXISTS artifact (
  artifact_id TEXT PRIMARY KEY,
  program_id TEXT REFERENCES program(program_id) ON DELETE SET NULL,
  storage_path TEXT NOT NULL UNIQUE,
  file_name TEXT NOT NULL,
  mime TEXT,
  size_bytes INTEGER,
  evidence_code TEXT,
  title TEXT,
  year_term TEXT,
  parse_status TEXT DEFAULT 'pending',
  content_sha256 TEXT,
  content_prefix16 TEXT,
  name_norm TEXT
);

CREATE TABLE IF NOT EXISTS artifact_link (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  artifact_id TEXT NOT NULL REFERENCES artifact(artifact_id) ON DELETE CASCADE,
  entity_type TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  role TEXT NOT NULL,
  UNIQUE(artifact_id, entity_type, entity_id, role)
);

CREATE TABLE IF NOT EXISTS support_relation (
  relation_id TEXT PRIMARY KEY,
  program_id TEXT NOT NULL REFERENCES program(program_id) ON DELETE CASCADE,
  from_type TEXT NOT NULL,
  from_id TEXT NOT NULL,
  to_type TEXT NOT NULL,
  to_id TEXT NOT NULL,
  relation_type TEXT NOT NULL,
  strength TEXT DEFAULT 'secondary',
  weight REAL,
  rationale TEXT,
  bind_clause TEXT,
  source TEXT DEFAULT 'imported',
  status TEXT DEFAULT 'active'
);

CREATE INDEX IF NOT EXISTS idx_course_program ON course(program_id);
CREATE INDEX IF NOT EXISTS idx_exp_course ON experiment(course_id);
CREATE INDEX IF NOT EXISTS idx_work_course ON student_work(course_id);
CREATE INDEX IF NOT EXISTS idx_rel_from ON support_relation(from_type, from_id);
CREATE INDEX IF NOT EXISTS idx_rel_to ON support_relation(to_type, to_id);
CREATE INDEX IF NOT EXISTS idx_alink_entity ON artifact_link(entity_type, entity_id);

-- ========== C+. 文件 AI 洞察（可选增强，规则引擎只读） ==========
CREATE TABLE IF NOT EXISTS artifact_insight (
  insight_id TEXT PRIMARY KEY,
  artifact_id TEXT NOT NULL REFERENCES artifact(artifact_id) ON DELETE CASCADE,
  provider TEXT NOT NULL,
  modality TEXT NOT NULL DEFAULT 'text',
  summary TEXT,
  extracted_json TEXT NOT NULL DEFAULT '{}',
  confidence REAL,
  created_at TEXT NOT NULL,
  UNIQUE(artifact_id, provider, modality)
);
CREATE INDEX IF NOT EXISTS idx_insight_artifact ON artifact_insight(artifact_id);
