from __future__ import annotations

import json
from pathlib import Path

from .db import STANDARDS_DIR, connect


def _load_json(name: str) -> dict:
    return json.loads((STANDARDS_DIR / name).read_text(encoding="utf-8"))


def load_standards(db_path: Path | str | None = None) -> dict:
    """将标准种子数据写入数据库（先清空标准相关表）。"""
    terms = _load_json("terms.json")
    clauses = _load_json("clauses.json")
    evidence = _load_json("evidence_types.json")
    rules = _load_json("judgment_rules.json")
    weights = _load_json("weight_profiles.json")
    version = clauses.get("version", "CEEAA-2024")

    conn = connect(db_path)
    try:
        existing = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        for table in (
            "analysis_finding",
            "analysis_run",
            "course_link",
            "course_file",
            "course_entity",
            "weight_profile",
            "judgment_rule",
            "evidence_type",
            "standard_clause",
            "term",
        ):
            if table in existing:
                conn.execute(f"DELETE FROM {table}")

        for t in terms["terms"]:
            conn.execute(
                "INSERT INTO term(term_id, name, name_en, definition, version) VALUES (?,?,?,?,?)",
                (t["term_id"], t["name"], t.get("name_en"), t["definition"], version),
            )

        for c in clauses["clauses"]:
            conn.execute(
                """INSERT INTO standard_clause
                   (clause_id, parent_id, level, chapter, title, text, focus_lab, version)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (
                    c["clause_id"],
                    c.get("parent_id"),
                    c["level"],
                    c["chapter"],
                    c["title"],
                    c["text"],
                    1 if c.get("focus_lab") else 0,
                    version,
                ),
            )

        for e in evidence["evidence_types"]:
            conn.execute(
                """INSERT INTO evidence_type
                   (evidence_code, name, bind_clauses, required_level, version)
                   VALUES (?,?,?,?,?)""",
                (
                    e["evidence_code"],
                    e["name"],
                    json.dumps(e["bind_clauses"], ensure_ascii=False),
                    e["required_level"],
                    version,
                ),
            )

        for r in rules["rules"]:
            conn.execute(
                """INSERT INTO judgment_rule
                   (rule_id, bind_clauses, rule_type, expression, severity, title, suggestion, version)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (
                    r["rule_id"],
                    json.dumps(r["bind_clauses"], ensure_ascii=False),
                    r["rule_type"],
                    r["expression"],
                    r["severity"],
                    r["title"],
                    r["suggestion"],
                    version,
                ),
            )

        for p in weights["profiles"]:
            conn.execute(
                """INSERT INTO weight_profile
                   (profile_id, scene, version, description, weights_json, clause_group_map_json)
                   VALUES (?,?,?,?,?,?)""",
                (
                    p["profile_id"],
                    p["scene"],
                    p["version"],
                    p.get("description"),
                    json.dumps(p["weights"], ensure_ascii=False),
                    json.dumps(p["clause_group_map"], ensure_ascii=False),
                ),
            )

        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
            ("standard_version", version),
        )
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
            ("source_url", clauses.get("source_url", "")),
        )
        conn.commit()
        return {
            "version": version,
            "terms": len(terms["terms"]),
            "clauses": len(clauses["clauses"]),
            "evidence_types": len(evidence["evidence_types"]),
            "rules": len(rules["rules"]),
            "weight_profiles": len(weights["profiles"]),
        }
    finally:
        conn.close()
