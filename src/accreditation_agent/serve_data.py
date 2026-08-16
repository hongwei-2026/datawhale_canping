from __future__ import annotations

import argparse
import functools
import json
import mimetypes
import sqlite3
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from .db import ROOT, connect
from .lab_import import DEFAULT_DB

WEB_DIR = ROOT / "web-data"

# 库表设计说明（对应《数据库方案设计》）
TABLE_META = [
    {
        "name": "program",
        "standard": "4.2 / 4.4.2 / 4.4.4",
        "meaning": "认证对象（专业）。跨学科复用同一结构，换专业数据即可。",
        "fields": [
            {"name": "program_id", "desc": "专业主键"},
            {"name": "name", "desc": "专业名称"},
            {"name": "discipline_category", "desc": "专业类（预留补充标准扩展）"},
            {"name": "standard_version", "desc": "标准版本，默认 CEEAA-2024"},
            {"name": "total_credits / practice_credits", "desc": "学分（可空，支撑比例类判定）"},
        ],
    },
    {
        "name": "graduation_requirement",
        "standard": "4.3.1–4.3.11",
        "meaning": "毕业要求能力主轴。每条强制绑定 clause_id。",
        "fields": [
            {"name": "gr_id", "desc": "毕业要求主键"},
            {"name": "clause_id", "desc": "对应标准条款号"},
            {"name": "title / statement", "desc": "名称与表述"},
        ],
    },
    {
        "name": "indicator",
        "standard": "4.3 可衡量 / 4.7.1",
        "meaning": "毕业要求指标点。实验/课程应支撑到指标点。",
        "fields": [
            {"name": "indicator_id", "desc": "指标点主键"},
            {"name": "gr_id", "desc": "所属毕业要求"},
            {"name": "statement", "desc": "可观测描述（可先用默认，后替换）"},
        ],
    },
    {
        "name": "course",
        "standard": "4.4.1 / 4.4.3 / 4.4.4",
        "meaning": "实验课程容器，课程图谱查询根节点。",
        "fields": [
            {"name": "course_id", "desc": "课程主键"},
            {"name": "course_code", "desc": "课程代码（可空）"},
            {"name": "course_type", "desc": "lab/practice/…"},
            {"name": "has_syllabus", "desc": "是否已挂大纲证据"},
        ],
    },
    {
        "name": "experiment",
        "standard": "4.4.4 / 4.3.4",
        "meaning": "实验项目最小业务单元，通常来自指导书。",
        "fields": [
            {"name": "experiment_id", "desc": "实验主键"},
            {"name": "name / code / seq", "desc": "名称、编号、顺序"},
            {"name": "needs_tools", "desc": "是否依赖现代工具"},
        ],
    },
    {
        "name": "resource",
        "standard": "4.6.1 / 4.6.2 / 4.3.5",
        "meaning": "实验室设备、软件、平台等教学资源。",
        "fields": [
            {"name": "resource_id", "desc": "资源主键"},
            {"name": "resource_type", "desc": "instrument/software/lab_facility…"},
            {"name": "name", "desc": "资源名称"},
        ],
    },
    {
        "name": "student_work",
        "standard": "4.1.3 / 4.7.1 / 4.3.4",
        "meaning": "学生学习产出（报告等），区别于教师设计材料。",
        "fields": [
            {"name": "work_id", "desc": "产出主键"},
            {"name": "experiment_id", "desc": "关联实验（可空）"},
            {"name": "student_label", "desc": "脱敏学生标识"},
        ],
    },
    {
        "name": "artifact",
        "standard": "评估=收集证据（第3章）",
        "meaning": "佐证文件载体；用 evidence_code 标明证据类型。",
        "fields": [
            {"name": "artifact_id", "desc": "文件主键"},
            {"name": "storage_path", "desc": "相对路径"},
            {"name": "evidence_code", "desc": "证据类型编码"},
        ],
    },
    {
        "name": "artifact_link",
        "standard": "各条款证据指向",
        "meaning": "文件挂到课程/实验/学生产出等实体。",
        "fields": [
            {"name": "entity_type / entity_id", "desc": "目标实体"},
            {"name": "role", "desc": "syllabus/lab_guide/report…"},
        ],
    },
    {
        "name": "support_relation",
        "standard": "4.4.1 等",
        "meaning": "能力图谱的边：支撑/使用/证明等关系。",
        "fields": [
            {"name": "relation_type", "desc": "EXP_SUPPORTS_INDICATOR 等"},
            {"name": "strength", "desc": "primary/secondary/weak"},
            {"name": "bind_clause", "desc": "该边主要服务的标准条款"},
        ],
    },
    {
        "name": "assessment_scheme",
        "standard": "4.7.1 / 4.1.3",
        "meaning": "课程评价方案（如何评价达成）。",
        "fields": [
            {"name": "method", "desc": "评价方法"},
            {"name": "data_available", "desc": "是否已有评价数据"},
        ],
    },
    {
        "name": "standard_clause",
        "standard": "CEEAA-2024 全文",
        "meaning": "标准条款库（分析依据）。",
        "fields": [
            {"name": "clause_id", "desc": "条款号"},
            {"name": "text", "desc": "标准原文"},
            {"name": "focus_lab", "desc": "是否实验教学高相关"},
        ],
    },
]


def _json_response(handler: SimpleHTTPRequestHandler, obj, code: int = 200, *, cookies: list[str] | None = None) -> None:
    data = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "no-cache")
    for c in cookies or []:
        handler.send_header("Set-Cookie", c)
    handler.end_headers()
    handler.wfile.write(data)


def _row_to_dict(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def _label(conn: sqlite3.Connection, typ: str, eid: str) -> str:
    if typ == "course":
        r = conn.execute("SELECT name FROM course WHERE course_id=?", (eid,)).fetchone()
        return r["name"] if r else eid
    if typ == "experiment":
        r = conn.execute("SELECT code, name FROM experiment WHERE experiment_id=?", (eid,)).fetchone()
        return f"{r['code'] or ''} {r['name']}".strip() if r else eid
    if typ == "resource":
        r = conn.execute("SELECT name FROM resource WHERE resource_id=?", (eid,)).fetchone()
        return r["name"] if r else eid
    if typ == "indicator":
        r = conn.execute(
            """SELECT i.code, g.clause_id, g.title FROM indicator i
               JOIN graduation_requirement g ON g.gr_id=i.gr_id
               WHERE i.indicator_id=?""",
            (eid,),
        ).fetchone()
        return f"{r['clause_id']} {r['title']} ({r['code']})" if r else eid
    if typ == "student_work":
        r = conn.execute(
            "SELECT student_label, title FROM student_work WHERE work_id=?", (eid,)
        ).fetchone()
        if not r:
            return eid
        title = (r["title"] or "")[:28]
        return f"{r['student_label']}:{title}"
    return f"{typ}:{eid}"


def _enrich_relation(conn, row) -> dict:
    d = _row_to_dict(row)
    d["from_label"] = _label(conn, d["from_type"], d["from_id"])
    d["to_label"] = _label(conn, d["to_type"], d["to_id"])
    return d


def handle_api(handler: SimpleHTTPRequestHandler, db_path: Path, path: str) -> bool:
    if not path.startswith("/api/"):
        return False
    if not db_path.exists():
        _json_response(
            handler,
            {"error": "数据库不存在，请先运行 python -m accreditation_agent import-labs"},
            404,
        )
        return True

    conn = connect(db_path)
    try:
        if path == "/api/stats":
            def cnt(table):
                try:
                    return conn.execute(f"SELECT COUNT(*) c FROM {table}").fetchone()["c"]
                except sqlite3.Error:
                    return 0

            _json_response(
                handler,
                {
                    "db_name": db_path.name,
                    "db_path": str(db_path),
                    "courses": cnt("course"),
                    "experiments": cnt("experiment"),
                    "resources": cnt("resource"),
                    "student_works": cnt("student_work"),
                    "artifacts": cnt("artifact"),
                    "relations": cnt("support_relation"),
                    "graduation_requirements": cnt("graduation_requirement"),
                },
            )
            return True

        if path == "/api/schema":
            tables = []
            for meta in TABLE_META:
                name = meta["name"]
                exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
                ).fetchone()
                row_count = 0
                sample_columns: list[str] = []
                sample_rows: list[dict] = []
                if exists:
                    row_count = conn.execute(f"SELECT COUNT(*) c FROM {name}").fetchone()["c"]
                    rows = conn.execute(f"SELECT * FROM {name} LIMIT 20").fetchall()
                    if rows:
                        sample_columns = list(rows[0].keys())
                        sample_rows = [_row_to_dict(r) for r in rows]
                tables.append({**meta, "row_count": row_count, "sample_columns": sample_columns, "sample_rows": sample_rows})
            _json_response(handler, {"tables": tables})
            return True

        if path == "/api/courses":
            items = []
            for c in conn.execute("SELECT * FROM course ORDER BY name").fetchall():
                d = _row_to_dict(c)
                d["experiment_count"] = conn.execute(
                    "SELECT COUNT(*) c FROM experiment WHERE course_id=?", (c["course_id"],)
                ).fetchone()["c"]
                d["relation_count"] = conn.execute(
                    """SELECT COUNT(*) c FROM support_relation
                       WHERE (from_type='course' AND from_id=?)
                          OR from_id IN (SELECT experiment_id FROM experiment WHERE course_id=?)
                          OR from_id IN (SELECT work_id FROM student_work WHERE course_id=?)""",
                    (c["course_id"], c["course_id"], c["course_id"]),
                ).fetchone()["c"]
                items.append(d)
            _json_response(handler, {"items": items})
            return True

        if path.startswith("/api/courses/"):
            cid = unquote(path[len("/api/courses/") :])
            course = conn.execute("SELECT * FROM course WHERE course_id=?", (cid,)).fetchone()
            if not course:
                _json_response(handler, {"error": "course not found"}, 404)
                return True
            program = conn.execute(
                "SELECT * FROM program WHERE program_id=?", (course["program_id"],)
            ).fetchone()
            experiments = [
                _row_to_dict(r)
                for r in conn.execute(
                    "SELECT * FROM experiment WHERE course_id=? ORDER BY seq", (cid,)
                ).fetchall()
            ]
            resources = [
                _row_to_dict(r)
                for r in conn.execute(
                    "SELECT * FROM resource WHERE course_id=? ORDER BY name", (cid,)
                ).fetchall()
            ]
            works = [
                _row_to_dict(r)
                for r in conn.execute(
                    "SELECT * FROM student_work WHERE course_id=? ORDER BY title", (cid,)
                ).fetchall()
            ]
            artifacts = [
                _row_to_dict(r)
                for r in conn.execute(
                    """SELECT a.file_name, a.evidence_code, a.storage_path, al.role
                       FROM artifact_link al JOIN artifact a ON a.artifact_id=al.artifact_id
                       WHERE al.entity_type='course' AND al.entity_id=?
                       ORDER BY al.role, a.file_name""",
                    (cid,),
                ).fetchall()
            ]
            rels = [
                _enrich_relation(conn, r)
                for r in conn.execute(
                    """SELECT * FROM support_relation
                       WHERE (from_type='course' AND from_id=?)
                          OR from_id IN (SELECT experiment_id FROM experiment WHERE course_id=?)
                          OR from_id IN (SELECT work_id FROM student_work WHERE course_id=?)
                       ORDER BY relation_type""",
                    (cid, cid, cid),
                ).fetchall()
            ]
            schemes = [
                _row_to_dict(r)
                for r in conn.execute(
                    "SELECT * FROM assessment_scheme WHERE course_id=?", (cid,)
                ).fetchall()
            ]
            _json_response(
                handler,
                {
                    "course": _row_to_dict(course),
                    "program": _row_to_dict(program),
                    "experiments": experiments,
                    "resources": resources,
                    "student_works": works,
                    "artifacts": artifacts,
                    "relations": rels,
                    "assessment_schemes": schemes,
                },
            )
            return True

        if path == "/api/graduation-requirements":
            items = []
            for g in conn.execute(
                "SELECT * FROM graduation_requirement ORDER BY clause_id"
            ).fetchall():
                d = _row_to_dict(g)
                ind = conn.execute(
                    "SELECT code, statement FROM indicator WHERE gr_id=? ORDER BY code LIMIT 1",
                    (g["gr_id"],),
                ).fetchone()
                d["indicator_code"] = ind["code"] if ind else None
                d["indicator_statement"] = ind["statement"] if ind else None
                items.append(d)
            _json_response(handler, {"items": items})
            return True

        if path == "/api/relations":
            rows = conn.execute(
                "SELECT * FROM support_relation ORDER BY relation_type LIMIT 300"
            ).fetchall()
            items = [_enrich_relation(conn, r) for r in rows]
            by_type: dict[str, int] = {}
            for r in conn.execute(
                "SELECT relation_type, COUNT(*) c FROM support_relation GROUP BY relation_type"
            ).fetchall():
                by_type[r["relation_type"]] = r["c"]
            total = conn.execute("SELECT COUNT(*) c FROM support_relation").fetchone()["c"]
            _json_response(handler, {"items": items, "by_type": by_type, "total": total})
            return True

        if path == "/api/artifacts":
            rows = conn.execute(
                "SELECT evidence_code, file_name, storage_path FROM artifact ORDER BY file_name LIMIT 300"
            ).fetchall()
            total = conn.execute("SELECT COUNT(*) c FROM artifact").fetchone()["c"]
            _json_response(
                handler,
                {"items": [_row_to_dict(r) for r in rows], "total": total},
            )
            return True

        _json_response(handler, {"error": "unknown api"}, 404)
        return True
    finally:
        conn.close()


class DataHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, web_dir: Path, db_path: Path, **kwargs):
        self.web_dir = web_dir
        self.db_path = db_path
        super().__init__(*args, directory=str(web_dir), **kwargs)

    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if handle_api(self, self.db_path, path):
            return
        if path in ("/", "/index.html"):
            self.path = "/index.html"
        return super().do_GET()

    def log_message(self, fmt: str, *args) -> None:
        print(f"[data-web] {self.address_string()} - {fmt % args}")


def serve_data(
    host: str = "127.0.0.1",
    port: int = 8766,
    db_path: Path | str | None = None,
    open_browser: bool = True,
) -> None:
    db = Path(db_path) if db_path else DEFAULT_DB
    if not WEB_DIR.exists():
        raise FileNotFoundError(f"缺少前端目录: {WEB_DIR}")
    handler = functools.partial(DataHandler, web_dir=WEB_DIR, db_path=db)
    server = ThreadingHTTPServer((host, port), handler)
    url = f"http://{host}:{port}/"
    print(f"数据库浏览站点: {url}")
    print(f"数据库文件: {db}")
    print("按 Ctrl+C 停止")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="启动能力图谱数据库浏览网站")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    serve_data(host=args.host, port=args.port, db_path=args.db, open_browser=not args.no_browser)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
