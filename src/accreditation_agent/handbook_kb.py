"""使用手册知识库：供手册页展示 + 认证助手检索。按端（role）只展示本端说明。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .db import ROOT

HANDBOOK_DIR = ROOT / "docs" / "handbook"
HANDBOOK_MAIN = HANDBOOK_DIR / "使用手册.md"
MEDIA_DIR = HANDBOOK_DIR / "media"

VALID_ROLES = ("accred", "teacher", "student")

ROLE_TITLES = {
    "accred": "认证端 · 使用说明",
    "teacher": "教师端 · 使用说明",
    "student": "学生端 · 使用说明",
}

ROLE_NOTES = {
    "accred": "仅认证支撑工作台操作说明。左侧目录可跳转；支持引用/框选后问助手。",
    "teacher": "仅教师端操作说明。左侧目录可跳转；支持引用/框选后问教学助手。",
    "student": "仅学生端操作说明。左侧目录可跳转；支持引用/框选后问学习助手。",
}

# 各端保留的二级标题前缀（匹配 ## 标题开头）
ROLE_H2_KEEP: dict[str, tuple[str, ...]] = {
    "accred": (
        "0.",
        "1.",
        "2.",
        "3.",
        "4.",
        "5.",
        "6.",
        "7.",
        "8.",
        "11.",
        "12.",
    ),
    "teacher": ("0.", "9.", "11.", "12."),
    "student": ("0.", "10.", "11.", "12."),
}

ROLE_PREAMBLES: dict[str, str] = {
    "accred": """# 认证端 · 使用说明

> 本页只讲你在**网页上**怎么点：入库、图谱、达成分析、课程安排。  
> 不需要看任何程序代码。教师布置/学生交作业请到对应端查看。

---
""",
    "teacher": """# 教师端 · 使用说明

> 本页只讲教师在**网页上**怎么整理材料、布置批改、传送认证端。  
> 演示账号：`teacher`～`teacher5` / `demo123`。

---
""",
    "student": """# 学生端 · 使用说明

> 本页只讲学生在**网页上**怎么交作业。  
> 演示账号：`student`～`student5` / `demo123`。

---
""",
}

ROLE_SECTION0: dict[str, str] = {
    "accred": """## 0. 怎么用本说明

1. 点顶部 **「使用说明」**，用左侧目录跳转。  
2. 可问右下角助手：「下一步点哪里」。  
3. 重点菜单：**课程入库**、**课程安排**、**达成分析**。
""",
    "teacher": """## 0. 怎么用本说明

1. 点顶部 **「使用说明」**，按目录阅读。  
2. 可问助手操作问题。  
3. 重点：**材料与打包**、**作业与提交**、**传送给认证端**。
""",
    "student": """## 0. 怎么用本说明

1. 点顶部 **「使用说明」**，按目录阅读。  
2. 可问助手命名与提交问题。  
3. 重点：文件命名、确认提交、退回后重交。
""",
}


def handbook_path() -> Path:
    return HANDBOOK_MAIN


def normalize_role(role: str | None) -> str:
    r = (role or "accred").strip().lower()
    if r in ("workbench", "accreditation", "认证", "认证端"):
        return "accred"
    if r in ("tea", "教师", "教师端"):
        return "teacher"
    if r in ("stu", "学生", "学生端"):
        return "student"
    return r if r in VALID_ROLES else "accred"


def load_handbook_markdown() -> str:
    if not HANDBOOK_MAIN.is_file():
        return "# 使用手册\n\n（手册文件尚未创建）\n"
    return HANDBOOK_MAIN.read_text(encoding="utf-8")


def _split_h2_sections(md: str) -> tuple[str, list[tuple[str, str]]]:
    """拆成前言 + [(标题, 含标题的整段正文), ...]。"""
    text = md.replace("\r\n", "\n")
    parts = re.split(r"\n(?=##\s+)", text)
    preamble = ""
    sections: list[tuple[str, str]] = []
    for i, part in enumerate(parts):
        part = part.strip("\n")
        if not part.strip():
            continue
        if i == 0 and not part.lstrip().startswith("## "):
            preamble = part.strip()
            continue
        lines = part.splitlines()
        title = lines[0].lstrip("# ").strip() if lines else ""
        sections.append((title, part.strip()))
    return preamble, sections


def _keep_h2(title: str, role: str) -> bool:
    prefixes = ROLE_H2_KEEP.get(role) or ROLE_H2_KEEP["accred"]
    for p in prefixes:
        if title.startswith(p):
            # 认证端明确丢掉教师/学生专章（即使误配前缀）
            if role == "accred" and (
                title.startswith("9.") or title.startswith("10.") or "教师端操作" in title or "学生端操作" in title
            ):
                return False
            return True
    # 标题含端名时的兜底
    if role == "teacher" and "教师端" in title:
        return True
    if role == "student" and "学生端" in title:
        return True
    return False


def _filter_media_section(body: str, role: str) -> str:
    """媒体索引表只保留本端相关行。"""
    if role == "teacher":
        keep = ("teacher/", "教师", "M09")
    elif role == "student":
        keep = ("student/", "学生", "M10")
    else:
        drop = ("teacher/", "student/", "教师端", "学生端", "M09", "M10")
        lines = []
        for line in body.splitlines():
            if line.startswith("|") and any(d in line for d in drop):
                continue
            lines.append(line)
        return "\n".join(lines)

    lines = []
    for line in body.splitlines():
        if line.startswith("|") and "---" not in line and "编号" not in line:
            if not any(k in line for k in keep):
                continue
        lines.append(line)
    return "\n".join(lines)


def load_handbook_for_role(role: str | None = None) -> str:
    """按端裁剪手册 Markdown。"""
    role = normalize_role(role)
    raw = load_handbook_markdown()
    _, sections = _split_h2_sections(raw)

    kept: list[str] = [ROLE_PREAMBLES[role].rstrip()]
    for title, body in sections:
        if title.startswith("0."):
            kept.append(ROLE_SECTION0[role].rstrip())
            continue
        if not _keep_h2(title, role):
            continue
        if title.startswith("11."):
            kept.append(body)
            continue
        if title.startswith("12."):
            kept.append(
                "## 12. 修订记录\n\n"
                "| 版本 | 日期 | 说明 |\n"
                "|------|------|------|\n"
                "| 0.4 | 2026-08-05 | 改为纯前端操作说明，去掉源码与服务器路径 |\n"
            )
            continue
        kept.append(body)

    return "\n\n---\n\n".join(kept).strip() + "\n"


def chunk_handbook(md: str | None = None) -> list[dict[str, Any]]:
    """按二级标题切块，供助手检索。"""
    text = md if md is not None else load_handbook_markdown()
    chunks: list[dict[str, Any]] = []
    parts = re.split(r"\n(?=##\s+)", text)
    for i, part in enumerate(parts):
        part = part.strip()
        if not part:
            continue
        lines = part.splitlines()
        title = lines[0].lstrip("# ").strip() if lines else f"手册片段{i}"
        body = "\n".join(lines[1:]).strip() if len(lines) > 1 else part
        preview = body[:1800]
        chunks.append(
            {
                "id": f"hb-{i}",
                "title": title,
                "text": preview,
                "audience": _guess_audience(title, body),
                "keywords": _keywords(title, body),
            }
        )
    return chunks


def _guess_audience(title: str, body: str) -> str:
    t = title + body[:200]
    if "教师端" in t or title.startswith("9."):
        return "teacher"
    if "学生端" in t or title.startswith("10."):
        return "student"
    if "三端" in t or "公用" in t:
        return "shared"
    return "workbench"


def _keywords(title: str, body: str) -> list[str]:
    blob = f"{title}\n{body}".lower()
    keys = []
    mapping = [
        ("入库", ["入库", "zip", "终审", "上传", "补充", "新建", "拒绝", "采纳入库", "传送"]),
        ("图谱", ["能力图谱", "教学端", "认证端", "支撑矩阵"]),
        ("分析", ["达成分析", "抬分", "拉分", "优化", "证据"]),
        ("助手", ["助手", "问答", "引用", "框选"]),
        ("原则", ["充数", "闸门", "课名", "宁可"]),
        ("教师", ["教师端", "批改", "采信", "打包"]),
        ("学生", ["学生端", "实验报告", "提交", "命名"]),
    ]
    for label, words in mapping:
        if any(w.lower() in blob for w in words):
            keys.append(label)
    return keys or ["手册"]


def retrieve_handbook_chunks(
    message: str,
    *,
    page: str | None = None,
    role: str | None = None,
    limit: int = 4,
) -> list[dict[str, Any]]:
    """按问题关键词检索手册块；按端过滤受众。"""
    role = normalize_role(role) if role else None
    page = page or ""
    if not role:
        if page in {"student"} or page.startswith("student"):
            role = "student"
        elif page in {"teacher"} or page.startswith("teacher"):
            role = "teacher"
        elif page == "handbook":
            role = "accred"
        else:
            role = "accred"

    md = load_handbook_for_role(role)
    chunks = chunk_handbook(md)
    msg = (message or "").strip()

    howto = any(
        k in msg
        for k in (
            "怎么",
            "如何",
            "哪里",
            "步骤",
            "手册",
            "说明",
            "操作",
            "入库",
            "终审",
            "补充",
            "新建",
            "拒绝",
            "下载",
            "图谱",
            "分析",
            "助手",
            "闸门",
            "课名",
            "混杂",
            "提交",
            "实验报告",
            "命名",
            "模板",
            "学生",
            "预习",
            "ZIP",
            "zip",
            "传送",
            "批改",
            "采信",
            "迟交",
        )
    )
    force = page == "handbook" or howto or not msg

    scored: list[tuple[float, dict[str, Any]]] = []
    for ch in chunks:
        score = 0.0
        title = ch["title"]
        text = ch["text"]
        blob = (title + "\n" + text).lower()
        if force:
            score += 0.5
        for kw in ch.get("keywords") or []:
            if kw in msg:
                score += 2.0
        for token in re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9.]{2,}", msg):
            if token.lower() in blob:
                score += 1.0
        if page == "import" and ("入库" in title or "ZIP" in title or "终审" in text):
            score += 1.5
        if page == "kg" and "图谱" in title:
            score += 1.5
        if page == "analyze" and "达成" in title:
            score += 1.5
        if page == "handbook":
            score += 1.0
        if score > 0:
            scored.append((score, ch))

    scored.sort(key=lambda x: -x[0])
    if not scored and force:
        scored = [(1.0, c) for c in chunks[:3]]

    out = []
    for score, ch in scored[:limit]:
        out.append(
            {
                "type": "handbook",
                "title": f"使用说明 · {ch['title']}",
                "text": ch["text"][:1600],
                "meta": {
                    "handbook_id": ch["id"],
                    "audience": ch.get("audience"),
                    "role": role,
                    "score": score,
                    "source": "docs/handbook/使用手册.md",
                },
            }
        )
    return out


def handbook_anchor(title: str) -> str:
    """与前端 AAHandbook.anchorFromTitle 保持一致。"""
    t = re.sub(r"\s+", "-", (title or "").strip())
    return (t[:120] if t else "sec")


def handbook_toc(md: str | None = None) -> list[dict[str, str]]:
    text = md if md is not None else load_handbook_markdown()
    toc = []
    for line in text.splitlines():
        if line.startswith("## "):
            title = line[3:].strip()
            toc.append({"level": 2, "title": title, "anchor": handbook_anchor(title)})
        elif line.startswith("### "):
            title = line[4:].strip()
            toc.append({"level": 3, "title": title, "anchor": handbook_anchor(title)})
    return toc


def build_handbook_payload(role: str | None = None) -> dict[str, Any]:
    role = normalize_role(role)
    md = load_handbook_for_role(role)
    return {
        "ok": True,
        "role": role,
        "title": ROLE_TITLES[role],
        "path": str(HANDBOOK_MAIN.relative_to(ROOT)).replace("\\", "/"),
        "markdown": md,
        "toc": handbook_toc(md),
        "chunks": len(chunk_handbook(md)),
        "media_dir": str(MEDIA_DIR.relative_to(ROOT)).replace("\\", "/")
        if MEDIA_DIR.exists()
        else "docs/handbook/media",
        "note": ROLE_NOTES[role],
    }
