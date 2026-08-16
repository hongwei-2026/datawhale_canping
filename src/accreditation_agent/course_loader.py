from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .db import connect

LAYER_MAP = {
    "01_outcomes": "outcome",
    "02_skills": "skill",
    "03_course": "course_doc",
    "04_experiments": "experiment",
    "05_knowledge": "knowledge",
    "06_resources": "resource",
    "07_assignments": "assignment",
}

REQUIRED_DIRS = list(LAYER_MAP.keys())


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _list_files(base: Path) -> list[Path]:
    if not base.exists():
        return []
    return [p for p in base.rglob("*") if p.is_file() and p.name != ".gitkeep"]


def import_course(course_dir: Path | str, db_path: Path | str | None = None) -> dict:
    """从分层文件夹导入一门实验课程。"""
    root = Path(course_dir).resolve()
    meta_path = root / "meta.json"
    links_path = root / "links.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"缺少 meta.json: {meta_path}")

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    links = []
    if links_path.exists():
        links = json.loads(links_path.read_text(encoding="utf-8")).get("links", [])

    course_id = meta["course_id"]
    conn = connect(db_path)
    try:
        # replace existing course
        conn.execute("DELETE FROM course WHERE course_id = ?", (course_id,))
        conn.execute(
            """INSERT INTO course
               (course_id, name, course_type, total_credits, practice_credits,
                math_science_credits, source_path, imported_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                course_id,
                meta.get("name", course_id),
                meta.get("course_type", "lab"),
                meta.get("total_credits"),
                meta.get("practice_credits"),
                meta.get("math_science_credits"),
                str(root),
                _now(),
            ),
        )

        # outcomes declared in meta
        for oc in meta.get("outcomes", []):
            conn.execute(
                """INSERT INTO course_entity(course_id, entity_type, entity_key, title, meta_json)
                   VALUES (?,?,?,?,?)""",
                (
                    course_id,
                    "outcome",
                    oc["key"],
                    oc.get("title", oc["key"]),
                    json.dumps(oc, ensure_ascii=False),
                ),
            )

        for skill in meta.get("skills", []):
            conn.execute(
                """INSERT INTO course_entity(course_id, entity_type, entity_key, title, meta_json)
                   VALUES (?,?,?,?,?)""",
                (
                    course_id,
                    "skill",
                    skill["key"],
                    skill.get("title", skill["key"]),
                    json.dumps(skill, ensure_ascii=False),
                ),
            )

        # scan layer folders
        for folder, etype in LAYER_MAP.items():
            layer = root / folder
            if etype == "experiment":
                if not layer.exists():
                    continue
                for child in sorted(layer.iterdir()):
                    if not child.is_dir():
                        continue
                    files = _list_files(child)
                    conn.execute(
                        """INSERT INTO course_entity(course_id, entity_type, entity_key, title, meta_json)
                           VALUES (?,?,?,?,?)""",
                        (
                            course_id,
                            "experiment",
                            child.name,
                            child.name,
                            json.dumps({"file_count": len(files)}, ensure_ascii=False),
                        ),
                    )
                    for f in files:
                        tags = _infer_tags(f)
                        conn.execute(
                            """INSERT INTO course_file(course_id, entity_type, entity_key, rel_path, tags_json)
                               VALUES (?,?,?,?,?)""",
                            (
                                course_id,
                                "experiment",
                                child.name,
                                str(f.relative_to(root)).replace("\\", "/"),
                                json.dumps(tags, ensure_ascii=False),
                            ),
                        )
            else:
                files = _list_files(layer)
                # create a bucket entity if files exist or for tracking emptiness
                bucket_key = folder
                conn.execute(
                    """INSERT INTO course_entity(course_id, entity_type, entity_key, title, meta_json)
                       VALUES (?,?,?,?,?)""",
                    (
                        course_id,
                        etype,
                        bucket_key,
                        folder,
                        json.dumps({"file_count": len(files)}, ensure_ascii=False),
                    ),
                )
                for f in files:
                    tags = _infer_tags(f)
                    conn.execute(
                        """INSERT INTO course_file(course_id, entity_type, entity_key, rel_path, tags_json)
                           VALUES (?,?,?,?,?)""",
                        (
                            course_id,
                            etype,
                            bucket_key,
                            str(f.relative_to(root)).replace("\\", "/"),
                            json.dumps(tags, ensure_ascii=False),
                        ),
                    )

        # also register course-level docs from meta.course_goals / assessment flags via synthetic files check
        for link in links:
            conn.execute(
                """INSERT INTO course_link(course_id, from_type, from_key, to_type, to_key, link_type)
                   VALUES (?,?,?,?,?,?)""",
                (
                    course_id,
                    link["from_type"],
                    link["from_key"],
                    link["to_type"],
                    link["to_key"],
                    link.get("link_type", "supports"),
                ),
            )

        conn.commit()
        return {
            "course_id": course_id,
            "name": meta.get("name", course_id),
            "entities": conn.execute(
                "SELECT COUNT(*) AS c FROM course_entity WHERE course_id=?", (course_id,)
            ).fetchone()["c"],
            "files": conn.execute(
                "SELECT COUNT(*) AS c FROM course_file WHERE course_id=?", (course_id,)
            ).fetchone()["c"],
            "links": len(links),
            "missing_dirs": [d for d in REQUIRED_DIRS if not (root / d).exists()],
        }
    finally:
        conn.close()


def _infer_tags(path: Path) -> list[str]:
    name = path.name.lower()
    tags: list[str] = []
    mapping = [
        (("指导", "guide", "说明书"), "lab_guide"),
        (("数据", "data", "分析"), "lab_data"),
        (("安全", "safety"), "safety"),
        (("仪器", "软件", "仿真", "tool", "matlab", "python"), "tool"),
        (("达成", "评价", "assessment"), "assessment"),
        (("目标", "goal", "大纲", "syllabus"), "course_goal"),
        (("报告", "report", "作业", "assignment"), "assignment"),
        (("实验室", "设备", "实训"), "lab_facility"),
    ]
    for keys, tag in mapping:
        if any(k in name for k in keys):
            tags.append(tag)
    stem = path.stem.lower()
    for keys, tag in mapping:
        if any(k in stem for k in keys) and tag not in tags:
            tags.append(tag)
    return tags
