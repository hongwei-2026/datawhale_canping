#!/usr/bin/env python3
"""验证课程入库后，数据确实写在 SQLite 业务库（而非仅前端展示）。

用法：
  cd accreditation-agent
  set PYTHONPATH=src
  python scripts/verify_db_after_import.py
  python scripts/verify_db_after_import.py --course-id CRS-xxxxxxxx
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "storage" / "lab_graph.db"
PACKAGE_STORE = ROOT / "storage" / "course_packages"


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify accreditation-agent SQLite after ZIP import")
    ap.add_argument("--db", default=str(DEFAULT_DB), help="SQLite path")
    ap.add_argument("--course-id", default="", help="Optional course_id to focus")
    ap.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    args = ap.parse_args()

    db = Path(args.db)
    report: dict = {
        "db_path": str(db.resolve()),
        "db_exists": db.is_file(),
        "package_store": str(PACKAGE_STORE.resolve()),
        "ok": False,
        "tables": {},
        "courses": [],
        "focus": None,
        "checks": [],
    }

    if not db.is_file():
        report["checks"].append({"name": "db_file", "pass": False, "detail": "库文件不存在"})
        print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else _fmt(report))
        return 2

    report["checks"].append(
        {"name": "db_file", "pass": True, "detail": f"大小 {db.stat().st_size} bytes"}
    )

    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        tables = [
            "course",
            "experiment",
            "artifact",
            "artifact_link",
            "student_work",
            "resource",
            "support_relation",
        ]
        for t in tables:
            try:
                n = conn.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"]
                report["tables"][t] = n
            except sqlite3.Error as e:
                report["tables"][t] = None
                report["checks"].append({"name": f"table_{t}", "pass": False, "detail": str(e)})

        rows = conn.execute(
            "SELECT course_id, name, source_dir, semester FROM course ORDER BY name"
        ).fetchall()
        report["courses"] = [dict(r) for r in rows]
        report["checks"].append(
            {
                "name": "has_courses",
                "pass": len(rows) > 0,
                "detail": f"course 表 {len(rows)} 门课",
            }
        )

        focus_id = args.course_id.strip()
        if not focus_id and rows:
            focus_id = rows[-1]["course_id"]  # 最近插入不一定是最后一行，但便于演示

        if focus_id:
            c = conn.execute(
                "SELECT * FROM course WHERE course_id=?", (focus_id,)
            ).fetchone()
            exp_n = conn.execute(
                "SELECT COUNT(*) c FROM experiment WHERE course_id=?", (focus_id,)
            ).fetchone()["c"]
            art_n = conn.execute(
                """SELECT COUNT(DISTINCT a.artifact_id) c
                   FROM artifact a
                   JOIN artifact_link al ON al.artifact_id=a.artifact_id
                   WHERE (al.entity_type='course' AND al.entity_id=?)
                      OR (al.entity_type='experiment' AND al.entity_id IN
                          (SELECT experiment_id FROM experiment WHERE course_id=?))
                      OR (al.entity_type='student_work' AND al.entity_id IN
                          (SELECT work_id FROM student_work WHERE course_id=?))""",
                (focus_id, focus_id, focus_id),
            ).fetchone()["c"]
            work_n = conn.execute(
                "SELECT COUNT(*) c FROM student_work WHERE course_id=?", (focus_id,)
            ).fetchone()["c"]
            rel_n = conn.execute(
                """SELECT COUNT(*) c FROM support_relation
                   WHERE (from_type='experiment' AND from_id IN
                          (SELECT experiment_id FROM experiment WHERE course_id=?))
                      OR (from_type='course' AND from_id=?)""",
                (focus_id, focus_id),
            ).fetchone()["c"]
            pkg = Path(c["source_dir"]) if c and c["source_dir"] else PACKAGE_STORE / focus_id
            report["focus"] = {
                "course_id": focus_id,
                "name": c["name"] if c else None,
                "experiments": exp_n,
                "artifacts": art_n,
                "student_works": work_n,
                "support_relations": rel_n,
                "package_dir": str(pkg),
                "package_dir_exists": pkg.is_dir(),
            }
            report["checks"].append(
                {
                    "name": "focus_course_row",
                    "pass": c is not None,
                    "detail": f"{focus_id} → {c['name'] if c else 'NOT FOUND'}",
                }
            )
            report["checks"].append(
                {
                    "name": "focus_has_any_evidence",
                    "pass": (exp_n + art_n + work_n) > 0,
                    "detail": f"experiment={exp_n}, artifact≈{art_n}, student_work={work_n}",
                }
            )
            report["checks"].append(
                {
                    "name": "package_files_on_disk",
                    "pass": pkg.is_dir(),
                    "detail": str(pkg),
                }
            )
    finally:
        conn.close()

    report["ok"] = all(c.get("pass") for c in report["checks"])
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(_fmt(report))
    return 0 if report["ok"] else 1


def _fmt(report: dict) -> str:
    lines = [
        "=== 数据库落库验证 ===",
        f"库文件: {report['db_path']}",
        f"存在: {report['db_exists']}",
        f"课程包目录: {report['package_store']}",
        "",
        "表行数:",
    ]
    for k, v in (report.get("tables") or {}).items():
        lines.append(f"  - {k}: {v}")
    lines.append("")
    lines.append("检查项:")
    for c in report.get("checks") or []:
        mark = "PASS" if c.get("pass") else "FAIL"
        lines.append(f"  [{mark}] {c.get('name')}: {c.get('detail')}")
    focus = report.get("focus")
    if focus:
        lines.append("")
        lines.append("焦点课程:")
        for k, v in focus.items():
            lines.append(f"  - {k}: {v}")
    lines.append("")
    lines.append("总结: " + ("OK — 数据在 SQLite 中可查" if report.get("ok") else "有失败项，请对照 FAIL"))
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
