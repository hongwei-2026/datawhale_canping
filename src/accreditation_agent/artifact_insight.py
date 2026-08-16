"""artifact_insight：文件正文/多模态摘要落库，供规则只读增强。"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .content_audit import extract_text, resolve_artifact_path
from .db import connect
from .lab_import import DEFAULT_DB

INSIGHT_DDL = """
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
"""


def ensure_insight_table(conn: sqlite3.Connection) -> None:
    conn.executescript(INSIGHT_DDL)
    conn.commit()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _heuristic_extract(text: str, file_name: str) -> dict[str, Any]:
    t = (text or "") + " " + (file_name or "")
    lower = t.lower()
    tools = []
    for kw in ("示波器", "Multisim", "Keil", "STM32", "FPGA", "Python", "MATLAB", "仿真"):
        if kw.lower() in lower or kw in t:
            tools.append(kw)
    return {
        "has_experiment_design": any(k in t for k in ("实验目的", "实验步骤", "指导书", "原理")),
        "has_data_analysis": any(k in t for k in ("数据分析", "结果分析", "测量", "采样", "波形")),
        "has_safety": any(k in t for k in ("安全", "防护", "注意事项")),
        "tools": tools[:8],
        "possible_clauses": [],
        "char_count": len(text or ""),
        "source": "heuristic",
    }


def build_insight_for_artifact(
    conn: sqlite3.Connection,
    artifact_id: str,
    *,
    course_source_dir: str | None = None,
    use_ai: bool = False,
) -> dict[str, Any] | None:
    """对单个 artifact 生成并写入 insight；图片无 OCR 时记 multimodal stub。"""
    ensure_insight_table(conn)
    row = conn.execute(
        "SELECT * FROM artifact WHERE artifact_id=?", (artifact_id,)
    ).fetchone()
    if not row:
        return None

    path = resolve_artifact_path(row["storage_path"], course_source_dir)
    mime = (row["mime"] or "").lower()
    name = row["file_name"] or ""
    suffix = Path(name).suffix.lower()

    modality = "text"
    provider = "heuristic"
    summary = ""
    extracted: dict[str, Any] = {}
    confidence = 0.55

    image_exts = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
    if suffix in image_exts or mime.startswith("image/"):
        modality = "image"
        if path and path.is_file():
            try:
                from .vision_caption import caption_image

                cap = caption_image(path, max_chars=1200)
                summary = (cap.get("text") or "")[:500]
                provider = str(cap.get("provider") or "vision")
                extracted = {
                    "needs_vision": provider in {"filename", "size_skip", "minimax_error", "missing"},
                    "file_name": name,
                    "vision_provider": provider,
                    "caption": summary,
                    "source": "vision_caption",
                    "possible_clauses": [],
                }
                confidence = 0.7 if provider == "minimax" else 0.35
            except Exception as e:
                provider = "stub"
                summary = f"图像佐证「{name}」：识图失败（{e}），已登记待人工查看。"
                extracted = {"needs_vision": True, "file_name": name, "source": "multimodal_stub", "error": str(e)}
                confidence = 0.2
        else:
            provider = "stub"
            summary = f"图像佐证「{name}」：本地文件缺失，已登记。"
            extracted = {"needs_vision": True, "file_name": name, "source": "multimodal_stub", "missing_file": True}
            confidence = 0.1
    else:
        if path and path.is_file():
            ex = extract_text(path, max_chars=8000)
            text = ex.get("text") or ""
            extracted = _heuristic_extract(text, name)
            extracted["extract_method"] = ex.get("method")
            extracted["extract_error"] = ex.get("error")
            summary = (
                f"正文抽取 {extracted['char_count']} 字；"
                f"实验设计={'是' if extracted['has_experiment_design'] else '否'}；"
                f"数据分析={'是' if extracted['has_data_analysis'] else '否'}；"
                f"工具信号={','.join(extracted['tools']) or '无'}。"
            )
            if use_ai and text.strip() and path and path.is_file():
                try:
                    from .content_audit import audit_file

                    ai = audit_file(
                        path,
                        clause_ids=["4.3.4", "4.3.5", "4.4.4"],
                        use_ai=True,
                    )
                    if isinstance(ai, dict) and ai.get("ai"):
                        provider = "deepseek+heuristic"
                        extracted["ai"] = ai.get("ai")
                        confidence = 0.75
                        summary += " 已附语义抽检。"
                except Exception as e:
                    extracted["ai_error"] = str(e)
        else:
            summary = f"未找到本地文件：{row['storage_path']}"
            extracted = {"missing_file": True, "source": "heuristic"}
            confidence = 0.1

    insight_id = f"INS-{uuid.uuid4().hex[:12]}"
    conn.execute(
        """INSERT INTO artifact_insight
           (insight_id, artifact_id, provider, modality, summary, extracted_json, confidence, created_at)
           VALUES (?,?,?,?,?,?,?,?)
           ON CONFLICT(artifact_id, provider, modality) DO UPDATE SET
             summary=excluded.summary,
             extracted_json=excluded.extracted_json,
             confidence=excluded.confidence,
             created_at=excluded.created_at,
             insight_id=excluded.insight_id
        """,
        (
            insight_id,
            artifact_id,
            provider,
            modality,
            summary,
            json.dumps(extracted, ensure_ascii=False),
            confidence,
            _now(),
        ),
    )
    conn.commit()
    return {
        "insight_id": insight_id,
        "artifact_id": artifact_id,
        "provider": provider,
        "modality": modality,
        "summary": summary,
        "extracted": extracted,
        "confidence": confidence,
    }


def refresh_course_insights(
    course_id: str,
    db_path: Path | str | None = None,
    *,
    limit: int = 40,
    use_ai: bool = False,
) -> dict[str, Any]:
    db = Path(db_path) if db_path else DEFAULT_DB
    conn = connect(db)
    try:
        ensure_insight_table(conn)
        course = conn.execute(
            "SELECT source_dir FROM course WHERE course_id=?", (course_id,)
        ).fetchone()
        src = course["source_dir"] if course else None
        arts = conn.execute(
            """SELECT DISTINCT a.artifact_id FROM artifact a
               JOIN artifact_link al ON al.artifact_id=a.artifact_id
               WHERE (al.entity_type='course' AND al.entity_id=?)
                  OR (al.entity_type='experiment' AND al.entity_id IN
                      (SELECT experiment_id FROM experiment WHERE course_id=?))
                  OR (al.entity_type='student_work' AND al.entity_id IN
                      (SELECT work_id FROM student_work WHERE course_id=?))
               LIMIT ?""",
            (course_id, course_id, course_id, limit),
        ).fetchall()
        items = []
        for a in arts:
            ins = build_insight_for_artifact(
                conn, a["artifact_id"], course_source_dir=src, use_ai=use_ai
            )
            if ins:
                items.append(ins)
        return {"course_id": course_id, "count": len(items), "items": items}
    finally:
        conn.close()


def list_insights_for_course(course_id: str, db_path: Path | str | None = None) -> list[dict]:
    db = Path(db_path) if db_path else DEFAULT_DB
    conn = connect(db)
    try:
        ensure_insight_table(conn)
        rows = conn.execute(
            """SELECT i.*, a.file_name, a.storage_path FROM artifact_insight i
               JOIN artifact a ON a.artifact_id=i.artifact_id
               JOIN artifact_link al ON al.artifact_id=a.artifact_id
               WHERE (al.entity_type='course' AND al.entity_id=?)
                  OR (al.entity_type='experiment' AND al.entity_id IN
                      (SELECT experiment_id FROM experiment WHERE course_id=?))
               GROUP BY i.insight_id
               ORDER BY i.created_at DESC LIMIT 80""",
            (course_id, course_id),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["extracted"] = json.loads(d.pop("extracted_json") or "{}")
            except json.JSONDecodeError:
                d["extracted"] = {}
            out.append(d)
        return out
    finally:
        conn.close()
