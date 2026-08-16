"""课程 ZIP 包结构常量与模板生成（全量二级条款目录）。

注意：ZIP 内路径一律 ASCII，避免 Windows 资源管理器解压中文路径报错。
中文说明写在 README.txt / meta.json 文件内容里。
"""

from __future__ import annotations

import json
from pathlib import Path

from .db import STANDARDS_DIR

# 能力图谱主链（项目架构 4.1）— ZIP 包必选存在（可空）
CHAIN_DIRS = [
    "01_outcomes",
    "02_skills",
    "03_course",
    "04_experiments",
    "05_knowledge",
    "06_resources",
    "07_assignments",
]

CHAIN_MEANING = {
    "01_outcomes": "毕业要求能力材料（4.3）",
    "02_skills": "技能点说明",
    "03_course": "课程大纲/目标/评价（4.4 / 4.7.1）",
    "04_experiments": "实验项目（4.4.4 / 4.3.4）",
    "05_knowledge": "知识点（4.3.1）",
    "06_resources": "实验室与工具资源（4.6.1 / 4.3.5）",
    "07_assignments": "学生作业与过程证据（4.1.3 / 4.7.1）",
}


def load_level2_clauses() -> list[dict]:
    raw = json.loads((STANDARDS_DIR / "clauses.json").read_text(encoding="utf-8"))
    items = raw.get("clauses") if isinstance(raw, dict) else raw
    return [c for c in items if c.get("level") == 2]


def clause_folder_name(clause_id: str, title: str = "") -> str:
    """模板与推荐命名：仅条款号（ASCII）。旧包 4.1.1_中文 仍可被导入识别。"""
    return clause_id


def all_standard_folder_names() -> list[str]:
    return [clause_folder_name(c["clause_id"], c.get("title", "")) for c in load_level2_clauses()]


def build_empty_template_tree(dest: Path, course_name: str = "示例实验课程") -> Path:
    """生成带全标准空目录的课程包（用于打 ZIP 模板）。路径全部 ASCII。"""
    dest.mkdir(parents=True, exist_ok=True)
    meta = {
        "course_id": "CRS-template-new",
        "name": course_name,
        "course_code": "",
        "course_type": "lab",
        "year_term": "2024-2025-1",
        "credits": None,
        "program_id": "PROG-DEMO-EE",
        "outcomes": [],
        "skills": [],
        "_comment_year_term": "学年学期，如 2024-2025-1 或 2024-2025-秋（页面也可填写）",
    }
    (dest / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (dest / "links.json").write_text(
        json.dumps({"links": []}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    for d in CHAIN_DIRS:
        p = dest / d
        p.mkdir(exist_ok=True)
        (p / ".gitkeep").write_text("", encoding="utf-8")
        (p / "README.txt").write_text(
            f"{CHAIN_MEANING.get(d, d)}\n可为空。放入相关材料即可。\n", encoding="utf-8"
        )

    exp = dest / "04_experiments" / "exp_01"
    exp.mkdir(parents=True, exist_ok=True)
    (exp / "README.txt").write_text(
        "本目录对应一个实验项目，可放指导书/数据分析说明（可空）。\n", encoding="utf-8"
    )

    std = dest / "standards"
    std.mkdir(exist_ok=True)
    index_lines = ["# 全部二级工程标准条款文件夹（可空）", ""]
    for c in load_level2_clauses():
        name = clause_folder_name(c["clause_id"], c["title"])
        folder = std / name
        folder.mkdir(exist_ok=True)
        (folder / ".gitkeep").write_text("", encoding="utf-8")
        (folder / "README.txt").write_text(
            f"条款 {c['clause_id']} {c['title']}\n{c.get('text', '')}\n\n"
            "本文件夹可为空；放入该条款佐证材料。\n",
            encoding="utf-8",
        )
        index_lines.append(f"- {c['clause_id']} {c['title']}")
    (std / "INDEX.txt").write_text("\n".join(index_lines) + "\n", encoding="utf-8")

    y = dest / "years" / "2024-2025-1"
    y.mkdir(parents=True, exist_ok=True)
    (y / "README.txt").write_text(
        "可选：按学年学期分册。可将该学期增量材料放于此；也会打上 year_term。\n",
        encoding="utf-8",
    )
    (dest / "README.txt").write_text(
        "课程 ZIP 入库说明\n"
        "1. 在网页「课程入库」填写课程名称（新建）或选择已有课程（补充/重导）。\n"
        "2. 也可改 meta.json 的 name / course_id / year_term。\n"
        "3. standards/ 下每个 4.x.x 文件夹对应一条二级标准，可空。\n"
        "4. 空目录与不规范内容允许导入；系统会提醒但不强制拦截。\n"
        "5. 详见 docs/COURSE_ZIP_SPEC.md\n",
        encoding="utf-8",
    )
    return dest
