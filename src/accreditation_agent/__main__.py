from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .course_loader import import_course
from .db import DEFAULT_DB, ROOT, init_db
from .engine import analyze_course
from .load_standards import load_standards
from .report import render_markdown, write_report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="accreditation-agent",
        description="工程认证智能体（实验教学方向）— 标准驱动合规分析 CLI",
    )
    parser.add_argument(
        "--db",
        default=str(DEFAULT_DB),
        help=f"SQLite 路径（默认: {DEFAULT_DB})",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="初始化数据库并导入 CEEAA-2024 标准种子")

    p_import = sub.add_parser("import-course", help="导入一门实验课程目录")
    p_import.add_argument("path", help="课程根目录（含 meta.json 与分层文件夹）")

    p_analyze = sub.add_parser("analyze", help="对已导入课程执行规则分析")
    p_analyze.add_argument("course_id")
    p_analyze.add_argument("--profile", default="lab-support-v1")
    p_analyze.add_argument(
        "--out",
        default="",
        help="报告输出路径（.md）；默认 storage/reports/<course_id>.md",
    )

    p_demo = sub.add_parser("demo", help="导入示例课程并分析（完整 + 缺口）")

    p_show = sub.add_parser("show-standards", help="打印已入库标准摘要")

    p_serve = sub.add_parser("serve", help="启动统一浏览网站（标准+数据库）")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8766)
    p_serve.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")

    p_serve_data = sub.add_parser("serve-data", help="同 serve（兼容旧命令）")
    p_serve_data.add_argument("--host", default="127.0.0.1")
    p_serve_data.add_argument("--port", type=int, default=8766)
    p_serve_data.add_argument("--no-browser", action="store_true")

    p_serve_app = sub.add_parser("serve-app", help="启动统一浏览网站")
    p_serve_app.add_argument("--host", default="127.0.0.1")
    p_serve_app.add_argument("--port", type=int, default=8766)
    p_serve_app.add_argument("--no-browser", action="store_true")

    p_labs = sub.add_parser("import-labs", help="初始化图谱库并导入 实验资料_extracted")
    p_labs.add_argument(
        "--lab-root",
        default="",
        help="实验资料目录（默认自动查找 实验资料_extracted）",
    )

    p_course = sub.add_parser("show-course", help="查看一门课的图谱关联")
    p_course.add_argument("query", help="课程名 / course_code / course_id 关键词")

    p_zip = sub.add_parser("import-zip", help="按规范导入课程 ZIP（create/replace/supplement）")
    p_zip.add_argument("path", help="课程 ZIP 路径")
    p_zip.add_argument(
        "--mode",
        choices=["create", "replace", "supplement"],
        default="create",
        help="create=新建；replace=整包重写；supplement=增量补充",
    )
    p_zip.add_argument("--course-id", default="", help="覆盖 meta.json 中的 course_id")
    p_zip.add_argument("--no-ai", action="store_true", help="不做 AI 提醒（仍做规则结构检查）")

    p_tpl = sub.add_parser("make-zip-template", help="生成含全部二级标准空目录的课程 ZIP 模板")
    p_tpl.add_argument(
        "--out",
        default="",
        help="输出路径（默认 storage/templates/course_package_template.zip）",
    )

    sub.add_parser("make-demo-zips", help="生成演示 ZIP：新建课 + 单片机补充（好/坏 PDF）")

    args = parser.parse_args(argv)
    db = args.db

    if args.cmd == "init":
        path = init_db(db)
        stats = load_standards(db)
        print(f"数据库已初始化: {path}")
        print(json.dumps(stats, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "import-course":
        info = import_course(args.path, db)
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "analyze":
        result = analyze_course(args.course_id, profile_id=args.profile, db_path=db)
        out = args.out or str(ROOT / "storage" / "reports" / f"{args.course_id}.md")
        path = write_report(result, out)
        print(render_markdown(result))
        print(f"\n报告已写入: {path}")
        print(f"JSON: {path.with_suffix('.json')}")
        return 0 if result["summary"]["failed"] == 0 else 2

    if args.cmd == "demo":
        init_db(db)
        stats = load_standards(db)
        print("标准入库:", json.dumps(stats, ensure_ascii=False))
        samples = ROOT / "data" / "samples" / "courses"
        for name in ("demo_complete", "demo_gap"):
            info = import_course(samples / name, db)
            print("导入:", json.dumps(info, ensure_ascii=False))
            result = analyze_course(info["course_id"], db_path=db)
            out = ROOT / "storage" / "reports" / f"{info['course_id']}.md"
            write_report(result, out)
            print(f"\n===== {info['course_id']} =====")
            print(render_markdown(result))
            print(f"报告: {out}")
        return 0

    if args.cmd == "show-standards":
        from .db import connect

        conn = connect(db)
        try:
            version = conn.execute(
                "SELECT value FROM meta WHERE key='standard_version'"
            ).fetchone()
            if not version:
                print("尚未初始化，请先运行: python -m accreditation_agent init")
                return 1
            print("standard_version:", version["value"])
            print(
                "clauses:",
                conn.execute("SELECT COUNT(*) c FROM standard_clause").fetchone()["c"],
            )
            print(
                "rules:",
                conn.execute("SELECT COUNT(*) c FROM judgment_rule").fetchone()["c"],
            )
            print(
                "evidence_types:",
                conn.execute("SELECT COUNT(*) c FROM evidence_type").fetchone()["c"],
            )
            for row in conn.execute(
                "SELECT clause_id, title, focus_lab FROM standard_clause WHERE level=2 ORDER BY clause_id"
            ):
                flag = "*" if row["focus_lab"] else " "
                print(f" {flag} {row['clause_id']} {row['title']}")
        finally:
            conn.close()
        return 0

    if args.cmd in {"serve", "serve-data", "serve-app"}:
        from .lab_import import DEFAULT_DB as LAB_DB
        from .serve_app import serve_app

        db_path = args.db
        if str(args.db).endswith("accreditation.db"):
            db_path = str(LAB_DB)
        serve_app(
            host=args.host,
            port=args.port,
            db_path=db_path,
            open_browser=not args.no_browser,
        )
        return 0

    if args.cmd == "import-labs":
        from .lab_import import DEFAULT_DB as LAB_DB
        from .lab_import import init_graph_db, import_lab_materials, show_course

        db_path = db if Path(db).name != "accreditation.db" else str(LAB_DB)
        # default --db points to old MVP db; for labs use lab_graph.db unless user overrode meaningfully
        if args.db.endswith("accreditation.db"):
            db_path = str(LAB_DB)
        init_graph_db(db_path)
        stats = import_lab_materials(args.lab_root or None, db_path)
        print(json.dumps(stats, ensure_ascii=False, indent=2))
        # default showcase
        print("\n" + show_course("单片机基础", db_path))
        return 0

    if args.cmd == "show-course":
        from .lab_import import DEFAULT_DB as LAB_DB
        from .lab_import import show_course

        db_path = db if not args.db.endswith("accreditation.db") else str(LAB_DB)
        print(show_course(args.query, db_path))
        return 0

    if args.cmd == "import-zip":
        from .lab_import import DEFAULT_DB as LAB_DB
        from .zip_import import import_course_zip

        db_path = db if not args.db.endswith("accreditation.db") else str(LAB_DB)
        result = import_course_zip(
            args.path,
            mode=args.mode,
            db_path=db_path,
            use_ai_lint=not args.no_ai,
            course_id_override=args.course_id or None,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1

    if args.cmd == "make-zip-template":
        from .zip_import import build_template_zip

        out = build_template_zip(args.out or None)
        print(f"模板已生成: {out}")
        return 0

    if args.cmd == "make-demo-zips":
        from .demo_zips import build_all_demo_zips

        paths = build_all_demo_zips()
        print(json.dumps(paths, ensure_ascii=False, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
