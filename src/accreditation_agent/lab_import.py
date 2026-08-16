from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .db import ROOT, STANDARDS_DIR, connect
from .load_standards import load_standards

LAB_ROOT_CANDIDATES = [
    ROOT.parent / "实验资料_extracted",
    Path(r"d:\datawhale\实验资料_extracted"),
]

PROGRAM_ID = "PROG-DEMO-EE"
DEFAULT_DB = ROOT / "storage" / "lab_graph.db"

GUIDE_DIR_NAMES = {"实验指导书", "FPGA实验指导书"}
REPORT_DIR_NAMES = {"学生报告"}

RESOURCE_KEYWORDS = [
    ("STM32", "instrument", "4.3.5,4.6.1"),
    ("Arduino", "instrument", "4.3.5,4.6.1"),
    ("FPGA", "instrument", "4.3.5,4.6.1"),
    ("Multisim", "software", "4.3.5,4.6.2"),
    ("Verilog", "software", "4.3.5,4.6.2"),
    ("Icarus", "software", "4.3.5,4.6.2"),
    ("雷达", "instrument", "4.3.5,4.6.1"),
    ("毫米波", "instrument", "4.3.5,4.6.1"),
    ("MPU6050", "instrument", "4.3.5,4.6.1"),
    ("超声波", "instrument", "4.3.5,4.6.1"),
    ("示波器", "instrument", "4.3.5,4.6.1"),
]


def find_lab_root() -> Path:
    for p in LAB_ROOT_CANDIDATES:
        if p.exists():
            return p
    raise FileNotFoundError("未找到 实验资料_extracted 目录")


def _sid(*parts: str, prefix: str = "", n: int = 12) -> str:
    raw = "|".join(parts)
    h = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:n]
    return f"{prefix}{h}" if prefix else h


def _extract_course_code(name: str, files: list[Path]) -> str | None:
    for f in files:
        m = re.search(r"\[([A-Z0-9]+)\]", f.name)
        if m:
            return m.group(1)
        m = re.search(r"(B\d[A-Z0-9]+)", f.name)
        if m:
            return m.group(1)
    m = re.search(r"(B\d[A-Z0-9]+)", name)
    return m.group(1) if m else None


def _clean_experiment_name(filename: str) -> str:
    stem = Path(filename).stem
    stem = re.sub(r"\s*\(\d+\)$", "", stem)
    stem = re.sub(r"_?\d{8}.*$", "", stem)
    stem = re.sub(r"-\d+\.\d+$", "", stem)
    for prefix in [
        "电子信息基础实验指导书-",
        "电子信息基础实验指导书_",
        "电子设计基础训练指导书-",
        "电子信息综合实验指导书-",
        "单片机基础",
        "FPGA基础_",
    ]:
        if stem.startswith(prefix):
            stem = stem[len(prefix) :]
    stem = re.sub(r"^\d+[-_]", "", stem)
    stem = re.sub(r"^实验", "", stem)
    return stem.strip(" -_") or Path(filename).stem


def _guess_evidence_and_role(path: Path, in_guide_dir: bool, in_report_dir: bool) -> tuple[str, str]:
    name = path.name
    lower = name.lower()
    if in_report_dir:
        return "E-ASSIGN", "report"
    if "大纲" in name:
        return "E-4.1", "syllabus"
    if "评分" in name:
        return "E-ASSIGN", "score_sheet"
    if "清单" in name:
        return "E-LAB-GUIDE", "project_list"
    if in_guide_dir or "指导" in name or "手册" in name or "实验" in name:
        if "安全" in name:
            return "E-SAFETY", "safety"
        return "E-LAB-GUIDE", "lab_guide"
    if path.suffix.lower() in {".pdf", ".docx", ".doc"}:
        return "E-LAB-GUIDE", "other"
    return "E-LAB-GUIDE", "other"


def _parse_student_label(filename: str) -> str:
    # keep masked-ish: prefer student id patterns
    m = re.search(r"(20\d{6,8})", filename)
    if m:
        sid = m.group(1)
        return f"stu_{sid[-4:]}"
    m = re.search(r"(\d{8})", filename)
    if m:
        return f"stu_{m.group(1)[-4:]}"
    return "stu_anon"


def _match_experiment(title: str, experiments: list[dict]) -> str | None:
    for exp in experiments:
        if exp["name"] and exp["name"] in title:
            return exp["experiment_id"]
    # keyword overlap
    for exp in experiments:
        tokens = [t for t in re.split(r"[\s\-_/]+", exp["name"]) if len(t) >= 2]
        if tokens and sum(1 for t in tokens if t in title) >= max(1, len(tokens) // 2):
            return exp["experiment_id"]
    return None


def init_graph_db(db_path: Path | str | None = None) -> Path:
    from .db import connect as _connect

    path = Path(db_path) if db_path else DEFAULT_DB
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    schema = (ROOT / "schema" / "graph_schema.sql").read_text(encoding="utf-8")
    conn = _connect(path)
    try:
        conn.executescript(schema)
        conn.commit()
    finally:
        conn.close()
    load_standards(path)
    _seed_program_and_grs(path)
    return path


def _seed_program_and_grs(db_path: Path) -> None:
    clauses = json.loads((STANDARDS_DIR / "clauses.json").read_text(encoding="utf-8"))
    gr_clauses = [c for c in clauses["clauses"] if c["clause_id"].startswith("4.3.") and c["level"] == 2]
    conn = connect(db_path)
    try:
        conn.execute(
            """INSERT INTO program(program_id, name, school, discipline_category,
               standard_version, total_credits, practice_credits, math_science_credits, status, notes)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                PROGRAM_ID,
                "演示专业（电子信息实验教学）",
                "示例高校",
                "电子信息类",
                "CEEAA-2024",
                None,
                None,
                None,
                "active",
                "由实验资料_extracted 导入；学分等字段允许缺失",
            ),
        )
        for i, c in enumerate(gr_clauses, start=1):
            gr_id = f"GR-{c['clause_id'].replace('.', '')}"
            code = f"GR{i}"
            conn.execute(
                """INSERT INTO graduation_requirement
                   (gr_id, program_id, code, clause_id, title, statement, is_required_cover)
                   VALUES (?,?,?,?,?,?,1)""",
                (gr_id, PROGRAM_ID, code, c["clause_id"], c["title"], c["text"]),
            )
            ind_id = f"IND-{c['clause_id'].replace('.', '')}-1"
            conn.execute(
                """INSERT INTO indicator(indicator_id, gr_id, code, statement, measure_hint)
                   VALUES (?,?,?,?,?)""",
                (
                    ind_id,
                    gr_id,
                    f"{code}.1",
                    f"【默认指标点·待专业替换】能够在实验教学中体现「{c['title']}」相关能力。",
                    "实验报告 / 操作考核 / 项目作品",
                ),
            )
        conn.commit()
    finally:
        conn.close()


def import_lab_materials(lab_root: Path | str | None = None, db_path: Path | str | None = None) -> dict:
    root = Path(lab_root) if lab_root else find_lab_root()
    path = Path(db_path) if db_path else DEFAULT_DB
    if not path.exists():
        init_graph_db(path)

    conn = connect(path)
    stats = {
        "courses": 0,
        "experiments": 0,
        "artifacts": 0,
        "student_works": 0,
        "resources": 0,
        "relations": 0,
        "course_names": [],
    }

    try:
        # clear previous graph instance data but keep standards + program/GR
        for table in [
            "support_relation",
            "artifact_link",
            "artifact",
            "student_work",
            "resource",
            "knowledge_point",
            "experiment",
            "assessment_scheme",
            "course_objective",
            "course",
            "skill",
        ]:
            conn.execute(f"DELETE FROM {table}")

        course_dirs = [p for p in sorted(root.iterdir()) if p.is_dir()]
        for cdir in course_dirs:
            info = _import_one_course(conn, cdir)
            stats["courses"] += 1
            stats["experiments"] += info["experiments"]
            stats["artifacts"] += info["artifacts"]
            stats["student_works"] += info["student_works"]
            stats["resources"] += info["resources"]
            stats["relations"] += info["relations"]
            stats["course_names"].append(info["name"])

        conn.commit()
        stats["lab_root"] = str(root)
        stats["db"] = str(path)
        return stats
    finally:
        conn.close()


def _import_one_course(conn, cdir: Path) -> dict:
    name = cdir.name
    all_files = [p for p in cdir.rglob("*") if p.is_file()]
    course_code = _extract_course_code(name, all_files)
    course_id = "CRS-" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:10]

    conn.execute(
        """INSERT INTO course(course_id, program_id, course_code, name, course_type,
           credits, semester, source_dir, has_syllabus, notes)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            course_id,
            PROGRAM_ID,
            course_code,
            name,
            "lab",
            None,
            None,
            str(cdir),
            0,
            "自实验资料目录导入；缺失字段允许为空",
        ),
    )

    experiments: list[dict] = []
    artifacts = 0
    works = 0
    resources = 0
    relations = 0

    # 1) lab guides -> experiments
    guide_files: list[Path] = []
    for dname in GUIDE_DIR_NAMES:
        gdir = cdir / dname
        if gdir.exists():
            guide_files.extend(sorted(p for p in gdir.iterdir() if p.is_file()))
    # also root-level manuals that look like single lab books
    for p in cdir.iterdir():
        if p.is_file() and p.suffix.lower() in {".pdf", ".docx"}:
            if any(k in p.name for k in ("实验", "手册", "指导")) and "大纲" not in p.name and "评分" not in p.name and "清单" not in p.name:
                guide_files.append(p)

    # dedupe
    seen = set()
    uniq_guides = []
    for g in guide_files:
        key = str(g.resolve())
        if key not in seen:
            seen.add(key)
            uniq_guides.append(g)

    for seq, g in enumerate(uniq_guides, start=1):
        exp_name = _clean_experiment_name(g.name)
        exp_id = "EXP-" + hashlib.sha1(f"{course_id}|{g.name}".encode()).hexdigest()[:10]
        needs_tools = 1 if any(k in g.name for k, _, _ in RESOURCE_KEYWORDS) else 1
        conn.execute(
            """INSERT INTO experiment(experiment_id, course_id, code, name, seq, hours,
               difficulty, safety_required, needs_tools, description, source_file_hint)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                exp_id,
                course_id,
                f"E{seq:02d}",
                exp_name,
                seq,
                None,
                "基础",
                0,
                needs_tools,
                None,
                g.name,
            ),
        )
        experiments.append({"experiment_id": exp_id, "name": exp_name, "file": g.name})
        aid = _add_artifact(conn, g, cdir, evidence="E-LAB-GUIDE")
        artifacts += 1
        conn.execute(
            """INSERT OR IGNORE INTO artifact_link(artifact_id, entity_type, entity_id, role)
               VALUES (?,?,?,?)""",
            (aid, "experiment", exp_id, "lab_guide"),
        )
        conn.execute(
            """INSERT OR IGNORE INTO artifact_link(artifact_id, entity_type, entity_id, role)
               VALUES (?,?,?,?)""",
            (aid, "course", course_id, "lab_guide"),
        )

        # heuristic resource extraction
        for kw, rtype, clauses in RESOURCE_KEYWORDS:
            if kw in g.name or kw in exp_name:
                rid = "RES-" + hashlib.sha1(f"{course_id}|{kw}".encode()).hexdigest()[:10]
                exists = conn.execute("SELECT 1 FROM resource WHERE resource_id=?", (rid,)).fetchone()
                if not exists:
                    conn.execute(
                        """INSERT INTO resource(resource_id, program_id, course_id, name,
                           resource_type, safety_doc, bind_clauses, notes)
                           VALUES (?,?,?,?,?,?,?,?)""",
                        (
                            rid,
                            PROGRAM_ID,
                            course_id,
                            kw,
                            rtype,
                            0,
                            json.dumps(clauses.split(","), ensure_ascii=False),
                            "由文件名关键词自动抽取，可后补完善",
                        ),
                    )
                    resources += 1
                rel_id = "REL-" + hashlib.sha1(f"uses|{exp_id}|{rid}".encode()).hexdigest()[:12]
                conn.execute(
                    """INSERT OR IGNORE INTO support_relation
                       (relation_id, program_id, from_type, from_id, to_type, to_id,
                        relation_type, strength, rationale, bind_clause, source, status)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        rel_id,
                        PROGRAM_ID,
                        "experiment",
                        exp_id,
                        "resource",
                        rid,
                        "EXP_USES_RESOURCE",
                        "secondary",
                        f"文件名/实验名含「{kw}」",
                        "4.3.5",
                        "imported",
                        "active",
                    ),
                )
                relations += 1

        # weak default support to research / tools indicators for lab experiments
        for clause, strength, rationale in [
            ("4.3.4", "secondary", "实验项目默认关联「研究」能力（待人工确认强度）"),
            ("4.3.5", "secondary", "实验项目默认关联「现代工具」能力（待人工确认强度）"),
        ]:
            ind = conn.execute(
                "SELECT indicator_id FROM indicator WHERE indicator_id LIKE ?",
                (f"IND-{clause.replace('.', '')}-%",),
            ).fetchone()
            if not ind:
                continue
            rel_id = "REL-" + hashlib.sha1(f"sup|{exp_id}|{ind['indicator_id']}".encode()).hexdigest()[:12]
            conn.execute(
                """INSERT OR IGNORE INTO support_relation
                   (relation_id, program_id, from_type, from_id, to_type, to_id,
                    relation_type, strength, rationale, bind_clause, source, status)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rel_id,
                    PROGRAM_ID,
                    "experiment",
                    exp_id,
                    "indicator",
                    ind["indicator_id"],
                    "EXP_SUPPORTS_INDICATOR",
                    strength,
                    rationale,
                    clause,
                    "imported",
                    "active",
                ),
            )
            relations += 1

    # 2) syllabus / score / project list / other top-level files
    for p in cdir.iterdir():
        if not p.is_file():
            continue
        evidence, role = _guess_evidence_and_role(p, False, False)
        if role == "lab_guide" and any(g.resolve() == p.resolve() for g in uniq_guides):
            continue
        aid = _add_artifact(conn, p, cdir, evidence=evidence)
        artifacts += 1
        conn.execute(
            """INSERT OR IGNORE INTO artifact_link(artifact_id, entity_type, entity_id, role)
               VALUES (?,?,?,?)""",
            (aid, "course", course_id, role),
        )
        if role == "syllabus":
            conn.execute("UPDATE course SET has_syllabus=1 WHERE course_id=?", (course_id,))
        if role == "score_sheet":
            conn.execute(
                """INSERT OR IGNORE INTO assessment_scheme(scheme_id, course_id, name, method, data_available)
                   VALUES (?,?,?,?,?)""",
                (
                    "ASM-" + hashlib.sha1(course_id.encode()).hexdigest()[:10],
                    course_id,
                    "评分表/过程考核",
                    "存在评分表类材料",
                    1,
                ),
            )

    # 3) student reports
    for dname in REPORT_DIR_NAMES:
        rdir = cdir / dname
        if not rdir.exists():
            continue
        for p in sorted(rdir.iterdir()):
            if not p.is_file():
                continue
            aid = _add_artifact(conn, p, cdir, evidence="E-ASSIGN")
            artifacts += 1
            exp_id = _match_experiment(p.stem, experiments)
            work_id = "WRK-" + hashlib.sha1(str(p).encode()).hexdigest()[:10]
            conn.execute(
                """INSERT INTO student_work(work_id, course_id, experiment_id, work_type,
                   title, student_label, term, bind_clauses)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (
                    work_id,
                    course_id,
                    exp_id,
                    "report",
                    p.stem[:180],
                    _parse_student_label(p.name),
                    None,
                    json.dumps(["4.1.3", "4.7.1"], ensure_ascii=False),
                ),
            )
            works += 1
            conn.execute(
                """INSERT OR IGNORE INTO artifact_link(artifact_id, entity_type, entity_id, role)
                   VALUES (?,?,?,?)""",
                (aid, "student_work", work_id, "report"),
            )
            if exp_id:
                rel_id = "REL-" + hashlib.sha1(f"evid|{work_id}|{exp_id}".encode()).hexdigest()[:12]
                conn.execute(
                    """INSERT OR IGNORE INTO support_relation
                       (relation_id, program_id, from_type, from_id, to_type, to_id,
                        relation_type, strength, rationale, bind_clause, source, status)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        rel_id,
                        PROGRAM_ID,
                        "student_work",
                        work_id,
                        "experiment",
                        exp_id,
                        "WORK_EVIDENCES_EXP",
                        "primary",
                        "学生报告文件名匹配实验主题",
                        "4.1.3",
                        "imported",
                        "active",
                    ),
                )
                relations += 1
                conn.execute(
                    """INSERT OR IGNORE INTO artifact_link(artifact_id, entity_type, entity_id, role)
                       VALUES (?,?,?,?)""",
                    (aid, "experiment", exp_id, "report"),
                )

    # course supports indicators via having experiments (coarse)
    if experiments:
        for clause in ("4.3.4", "4.3.5", "4.4.4"):
            # 4.4.4 is chapter clause not indicator - skip indicator link for it
            if clause == "4.4.4":
                continue
            ind = conn.execute(
                "SELECT indicator_id FROM indicator WHERE indicator_id LIKE ?",
                (f"IND-{clause.replace('.', '')}-%",),
            ).fetchone()
            if not ind:
                continue
            rel_id = "REL-" + hashlib.sha1(f"csup|{course_id}|{ind['indicator_id']}".encode()).hexdigest()[:12]
            conn.execute(
                """INSERT OR IGNORE INTO support_relation
                   (relation_id, program_id, from_type, from_id, to_type, to_id,
                    relation_type, strength, rationale, bind_clause, source, status)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rel_id,
                    PROGRAM_ID,
                    "course",
                    course_id,
                    "indicator",
                    ind["indicator_id"],
                    "COURSE_SUPPORTS_INDICATOR",
                    "secondary",
                    "该课程含实验项目，粗粒度支撑对应毕业要求（待细化）",
                    clause,
                    "imported",
                    "active",
                ),
            )
            relations += 1

    return {
        "name": name,
        "experiments": len(experiments),
        "artifacts": artifacts,
        "student_works": works,
        "resources": resources,
        "relations": relations,
    }


def _add_artifact(conn, file_path: Path, course_root: Path, evidence: str) -> str:
    rel = str(file_path.resolve().relative_to(course_root.parent.resolve())).replace("\\", "/")
    # path unique across all courses: relative to lab root parent? use absolute hash + rel
    storage = str(file_path.resolve())
    aid = "ART-" + hashlib.sha1(storage.encode()).hexdigest()[:12]
    exists = conn.execute("SELECT artifact_id FROM artifact WHERE artifact_id=?", (aid,)).fetchone()
    if exists:
        return aid
    try:
        rel_path = str(file_path.resolve().relative_to(find_lab_root().resolve())).replace("\\", "/")
    except Exception:
        rel_path = file_path.name
    conn.execute(
        """INSERT INTO artifact(artifact_id, program_id, storage_path, file_name, mime,
           size_bytes, evidence_code, title, year_term, parse_status)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            aid,
            PROGRAM_ID,
            rel_path,
            file_path.name,
            file_path.suffix.lower(),
            file_path.stat().st_size if file_path.exists() else None,
            evidence,
            file_path.stem[:200],
            None,
            "pending",
        ),
    )
    return aid


def show_course(course_query: str, db_path: Path | str | None = None) -> str:
    path = Path(db_path) if db_path else DEFAULT_DB
    conn = connect(path)
    try:
        row = conn.execute(
            "SELECT * FROM course WHERE course_id=? OR name=? OR course_code=? OR name LIKE ?",
            (course_query, course_query, course_query, f"%{course_query}%"),
        ).fetchone()
        if not row:
            names = [r["name"] for r in conn.execute("SELECT name FROM course ORDER BY name")]
            return "未找到课程。现有课程：\n- " + "\n- ".join(names)

        cid = row["course_id"]
        lines = [
            f"# 课程关联视图：{row['name']}",
            "",
            "## 基本信息",
            f"- course_id: `{cid}`",
            f"- course_code: `{row['course_code'] or '（缺失）'}`",
            f"- course_type: {row['course_type']}",
            f"- program_id: `{row['program_id']}`",
            f"- source_dir: {row['source_dir']}",
            f"- has_syllabus: {'是' if row['has_syllabus'] else '否（可后补）'}",
            f"- credits: {row['credits'] if row['credits'] is not None else '（缺失）'}",
            "",
        ]

        # experiments
        exps = conn.execute(
            "SELECT * FROM experiment WHERE course_id=? ORDER BY seq", (cid,)
        ).fetchall()
        lines.append(f"## 实验项目（{len(exps)}） · 对应标准 4.4.4 / 4.3.4")
        if not exps:
            lines.append("- （缺失）尚无实验项目实体")
        for e in exps:
            lines.append(f"- `{e['code']}` {e['name']}  _(id={e['experiment_id']})_")
        lines.append("")

        # resources
        ress = conn.execute(
            "SELECT * FROM resource WHERE course_id=? ORDER BY name", (cid,)
        ).fetchall()
        lines.append(f"## 教学资源（{len(ress)}） · 对应标准 4.6.1 / 4.6.2 / 4.3.5")
        if not ress:
            lines.append("- （缺失）未自动识别到资源，可后补")
        for r in ress:
            lines.append(f"- {r['name']} [{r['resource_type']}]")
        lines.append("")

        # student works
        works = conn.execute(
            "SELECT * FROM student_work WHERE course_id=? ORDER BY title", (cid,)
        ).fetchall()
        lines.append(f"## 学生产出（{len(works)}） · 对应标准 4.1.3 / 4.7.1")
        if not works:
            lines.append("- （缺失）无学生报告/过程性材料")
        else:
            for w in works[:12]:
                exp = w["experiment_id"] or "未匹配实验"
                lines.append(f"- [{w['student_label']}] {w['title'][:60]}… → {exp}")
            if len(works) > 12:
                lines.append(f"- … 另有 {len(works) - 12} 份")
        lines.append("")

        # artifacts
        arts = conn.execute(
            """SELECT a.file_name, a.evidence_code, al.role
               FROM artifact_link al
               JOIN artifact a ON a.artifact_id=al.artifact_id
               WHERE al.entity_type='course' AND al.entity_id=?
               ORDER BY al.role, a.file_name""",
            (cid,),
        ).fetchall()
        lines.append(f"## 课程级佐证文件（{len(arts)}）")
        for a in arts:
            lines.append(f"- [{a['role']}/{a['evidence_code']}] {a['file_name']}")
        lines.append("")

        # relations
        rels = conn.execute(
            """SELECT * FROM support_relation
               WHERE (from_type='course' AND from_id=?)
                  OR (from_id IN (SELECT experiment_id FROM experiment WHERE course_id=?))
                  OR (from_id IN (SELECT work_id FROM student_work WHERE course_id=?))
               ORDER BY relation_type, from_type""",
            (cid, cid, cid),
        ).fetchall()
        lines.append(f"## 支撑关系（{len(rels)}） · 对应标准 4.4.1 等")

        # resolve readable endpoints
        def label(t, i):
            if t == "indicator":
                r = conn.execute(
                    """SELECT i.code, g.clause_id, g.title FROM indicator i
                       JOIN graduation_requirement g ON g.gr_id=i.gr_id
                       WHERE i.indicator_id=?""",
                    (i,),
                ).fetchone()
                return f"{r['clause_id']} {r['title']} ({r['code']})" if r else i
            if t == "experiment":
                r = conn.execute("SELECT code, name FROM experiment WHERE experiment_id=?", (i,)).fetchone()
                return f"{r['code']} {r['name']}" if r else i
            if t == "resource":
                r = conn.execute("SELECT name FROM resource WHERE resource_id=?", (i,)).fetchone()
                return r["name"] if r else i
            if t == "student_work":
                r = conn.execute("SELECT student_label, title FROM student_work WHERE work_id=?", (i,)).fetchone()
                return f"{r['student_label']}:{r['title'][:24]}" if r else i
            if t == "course":
                return row["name"]
            return f"{t}:{i}"

        by_type: dict[str, list] = {}
        for r in rels:
            by_type.setdefault(r["relation_type"], []).append(r)
        for rtype, items in by_type.items():
            lines.append(f"### {rtype}（{len(items)}）")
            for r in items[:20]:
                lines.append(
                    f"- {label(r['from_type'], r['from_id'])} → {label(r['to_type'], r['to_id'])}"
                    f"  〔{r['strength']} · 条款 {r['bind_clause'] or '-'}〕"
                )
            if len(items) > 20:
                lines.append(f"- … 另有 {len(items) - 20} 条")
            lines.append("")

        # assessment
        schemes = conn.execute(
            "SELECT * FROM assessment_scheme WHERE course_id=?", (cid,)
        ).fetchall()
        lines.append("## 评价方案 · 对应标准 4.7.1 / 4.1.3")
        if not schemes:
            lines.append("- （缺失）尚未建立评价方案")
        for s in schemes:
            lines.append(f"- {s['name']}: {s['method']} / 有数据={'是' if s['data_available'] else '否'}")

        lines.append("")
        lines.append("> 标注「缺失」的部分正是后续人工补录与智能体增强的操作空间。")
        return "\n".join(lines)
    finally:
        conn.close()
