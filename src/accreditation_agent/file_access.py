# -*- coding: utf-8 -*-
"""统一解析佐证/材料路径，并提供下载与课程包 ZIP。"""
from __future__ import annotations

import io
import mimetypes
import zipfile
from pathlib import Path
from typing import Any

from .content_audit import extract_text, resolve_artifact_path
from .db import ROOT
from .zip_import import PACKAGE_STORE


def guess_content_type(filename: str) -> str:
    ctype, _ = mimetypes.guess_type(filename or "")
    if ctype:
        return ctype
    suf = Path(filename or "").suffix.lower()
    return {
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".doc": "application/msword",
        ".pdf": "application/pdf",
        ".txt": "text/plain; charset=utf-8",
        ".md": "text/markdown; charset=utf-8",
        ".zip": "application/zip",
    }.get(suf, "application/octet-stream")


def resolve_storage_path(storage_path: str, course_source_dir: str | None = None) -> Path | None:
    """兼容 course_packages 相对路径、ROOT 相对路径、绝对路径。"""
    if not storage_path:
        return None
    raw = str(storage_path).replace("\\", "/").lstrip("/")
    candidates: list[Path] = []
    p = Path(storage_path)
    if p.is_absolute():
        candidates.append(p)
    candidates.append(PACKAGE_STORE / raw)
    candidates.append(ROOT / raw)
    if raw.startswith("storage/"):
        candidates.append(ROOT / raw)
    else:
        candidates.append(ROOT / "storage" / raw)
    hit = resolve_artifact_path(storage_path, course_source_dir)
    if hit:
        candidates.insert(0, hit)
    if course_source_dir:
        base = Path(course_source_dir)
        candidates.append(base / Path(raw).name)
        candidates.append(base / raw)
        if base.name.startswith("CRS-"):
            candidates.append(base.parent / raw)
    seen: set[str] = set()
    for cand in candidates:
        key = str(cand)
        if key in seen:
            continue
        seen.add(key)
        try:
            if cand.is_file():
                return cand
        except OSError:
            continue
    return None


def get_artifact_file(
    conn, artifact_id: str, *, course_id: str | None = None
) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM artifact WHERE artifact_id=?", (artifact_id,)
    ).fetchone()
    if not row:
        # 兼容用 storage_path / file_name 当 id
        row = conn.execute(
            "SELECT * FROM artifact WHERE storage_path=? OR file_name=? LIMIT 1",
            (artifact_id, artifact_id),
        ).fetchone()
    if not row:
        return {"ok": False, "error": "佐证不存在"}

    # 可选：校验是否属于某课
    if course_id:
        linked = conn.execute(
            """SELECT 1 FROM artifact_link al
               WHERE al.artifact_id=?
                 AND (
                   (al.entity_type='course' AND al.entity_id=?)
                   OR (al.entity_type='experiment' AND al.entity_id IN
                       (SELECT experiment_id FROM experiment WHERE course_id=?))
                   OR (al.entity_type='student_work' AND al.entity_id IN
                       (SELECT work_id FROM student_work WHERE course_id=?))
                 ) LIMIT 1""",
            (row["artifact_id"], course_id, course_id, course_id),
        ).fetchone()
        if not linked:
            return {"ok": False, "error": "该文件不属于本课"}

    course_src = None
    link = conn.execute(
        """SELECT entity_id FROM artifact_link
           WHERE artifact_id=? AND entity_type='course' LIMIT 1""",
        (row["artifact_id"],),
    ).fetchone()
    if link:
        c = conn.execute(
            "SELECT source_dir FROM course WHERE course_id=?", (link["entity_id"],)
        ).fetchone()
        if c:
            course_src = c["source_dir"]
    if not course_src and course_id:
        c = conn.execute(
            "SELECT source_dir FROM course WHERE course_id=?", (course_id,)
        ).fetchone()
        if c:
            course_src = c["source_dir"]

    path = resolve_storage_path(row["storage_path"], course_src)
    if not path:
        return {"ok": False, "error": "文件缺失或无法定位"}
    return {
        "ok": True,
        "path": path,
        "file_name": row["file_name"] or path.name,
        "content_type": guess_content_type(row["file_name"] or path.name),
        "artifact_id": row["artifact_id"],
    }


def build_course_package_zip(conn, course_id: str) -> dict[str, Any]:
    """把已入库的 course_packages/<course_id>/ 打成 ZIP；若无目录则按 artifact 收集。"""
    course = conn.execute("SELECT * FROM course WHERE course_id=?", (course_id,)).fetchone()
    if not course:
        return {"ok": False, "error": "课程不存在"}
    name = course["name"] or course_id
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name)[:40] or course_id

    pkg_dir = PACKAGE_STORE / course_id
    buf = io.BytesIO()
    count = 0
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if pkg_dir.is_dir():
            for f in sorted(pkg_dir.rglob("*")):
                if f.is_file() and f.name != ".DS_Store":
                    arc = f"{safe}/{f.relative_to(pkg_dir).as_posix()}"
                    zf.write(f, arcname=arc)
                    count += 1
        else:
            # fallback: 逐个 artifact
            rows = conn.execute(
                """SELECT DISTINCT a.artifact_id, a.file_name, a.storage_path, c.source_dir
                   FROM artifact a
                   JOIN artifact_link al ON al.artifact_id=a.artifact_id
                   LEFT JOIN course c ON c.course_id=?
                   WHERE (al.entity_type='course' AND al.entity_id=?)
                      OR (al.entity_type='experiment' AND al.entity_id IN
                          (SELECT experiment_id FROM experiment WHERE course_id=?))
                   ORDER BY a.file_name""",
                (course_id, course_id, course_id),
            ).fetchall()
            used: set[str] = set()
            for r in rows:
                path = resolve_storage_path(r["storage_path"], r["source_dir"])
                if not path or not path.is_file():
                    continue
                base = r["file_name"] or path.name
                arc_name = base
                i = 1
                while arc_name in used:
                    stem = Path(base).stem
                    suf = Path(base).suffix
                    arc_name = f"{stem}_{i}{suf}"
                    i += 1
                used.add(arc_name)
                zf.write(path, arcname=f"{safe}/{arc_name}")
                count += 1

    if count == 0:
        return {"ok": False, "error": "本课尚无已入库文件可打包"}
    return {
        "ok": True,
        "bytes": buf.getvalue(),
        "filename": f"{safe}_课程资料包.zip",
        "file_count": count,
    }


def preview_local_file(path: Path, *, max_chars: int = 20000) -> dict[str, Any]:
    """文本/docx 预览，供教师查看学生作业。"""
    suf = path.suffix.lower()
    if suf in {".txt", ".md", ".csv", ".json", ".log"}:
        text = path.read_text(encoding="utf-8", errors="ignore")
        return {
            "ok": True,
            "kind": "text",
            "file_name": path.name,
            "text": text[:max_chars],
            "truncated": len(text) > max_chars,
        }
    if suf == ".docx":
        try:
            from docx import Document

            doc = Document(str(path))
            parts = [p.text for p in doc.paragraphs if p.text and p.text.strip()]
            text = "\n".join(parts)
            return {
                "ok": True,
                "kind": "docx_text",
                "file_name": path.name,
                "text": text[:max_chars] or "（未能抽取到正文，请下载用 Word 打开）",
                "truncated": len(text) > max_chars,
            }
        except Exception as e:
            return {"ok": False, "error": f"Word 预览失败：{e}"}
    # 其它：尝试通用抽取
    extracted = extract_text(path, max_chars=max_chars)
    if extracted.get("text"):
        return {
            "ok": True,
            "kind": extracted.get("method") or "text",
            "file_name": path.name,
            "text": extracted["text"],
            "truncated": bool(extracted.get("truncated")),
        }
    return {
        "ok": False,
        "error": "该格式暂不支持在线预览，请下载后查看",
        "file_name": path.name,
    }
