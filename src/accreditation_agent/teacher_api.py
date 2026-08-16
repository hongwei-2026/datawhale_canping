# -*- coding: utf-8 -*-
"""教师端：本课材料、布置、批改采信、生成认证 ZIP、只读反馈。"""

from __future__ import annotations

import io
import json
import re
import sqlite3
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .auth_db import extract_token_from_handler, get_user_by_token
from .db import ROOT
from .lab_import import DEFAULT_DB
from .zip_package import CHAIN_DIRS, CHAIN_MEANING

DEFAULT_MAX_BYTES = 20 * 1024 * 1024

STATUS_LABEL = {
    "submitted": "已提交",
    "precheck_fail": "预检未过",
    "returned": "退回修改",
    "accepted": "已批改",
    "rejected": "未通过",
}

MATERIALS_DIR = ROOT / "storage" / "teacher_materials"
ZIPS_DIR = ROOT / "storage" / "teacher_zips"

DEMO_TEACHER_USERNAMES = (
    "teacher",
    "teacher2",
    "teacher3",
    "teacher4",
    "teacher5",
)

SLOT_CHOICES = list(CHAIN_DIRS)

STATUS_TEACHER = {
    **STATUS_LABEL,
    "accepted": "采信通过",
    "rejected": "不采信",
    "returned": "退回修改",
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ensure_assignment_columns(conn: sqlite3.Connection) -> None:
    from .student_api import _ensure_assignment_columns as _ens

    _ens(conn)


def require_teacher(handler, conn: sqlite3.Connection) -> dict[str, Any] | None:
    user = get_user_by_token(conn, extract_token_from_handler(handler))
    if not user or user.get("role") != "teacher":
        return None
    return user


def _teacher_owns_course(conn: sqlite3.Connection, teacher_id: str, course_id: str) -> bool:
    row = conn.execute(
        """SELECT 1 FROM course_member
           WHERE course_id=? AND user_id=? AND member_role='teacher'""",
        (course_id, teacher_id),
    ).fetchone()
    return bool(row)


def _course_offering_active(conn: sqlite3.Connection, course_id: str) -> bool:
    try:
        from .accred_course_admin import ensure_course_offering_col

        ensure_course_offering_col(conn)
    except Exception:
        pass
    row = conn.execute(
        "SELECT COALESCE(offering_status,'active') AS st FROM course WHERE course_id=?",
        (course_id,),
    ).fetchone()
    if not row:
        return False
    return (row["st"] or "active") == "active"


def _teacher_owns_assignment(
    conn: sqlite3.Connection, teacher_id: str, assignment_id: str
) -> sqlite3.Row | None:
    """仅布置创建者可管：同课其他教师看不到、不能批。"""
    row = conn.execute(
        "SELECT * FROM assignment WHERE assignment_id=?", (assignment_id,)
    ).fetchone()
    if not row:
        return None
    if not _teacher_owns_course(conn, teacher_id, row["course_id"]):
        return None
    owner = (row["teacher_id"] or "").strip()
    if owner != teacher_id:
        return None
    return row


def _assignment_deadline_meta(row: sqlite3.Row | dict) -> dict[str, Any]:
    """根据截止时间计算展示状态（不改库）。"""
    keys = row.keys() if hasattr(row, "keys") else row
    status = row["status"] if "status" in keys else "open"
    due = row["due_at"] if "due_at" in keys else None
    allow_late = int(row["allow_late"] if "allow_late" in keys else 0)
    due_dt = None
    if due:
        try:
            due_dt = datetime.strptime(str(due).strip()[:19], "%Y-%m-%dT%H:%M:%S").replace(
                tzinfo=timezone.utc
            )
        except Exception:
            due_dt = None
    now = datetime.now(timezone.utc)
    overdue = bool(due_dt and now > due_dt)
    if status == "draft":
        label = "草稿"
    elif status == "closed":
        label = "已关闭"
    elif overdue and allow_late:
        label = "开放·可迟交"
    elif overdue:
        label = "已截止"
    elif status == "open":
        label = "开放"
    else:
        label = status
    return {
        "overdue": overdue,
        "allow_late": bool(allow_late),
        "status_label": label,
        "accepts_submit": status == "open" and ((not overdue) or bool(allow_late)),
    }


def _safe_name(name: str) -> str:
    base = Path(str(name or "file.bin")).name
    base = re.sub(r"[^\w.\u4e00-\u9fff\-]+", "_", base).strip("._") or "file.bin"
    return base[:180]


def seed_teacher_demo(conn: sqlite3.Connection) -> None:
    """多教师账号 + 各管 1～若干课；缺布置则按任课教师补开放作业。"""
    from .auth_db import hash_password

    _ensure_assignment_columns(conn)
    now = _now()

    demos = [
        ("teacher", "演示教师1"),
        ("teacher2", "演示教师2"),
        ("teacher3", "演示教师3"),
        ("teacher4", "演示教师4"),
        ("teacher5", "演示教师5"),
    ]
    for username, display in demos:
        exists = conn.execute(
            "SELECT user_id FROM app_user WHERE username=?", (username,)
        ).fetchone()
        if exists:
            # 刷新显示名（teacher 旧名「演示教师」→「演示教师1」）
            conn.execute(
                "UPDATE app_user SET display_name=?, updated_at=? WHERE username=? AND role='teacher'",
                (display, now, username),
            )
            continue
        pw_hash, salt = hash_password("demo123")
        conn.execute(
            """INSERT INTO app_user
               (user_id, username, password_hash, salt, display_name, role, status, created_at, updated_at)
               VALUES (?,?,?,?,?,'teacher','active',?,?)""",
            (f"USR-{uuid.uuid4().hex[:12]}", username, pw_hash, salt, display, now, now),
        )

    teachers = conn.execute(
        f"""SELECT user_id, username FROM app_user
            WHERE role='teacher' AND username IN ({",".join("?" * len(DEMO_TEACHER_USERNAMES))})
            ORDER BY username""",
        DEMO_TEACHER_USERNAMES,
    ).fetchall()
    courses = conn.execute("SELECT course_id, name FROM course ORDER BY name").fetchall()
    if not teachers or not courses:
        conn.commit()
        return

    # 若除 teacher 外尚无任一门课绑定，则重新均分（演示配置，非分配工作流）
    others = [t for t in teachers if t["username"] != "teacher"]
    need_split = False
    if others:
        has_other = conn.execute(
            f"""SELECT COUNT(*) c FROM course_member
                WHERE member_role='teacher'
                  AND user_id IN ({",".join("?" * len(others))})""",
            [t["user_id"] for t in others],
        ).fetchone()["c"]
        need_split = has_other == 0

    if need_split:
        demo_ids = [t["user_id"] for t in teachers]
        conn.execute(
            f"""DELETE FROM course_member
                WHERE member_role='teacher'
                  AND user_id IN ({",".join("?" * len(demo_ids))})""",
            demo_ids,
        )
        n_t = len(teachers)
        for i, course in enumerate(courses):
            t = teachers[i % n_t]
            conn.execute(
                """INSERT INTO course_member (member_id, course_id, user_id, member_role, created_at)
                   VALUES (?,?,?,'teacher',?)""",
                (f"MEM-{uuid.uuid4().hex[:12]}", course["course_id"], t["user_id"], now),
            )
    else:
        # 确保每门课至少有一名演示教师；空缺则轮询挂到教师列表
        for i, course in enumerate(courses):
            cid = course["course_id"]
            has = conn.execute(
                """SELECT 1 FROM course_member WHERE course_id=? AND member_role='teacher' LIMIT 1""",
                (cid,),
            ).fetchone()
            if has:
                continue
            t = teachers[i % len(teachers)]
            conn.execute(
                """INSERT INTO course_member (member_id, course_id, user_id, member_role, created_at)
                   VALUES (?,?,?,'teacher',?)""",
                (f"MEM-{uuid.uuid4().hex[:12]}", cid, t["user_id"], now),
            )

    # 每门课至少 1 条开放布置（归属任课教师）
    for course in courses:
        cid = course["course_id"]
        cname = course["name"] or cid
        owner = conn.execute(
            """SELECT user_id FROM course_member
               WHERE course_id=? AND member_role='teacher' ORDER BY created_at LIMIT 1""",
            (cid,),
        ).fetchone()
        if not owner:
            continue
        tid = owner["user_id"]
        n_open = conn.execute(
            """SELECT COUNT(*) c FROM assignment WHERE course_id=? AND status IN ('open','draft')""",
            (cid,),
        ).fetchone()["c"]
        if n_open == 0:
            exp = conn.execute(
                "SELECT experiment_id, name FROM experiment WHERE course_id=? ORDER BY seq LIMIT 1",
                (cid,),
            ).fetchone()
            exp_id = exp["experiment_id"] if exp else None
            exp_name = (exp["name"] if exp else "实验一") or "实验一"
            due = (datetime.now(timezone.utc) + timedelta(days=14)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            conn.execute(
                """INSERT INTO assignment
                   (assignment_id, course_id, experiment_id, teacher_id, title, description,
                    allow_ext, max_submissions, due_at, status, created_at, updated_at,
                    allow_late, max_file_bytes)
                   VALUES (?,?,?,?,?,?,?,?,?,'open',?,?,?,?)""",
                (
                    f"ASN-{uuid.uuid4().hex[:12]}",
                    cid,
                    exp_id,
                    tid,
                    f"{exp_name} · 实验报告",
                    (
                        f"课程：{cname}\n"
                        "须按《通用实验报告模板》撰写并提交 Word（.docx）或 PDF。\n"
                        "请先下载 Word 模板按章节填写；系统预检仅建议，最终由教师批改与采信。\n"
                        "提交次数不限（默认）。"
                    ),
                    ".pdf,.docx",
                    0,
                    due,
                    now,
                    now,
                    0,
                    DEFAULT_MAX_BYTES,
                ),
            )
        else:
            # 不再把本课全部布置的 teacher_id 强行改成当前任课教师（多教师同课需隔离）
            pass

        if "电子电路2" in cname or cid == "CRS-1eaf82f19a":
            has_prep = conn.execute(
                """SELECT 1 FROM assignment WHERE course_id=? AND title LIKE '%预习%' LIMIT 1""",
                (cid,),
            ).fetchone()
            if not has_prep:
                due = (datetime.now(timezone.utc) + timedelta(days=7)).strftime(
                    "%Y-%m-%dT%H:%M:%SZ"
                )
                conn.execute(
                    """INSERT INTO assignment
                       (assignment_id, course_id, experiment_id, teacher_id, title, description,
                        allow_ext, max_submissions, due_at, status, created_at, updated_at,
                        allow_late, max_file_bytes)
                       VALUES (?,?,NULL,?,?,?,?,?,?,'open',?,?,?,?)""",
                    (
                        f"ASN-{uuid.uuid4().hex[:12]}",
                        cid,
                        tid,
                        "预习测验 · 课前准备",
                        (
                            f"课程：{cname}\n"
                            "课前预习材料或简要问答；允许迟交。\n"
                            "命名规范与实验报告一致（预习类可含「预习」字样）。"
                        ),
                        ".pdf,.docx,.txt",
                        0,
                        due,
                        now,
                        now,
                        1,
                        DEFAULT_MAX_BYTES,
                    ),
                )

    conn.commit()
    try:
        seed_demo_submissions(conn)
    except Exception:
        pass


def list_courses_for_teacher(conn: sqlite3.Connection, teacher_id: str) -> list[dict[str, Any]]:
    try:
        from .accred_course_admin import ensure_course_offering_col

        ensure_course_offering_col(conn)
    except Exception:
        pass
    rows = conn.execute(
        """SELECT c.course_id, c.name, c.course_code, c.semester, c.credits,
                  COALESCE(c.offering_status,'active') AS offering_status,
                  (SELECT COUNT(*) FROM experiment e WHERE e.course_id=c.course_id) AS experiment_count,
                  (SELECT COUNT(*) FROM assignment a
                    WHERE a.course_id=c.course_id AND a.teacher_id=?) AS assignment_count,
                  (SELECT COUNT(*) FROM teacher_material tm
                    WHERE tm.course_id=c.course_id AND tm.teacher_id=?) AS material_count,
                  (SELECT COUNT(*) FROM submission s
                     JOIN assignment a2 ON a2.assignment_id=s.assignment_id
                    WHERE a2.course_id=c.course_id AND a2.teacher_id=?
                      AND s.status='submitted') AS pending_count,
                  (SELECT COUNT(*) FROM submission s
                     JOIN assignment a2 ON a2.assignment_id=s.assignment_id
                    WHERE a2.course_id=c.course_id AND a2.teacher_id=?
                      AND s.status='accepted') AS accepted_count
           FROM course c
           JOIN course_member m ON m.course_id=c.course_id
            AND m.user_id=? AND m.member_role='teacher'
           WHERE COALESCE(c.offering_status,'active')='active'
           ORDER BY c.name""",
        (teacher_id, teacher_id, teacher_id, teacher_id, teacher_id),
    ).fetchall()
    return [dict(r) for r in rows]


def get_course_overview(
    conn: sqlite3.Connection, teacher_id: str, course_id: str
) -> dict[str, Any]:
    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权查看该课程"}
    course = conn.execute("SELECT * FROM course WHERE course_id=?", (course_id,)).fetchone()
    if not course:
        return {"ok": False, "error": "课程不存在"}
    experiments = [
        dict(r)
        for r in conn.execute(
            "SELECT experiment_id, name, seq FROM experiment WHERE course_id=? ORDER BY seq",
            (course_id,),
        )
    ]
    return {
        "ok": True,
        "course": dict(course),
        "experiments": experiments,
        "slots": [{"id": s, "label": CHAIN_MEANING.get(s, s)} for s in SLOT_CHOICES],
    }


def list_materials(
    conn: sqlite3.Connection, teacher_id: str, course_id: str
) -> dict[str, Any]:
    _ensure_material_size_col(conn)
    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权查看该课程"}
    items = [
        dict(r)
        for r in conn.execute(
            """SELECT material_id, course_id, teacher_id, slot, file_name, file_size,
                      note, created_at, storage_path
               FROM teacher_material
               WHERE course_id=? AND teacher_id=?
               ORDER BY slot, created_at DESC""",
            (course_id, teacher_id),
        )
    ]
    for it in items:
        it.pop("storage_path", None)
    return {"ok": True, "items": items}


def _ensure_material_size_col(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(teacher_material)").fetchall()}
    if "file_size" not in cols:
        conn.execute("ALTER TABLE teacher_material ADD COLUMN file_size INTEGER NOT NULL DEFAULT 0")
        conn.commit()


def upload_material(
    conn: sqlite3.Connection,
    teacher_id: str,
    course_id: str,
    *,
    filename: str,
    data: bytes,
    slot: str = "03_course",
    note: str = "",
) -> dict[str, Any]:
    _ensure_material_size_col(conn)
    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权操作该课程"}
    slot = (slot or "03_course").strip()
    if slot not in SLOT_CHOICES:
        return {"ok": False, "error": f"slot 须为：{', '.join(SLOT_CHOICES)}"}
    if not data:
        return {"ok": False, "error": "文件为空"}
    if len(data) > 40 * 1024 * 1024:
        return {"ok": False, "error": "单文件不超过 40MB"}
    safe = _safe_name(filename)
    mid = f"MAT-{uuid.uuid4().hex[:12]}"
    dest_dir = MATERIALS_DIR / course_id / slot
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{mid}_{safe}"
    dest.write_bytes(data)
    rel = str(dest.relative_to(ROOT)).replace("\\", "/")
    now = _now()
    conn.execute(
        """INSERT INTO teacher_material
           (material_id, course_id, teacher_id, slot, file_name, storage_path, note, created_at, file_size)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (mid, course_id, teacher_id, slot, safe, rel, (note or "")[:500], now, len(data)),
    )
    conn.commit()
    return {
        "ok": True,
        "material": {
            "material_id": mid,
            "course_id": course_id,
            "slot": slot,
            "file_name": safe,
            "file_size": len(data),
            "note": note,
            "created_at": now,
        },
    }


def _classify_file_to_slot(
    filename: str, data: bytes, *, use_ai: bool, fallback_slot: str = "03_course"
) -> dict[str, Any]:
    """对单个文件做路径 + 正文（及可选 AI）归类，映射到能力链 slot。"""
    import tempfile

    from .zip_classify_agent import SLOT_CHAIN, ai_classify_batch, heuristic_classify

    with tempfile.TemporaryDirectory(prefix="tea_mat_") as td:
        root = Path(td)
        target = root / _safe_name(filename)
        target.write_bytes(data)
        it = heuristic_classify(root, target)
        if use_ai and not it.get("is_meta_content"):
            try:
                refined = ai_classify_batch([it], force_content_review=True)
                if refined:
                    it = refined[0]
            except Exception as e:
                it["ai_error"] = str(e)
                it["ai_note"] = f"大模型调用失败：{e}"
        slot = it.get("slot") or "uncategorized"
        if slot not in SLOT_CHAIN:
            slot = fallback_slot if fallback_slot in SLOT_CHOICES else "03_course"
            if it.get("is_meta_content") or it.get("quality_hint") == "irrelevant":
                # 元数据/无关：不要硬塞进能力链
                slot = "uncategorized"
                method = "content"
                note = it.get("note") or "正文判定为非教学证据，建议排除。"
            else:
                method = f"{it.get('method') or 'fallback'}→fallback:{slot}"
                note = (it.get("note") or "") + f" 未分到标准目录，暂放入 {slot}。"
        else:
            method = it.get("method") or "heuristic"
            note = it.get("note") or ""
        out = {
            "slot": slot,
            "suggested_slot": slot,
            "method": method,
            "confidence": it.get("confidence"),
            "matched_by": it.get("matched_by") or "",
            "clause_id": it.get("clause_id"),
            "note": note[:400],
            "ai_note": (it.get("ai_note") or it.get("ai_reason") or "")[:400],
            "content_signals": it.get("content_signals") or [],
            "quality_hint": it.get("quality_hint"),
            "is_meta_content": bool(it.get("is_meta_content")),
            "snippet": (it.get("snippet") or "")[:900],
            "snippet_len": len(it.get("snippet") or ""),
        }
        return out


DRAFTS_DIR = ROOT / "storage" / "teacher_material_drafts"

# 认证 ZIP / 交接包里的元数据：默认可核对但不建议写入材料库
_PACKAGE_META_NAMES = {
    "meta.json",
    "links.json",
    "pack_manifest.json",
    "pack_info.json",
    "accred_handoff.txt",
    "assignment_design.json",
    "experiments_index.json",
}


def _is_package_meta(filename: str, zip_path: str | None = None) -> bool:
    low = (filename or "").strip().lower()
    if low in _PACKAGE_META_NAMES:
        return True
    if low == "readme.txt" and zip_path and "/" not in zip_path.replace("\\", "/").rstrip("/"):
        return True  # 根目录 README
    rel = (zip_path or "").replace("\\", "/").lower()
    if rel in {"accred_handoff.txt", "readme.txt"}:
        return True
    return False


def _human_classify_why(
    *,
    method: str | None,
    matched_by: str | None,
    note: str | None,
    slot: str,
    zip_path: str | None,
    is_meta: bool,
    confidence: float | None,
) -> dict[str, str]:
    """给人看的归类说明（短标题 + 详情）。"""
    slot_label = CHAIN_MEANING.get(slot, slot)
    if is_meta:
        return {
            "how": "交接/元数据",
            "why": (
                "这是认证包里的交接说明或索引文件（如 pack_info、HANDOFF、links.json），"
                "系统已按文件名/正文判定：不是教学证据。默认不写入材料库。"
            ),
        }
    m = (method or "").lower()
    mb = matched_by or ""
    conf_txt = ""
    if isinstance(confidence, (int, float)):
        conf_txt = f"置信约 {int(round(float(confidence) * 100))}%。"
    note_txt = (note or "").strip()

    if "content" in m or "正文" in mb or "ai" in m:
        return {
            "how": "系统+AI 按正文",
            "why": (
                f"已抽读文件正文再归类，建议「{slot} · {slot_label}」。{conf_txt}"
                + (f"{mb}。" if mb else "")
                + (f" {note_txt}" if note_txt else "请预览核对正文后再合入。")
            )[:420],
        }
    if zip_path and ("path" in m or "目录" in mb):
        top = zip_path.replace("\\", "/").split("/")[0]
        return {
            "how": "目录 + 正文复核",
            "why": (
                f"ZIP 路径在「{top}/」，对应「{slot} · {slot_label}」；"
                f"同时已抽读正文做校验。{conf_txt}"
                + (f" {note_txt}" if note_txt else "若正文与目录不符，请改目录或取消勾选。")
            )[:420],
        }
    if "manual" in m:
        return {
            "how": "你指定的目录",
            "why": f"当前为手动模式，已放入「{slot} · {slot_label}」。可随时修改。",
        }
    if "fallback" in m or "未分到" in (note or ""):
        return {
            "how": "暂无把握 · 先放建议目录",
            "why": (
                f"正文/文件名未命中明确教学要素，系统暂放入「{slot} · {slot_label}」。"
                f"{conf_txt}请点「预览」核对后改目录，或取消勾选排除。"
            ),
        }
    return {
        "how": "规则/关键词",
        "why": (
            f"按路径或正文关键词建议归入「{slot} · {slot_label}」。{conf_txt}"
            + (f"依据：{mb or note or '启发式匹配'}。")
        ),
    }


def _expand_upload_files(
    files: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """展开多文件 / ZIP → work_items；跳过项进 skipped。"""
    import io
    import zipfile

    work_items: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    for f in files:
        fname = str(f.get("filename") or "upload.bin")
        data = f.get("data") or b""
        if not data:
            skipped.append({"file": fname, "reason": "空文件"})
            continue
        if fname.lower().endswith(".zip") or Path(fname).suffix.lower() == ".zip":
            try:
                zf = zipfile.ZipFile(io.BytesIO(data))
            except zipfile.BadZipFile:
                skipped.append({"file": fname, "reason": "不是有效 ZIP"})
                continue
            for info in zf.infolist():
                if info.is_dir():
                    continue
                from .zip_import import decode_zip_filename

                rel = decode_zip_filename(info)
                name = Path(rel).name
                if not name or name.startswith("."):
                    continue
                if name == ".gitkeep":
                    continue
                if ".." in Path(rel).parts:
                    skipped.append({"file": rel, "reason": "非法路径"})
                    continue
                try:
                    raw = zf.read(info)
                except Exception as e:
                    skipped.append({"file": info.filename, "reason": str(e)})
                    continue
                if len(raw) > 40 * 1024 * 1024:
                    from .import_limits import member_too_large_message

                    skipped.append({"file": info.filename, "reason": member_too_large_message(name)})
                    continue
                work_items.append(
                    {
                        "filename": name,
                        "data": raw,
                        "from_zip": fname,
                        "zip_path": rel,
                    }
                )
            continue
        if len(data) > 40 * 1024 * 1024:
            from .import_limits import member_too_large_message

            skipped.append({"file": fname, "reason": member_too_large_message(fname)})
            continue
        work_items.append({"filename": fname, "data": data, "from_zip": None, "zip_path": None})
    # 整批体量保护：过多文件时仍可分析，但提示
    if len(work_items) > 80:
        skipped.append(
            {
                "file": "(批次)",
                "reason": f"本批共 {len(work_items)} 个文件，AI 分析可能超过 2 分钟；可拆包或取消勾选 AI。",
            }
        )
    return work_items, skipped


def _match_one_item(
    item: dict[str, Any],
    *,
    mode: str,
    default_slot: str,
    note: str,
    use_ai: bool,
) -> dict[str, Any]:
    """单文件归类。use_ai=True 时会调模型（预览任务请用批量路径，避免逐条调用）。"""
    fname = item["filename"]
    data = item["data"]
    if mode == "manual":
        return {
            "slot": default_slot,
            "suggested_slot": default_slot,
            "method": "manual",
            "confidence": 1.0,
            "matched_by": "教师指定目录（可在下方修改）",
            "note": note or "",
            "clause_id": None,
            "ai_note": "",
            "content_signals": [],
            "is_meta_content": False,
            "snippet": "",
            "snippet_len": 0,
        }

    import tempfile

    from .zip_classify_agent import SLOT_CHAIN, ai_classify_batch, heuristic_classify

    with tempfile.TemporaryDirectory(prefix="tea_one_") as td:
        root = Path(td)
        rel = item.get("zip_path") or fname
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        it = heuristic_classify(root, dest)
        if use_ai and not it.get("is_meta_content"):
            try:
                refined = ai_classify_batch([it], force_content_review=True)
                if refined:
                    it = refined[0]
            except Exception as e:
                it["ai_error"] = str(e)
                it["ai_note"] = f"大模型调用失败：{e}"

        slot = it.get("slot") or "uncategorized"
        if it.get("is_meta_content") or it.get("quality_hint") == "irrelevant":
            slot = "uncategorized"
        elif slot not in SLOT_CHAIN and slot != "standards":
            flat = _classify_file_to_slot(
                fname, data, use_ai=False, fallback_slot=default_slot
            )
            # 仍挂上 heuristic 条目，便于后续批量 AI
            flat["_ai_item"] = {
                "path": rel.replace("\\", "/"),
                "slot": flat.get("slot"),
                "note": flat.get("note"),
                "confidence": flat.get("confidence"),
                "matched_by": flat.get("matched_by"),
                "snippet": flat.get("snippet") or it.get("snippet") or "",
                "content_signals": flat.get("content_signals") or [],
                "method": flat.get("method"),
            }
            return flat

        return {
            "slot": slot,
            "suggested_slot": slot,
            "method": it.get("method") or "content",
            "confidence": it.get("confidence"),
            "matched_by": it.get("matched_by") or "",
            "clause_id": it.get("clause_id"),
            "note": (it.get("note") or "")[:400],
            "ai_note": (it.get("ai_note") or it.get("ai_reason") or "")[:400],
            "content_signals": it.get("content_signals") or [],
            "quality_hint": it.get("quality_hint"),
            "is_meta_content": bool(it.get("is_meta_content")),
            "snippet": (it.get("snippet") or "")[:900],
            "snippet_len": len(it.get("snippet") or ""),
            "_ai_item": it,
        }


def _slots_for_review() -> list[dict[str, str]]:
    """核对页目录选项：能力链 +「不写入」占位（避免 uncategorized 回落到 01_outcomes）。"""
    rows = [{"id": s, "label": CHAIN_MEANING.get(s, s)} for s in SLOT_CHOICES]
    rows.append({"id": "__exclude__", "label": "不写入材料库（非教学证据/排除）"})
    return rows


def _finalize_review_item(
    *,
    item_id: str,
    item: dict[str, Any],
    blob_name: str,
    match_info: dict[str, Any],
    default_slot: str,
) -> dict[str, Any]:
    is_meta = _is_package_meta(item["filename"], item.get("zip_path"))
    is_slot_readme = (
        (item["filename"] or "").lower() == "readme.txt"
        and item.get("zip_path")
        and "/" in (item.get("zip_path") or "").replace("\\", "/")
    )
    if match_info.get("is_meta_content") or match_info.get("quality_hint") == "irrelevant":
        is_meta = True
    if is_meta or is_slot_readme:
        if is_slot_readme and not match_info.get("is_meta_content"):
            match_info = {
                **match_info,
                "method": "meta",
                "matched_by": "目录说明 README",
                "note": "能力链目录说明文件，一般不必写入材料库",
                "slot": "uncategorized",
                "suggested_slot": "uncategorized",
            }
        why = _human_classify_why(
            method=match_info.get("method") or "meta",
            matched_by=match_info.get("matched_by"),
            note=match_info.get("note") or match_info.get("ai_note"),
            slot=match_info.get("slot") or "uncategorized",
            zip_path=item.get("zip_path"),
            is_meta=True,
            confidence=match_info.get("confidence"),
        )
        include_default = False
        final_slot = "__exclude__"
        suggested = "uncategorized"
    else:
        why = _human_classify_why(
            method=match_info.get("method"),
            matched_by=match_info.get("matched_by"),
            note=match_info.get("note") or match_info.get("ai_note"),
            slot=match_info.get("slot") or default_slot,
            zip_path=item.get("zip_path"),
            is_meta=False,
            confidence=match_info.get("confidence"),
        )
        include_default = True
        suggested = match_info.get("suggested_slot") or match_info.get("slot") or default_slot
        if suggested not in SLOT_CHOICES:
            # 未归入能力链：默认排除，避免下拉回落到 01_outcomes
            final_slot = "__exclude__"
            include_default = False
            suggested = "uncategorized"
        else:
            final_slot = suggested
    safe = _safe_name(item["filename"])
    return {
        "item_id": item_id,
        "file_name": safe,
        "file_size": len(item.get("data") or b""),
        "from_zip": item.get("from_zip"),
        "zip_path": item.get("zip_path"),
        "slot": final_slot,
        "suggested_slot": suggested,
        "method": match_info.get("method"),
        "confidence": match_info.get("confidence"),
        "matched_by": match_info.get("matched_by") or "",
        "clause_id": match_info.get("clause_id"),
        "note": match_info.get("note") or "",
        "ai_note": match_info.get("ai_note") or "",
        "content_signals": match_info.get("content_signals") or [],
        "snippet_len": match_info.get("snippet_len") or 0,
        "how": why["how"],
        "why": why["why"],
        "is_meta": bool(is_meta or is_slot_readme),
        "include": include_default,
        "blob": blob_name,
    }


def _write_job_state(draft_dir: Path, payload: dict[str, Any]) -> None:
    draft_dir.mkdir(parents=True, exist_ok=True)
    (draft_dir / "job.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _run_materials_preview_job(
    *,
    draft_id: str,
    course_id: str,
    teacher_id: str,
    mode: str,
    default_slot: str,
    note: str,
    use_ai: bool,
    work_items: list[dict[str, Any]],
    skipped: list[dict[str, str]],
) -> None:
    """后台：规则抽正文 → 一次 AI 批量复核 → 写 manifest。"""
    draft_dir = DRAFTS_DIR / draft_id
    total = max(len(work_items), 1)

    def progress(pct: int, step: str, message: str, **extra: Any) -> None:
        _write_job_state(
            draft_dir,
            {
                "ok": True,
                "job_id": draft_id,
                "draft_id": draft_id,
                "status": "running",
                "pct": pct,
                "step": step,
                "message": message,
                "use_ai": use_ai,
                "total": len(work_items),
                **extra,
            },
        )

    try:
        progress(8, "expand", "已解压/展开文件，开始抽读正文…")
        pending_ai: list[dict[str, Any]] = []
        rows: list[tuple[str, dict[str, Any], str, dict[str, Any]]] = []

        for i, item in enumerate(work_items):
            item_id = f"ITM-{i:04d}-{uuid.uuid4().hex[:6]}"
            safe = _safe_name(item["filename"])
            blob_name = f"{item_id}_{safe}"
            (draft_dir / blob_name).write_bytes(item["data"])
            # 规则 + 正文（不调 AI）
            match_info = _match_one_item(
                item, mode=mode, default_slot=default_slot, note=note, use_ai=False
            )
            rows.append((item_id, item, blob_name, match_info))
            if (
                use_ai
                and not match_info.get("is_meta_content")
                and not _is_package_meta(item["filename"], item.get("zip_path"))
            ):
                ai_it = match_info.pop("_ai_item", None)
                if ai_it is None:
                    # 构造批量用条目
                    ai_it = {
                        "path": item.get("zip_path") or item["filename"],
                        "slot": match_info.get("slot"),
                        "note": match_info.get("note"),
                        "confidence": match_info.get("confidence"),
                        "matched_by": match_info.get("matched_by"),
                        "snippet": match_info.get("snippet") or "",
                        "content_signals": match_info.get("content_signals") or [],
                        "method": match_info.get("method"),
                    }
                else:
                    match_info.pop("_ai_item", None)
                ai_it["_row_idx"] = len(pending_ai)
                ai_it["_item_id"] = item_id
                pending_ai.append(ai_it)
            else:
                match_info.pop("_ai_item", None)

            if i % 3 == 0 or i + 1 == len(work_items):
                progress(
                    10 + int(45 * (i + 1) / total),
                    "content",
                    f"系统抽读正文并规则归类 {i + 1}/{len(work_items)}…",
                    done=i + 1,
                )

        if use_ai and pending_ai:
            progress(
                58,
                "ai",
                f"AI 按正文批量复核 {len(pending_ai)} 个文件（通常数十秒～2 分钟，属正常）…",
                ai_count=len(pending_ai),
            )
            try:
                from .zip_classify_agent import SLOT_CHAIN, ai_classify_batch

                refined = ai_classify_batch(pending_ai, force_content_review=True)
                by_id = {x.get("_item_id"): x for x in refined if x.get("_item_id")}
                for item_id, item, blob_name, match_info in rows:
                    ai_it = by_id.get(item_id)
                    if not ai_it:
                        continue
                    slot = ai_it.get("slot") or match_info.get("slot")
                    if ai_it.get("is_meta_content") or ai_it.get("quality_hint") == "irrelevant":
                        slot = "uncategorized"
                        match_info["is_meta_content"] = True
                    elif slot not in SLOT_CHAIN and slot != "standards":
                        slot = "uncategorized"
                    match_info["slot"] = slot
                    match_info["suggested_slot"] = slot
                    match_info["method"] = ai_it.get("method") or "ai+content"
                    match_info["confidence"] = ai_it.get("confidence")
                    match_info["matched_by"] = ai_it.get("matched_by") or "AI 按正文复核"
                    match_info["note"] = (ai_it.get("note") or match_info.get("note") or "")[:400]
                    match_info["ai_note"] = (ai_it.get("ai_note") or ai_it.get("ai_reason") or "")[:400]
                    match_info["quality_hint"] = ai_it.get("quality_hint")
                    match_info["content_signals"] = ai_it.get("content_signals") or match_info.get(
                        "content_signals"
                    )
            except Exception as e:
                progress(70, "ai", f"AI 调用失败，已保留规则结果：{e}")
        else:
            progress(70, "rules_only", "未启用 AI 或无需复核，整理核对清单…")

        progress(88, "assemble", "整理人工核对清单…")
        review_items = [
            _finalize_review_item(
                item_id=item_id,
                item=item,
                blob_name=blob_name,
                match_info=match_info,
                default_slot=default_slot,
            )
            for item_id, item, blob_name, match_info in rows
        ]
        # 草稿里不存原始 bytes
        for it in review_items:
            pass

        slots = _slots_for_review()
        manifest = {
            "draft_id": draft_id,
            "course_id": course_id,
            "teacher_id": teacher_id,
            "mode": mode,
            "default_slot": default_slot,
            "note": note,
            "created_at": _now(),
            "items": review_items,
            "skipped": skipped,
            "slots": slots,
        }
        (draft_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        public_items = [
            {k: v for k, v in it.items() if k != "blob"} | {"blob": it["blob"]}
            for it in review_items
        ]
        result = {
            "ok": True,
            "draft_id": draft_id,
            "mode": mode,
            "needs_review": True,
            "item_count": len(public_items),
            "items": public_items,
            "skipped": skipped,
            "slots": slots,
            "message": (
                f"已解析 {len(public_items)} 个文件：系统抽读正文"
                + ("，并一次批量请 AI 按内容复核" if use_ai else "（未启用 AI）")
                + "；请核对后再确认合入"
                + (f"；另跳过 {len(skipped)} 个" if skipped else "")
            ),
        }
        _write_job_state(
            draft_dir,
            {
                "ok": True,
                "job_id": draft_id,
                "draft_id": draft_id,
                "status": "done",
                "pct": 100,
                "step": "done",
                "message": "分析完成，请人工核对",
                "use_ai": use_ai,
                "result": result,
            },
        )
    except Exception as e:
        _write_job_state(
            draft_dir,
            {
                "ok": False,
                "job_id": draft_id,
                "draft_id": draft_id,
                "status": "error",
                "pct": 100,
                "step": "error",
                "message": f"分析失败：{e}",
                "error": str(e),
            },
        )


def start_materials_preview_job(
    conn: sqlite3.Connection,
    teacher_id: str,
    course_id: str,
    *,
    files: list[dict[str, Any]],
    mode: str = "auto",
    slot: str = "03_course",
    note: str = "",
    use_ai: bool = True,
) -> dict[str, Any]:
    """异步启动材料预览：立刻返回 job_id，前端轮询进度。"""
    import threading

    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权操作该课程"}
    if not files:
        return {"ok": False, "error": "请选择文件或拖入 ZIP/多文件"}
    mode = (mode or "auto").strip().lower()
    if mode not in {"manual", "auto"}:
        mode = "auto"
    default_slot = (slot or "03_course").strip()
    if default_slot not in SLOT_CHOICES:
        default_slot = "03_course"

    from .import_limits import MAX_RUNNING_AI_JOBS, busy_message
    from .import_session import count_running_ai_jobs

    running = count_running_ai_jobs()
    if use_ai and running >= MAX_RUNNING_AI_JOBS:
        return {"ok": False, "busy": True, "error": busy_message(running)}

    work_items, skipped = _expand_upload_files(files)
    if not work_items:
        return {"ok": False, "error": "没有可预览的文件", "skipped": skipped}

    # 去掉超大 data 在线程外复制一份轻量引用（bytes 仍在 work_items 内）
    draft_id = f"DRF-{uuid.uuid4().hex[:12]}"
    draft_dir = DRAFTS_DIR / draft_id
    draft_dir.mkdir(parents=True, exist_ok=True)
    expect = (
        "启用 AI 时通常需要数十秒到 1～2 分钟，属正常；请看进度，勿重复点击。"
        if use_ai
        else "仅规则+正文抽检，通常数秒到半分钟。"
    )
    _write_job_state(
        draft_dir,
        {
            "ok": True,
            "job_id": draft_id,
            "draft_id": draft_id,
            "status": "running",
            "pct": 3,
            "step": "queued",
            "message": "任务已排队，准备解压与扫描…",
            "use_ai": use_ai,
            "expect": expect,
            "total": len(work_items),
        },
    )
    th = threading.Thread(
        target=_run_materials_preview_job,
        kwargs={
            "draft_id": draft_id,
            "course_id": course_id,
            "teacher_id": teacher_id,
            "mode": mode,
            "default_slot": default_slot,
            "note": note,
            "use_ai": use_ai,
            "work_items": work_items,
            "skipped": skipped,
        },
        daemon=True,
    )
    th.start()
    return {
        "ok": True,
        "async": True,
        "job_id": draft_id,
        "draft_id": draft_id,
        "status": "running",
        "expect": expect,
        "message": "已开始分析。" + expect,
        "total": len(work_items),
        "skipped": skipped,
    }


def get_materials_preview_job(
    conn: sqlite3.Connection,
    teacher_id: str,
    course_id: str,
    job_id: str,
) -> dict[str, Any]:
    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权操作该课程"}
    job_id = (job_id or "").strip()
    path = DRAFTS_DIR / job_id / "job.json"
    if not path.is_file():
        return {"ok": False, "error": "任务不存在或已过期"}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"ok": False, "error": "任务状态损坏"}
    # 轻量鉴权：完成后的 manifest 也核对归属
    man = DRAFTS_DIR / job_id / "manifest.json"
    if man.is_file():
        try:
            m = json.loads(man.read_text(encoding="utf-8"))
            if m.get("teacher_id") != teacher_id or m.get("course_id") != course_id:
                return {"ok": False, "error": "无权查看该任务"}
        except Exception:
            pass
    data["ok"] = data.get("ok", True)
    return data


def preview_materials_ingest(
    conn: sqlite3.Connection,
    teacher_id: str,
    course_id: str,
    *,
    files: list[dict[str, Any]],
    mode: str = "auto",
    slot: str = "03_course",
    note: str = "",
    use_ai: bool = True,
) -> dict[str, Any]:
    """兼容入口：默认走异步任务。"""
    return start_materials_preview_job(
        conn,
        teacher_id,
        course_id,
        files=files,
        mode=mode,
        slot=slot,
        note=note,
        use_ai=use_ai,
    )


def preview_material_draft_item(
    conn: sqlite3.Connection,
    teacher_id: str,
    course_id: str,
    draft_id: str,
    item_id: str,
) -> dict[str, Any]:
    """预览材料核对草稿中的单个文件正文。"""
    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权操作该课程"}
    draft_id = (draft_id or "").strip()
    item_id = (item_id or "").strip()
    draft_dir = DRAFTS_DIR / draft_id
    man_path = draft_dir / "manifest.json"
    if not man_path.is_file():
        return {"ok": False, "error": "草稿不存在或已过期，请重新上传"}
    try:
        manifest = json.loads(man_path.read_text(encoding="utf-8"))
    except Exception:
        return {"ok": False, "error": "草稿损坏"}
    if manifest.get("teacher_id") != teacher_id or manifest.get("course_id") != course_id:
        return {"ok": False, "error": "草稿与当前课程/账号不匹配"}
    item = next((x for x in (manifest.get("items") or []) if x.get("item_id") == item_id), None)
    if not item:
        return {"ok": False, "error": "找不到该文件"}
    blob = draft_dir / (item.get("blob") or "")
    if not blob.is_file():
        return {"ok": False, "error": "草稿文件缺失"}
    from .file_access import preview_local_file

    out = preview_local_file(blob, max_chars=24000)
    out["item_id"] = item_id
    out["file_name"] = item.get("file_name") or blob.name
    out["slot"] = item.get("slot")
    out["why"] = item.get("why")
    out["how"] = item.get("how")
    out["zip_path"] = item.get("zip_path")
    return out


def confirm_materials_ingest(
    conn: sqlite3.Connection,
    teacher_id: str,
    course_id: str,
    *,
    draft_id: str,
    items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """人工核对后确认合入：以教师改过的 slot 为准。"""
    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权操作该课程"}
    draft_id = (draft_id or "").strip()
    draft_dir = DRAFTS_DIR / draft_id
    man_path = draft_dir / "manifest.json"
    if not man_path.is_file():
        return {"ok": False, "error": "草稿不存在或已过期，请重新上传预览"}
    try:
        manifest = json.loads(man_path.read_text(encoding="utf-8"))
    except Exception:
        return {"ok": False, "error": "草稿损坏"}
    if manifest.get("teacher_id") != teacher_id or manifest.get("course_id") != course_id:
        return {"ok": False, "error": "草稿与当前课程/账号不匹配"}

    overrides = {str(x.get("item_id")): x for x in (items or []) if x.get("item_id")}
    accepted: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = list(manifest.get("skipped") or [])

    for it in manifest.get("items") or []:
        iid = it["item_id"]
        # 元数据/交接说明：即使你勾了，也不允许写入材料库
        # （否则会污染「毕业能力要求」证据，出现你截图那种“内容毫不相干”的情况）
        if it.get("is_meta") or _is_package_meta(it.get("file_name") or "", it.get("zip_path")):
            skipped.append({"file": it["file_name"], "reason": "包元数据不写入材料库"})
            continue
        ov = overrides.get(iid) or {}
        include = ov.get("include", it.get("include", True))
        if include in (False, 0, "0", "false", "no"):
            skipped.append({"file": it["file_name"], "reason": "人工排除"})
            continue
        slot = str(ov.get("slot") or it.get("slot") or "03_course").strip()
        if slot in {"__exclude__", "uncategorized", ""}:
            skipped.append({"file": it["file_name"], "reason": "未指定有效目录 / 不写入"})
            continue
        if slot not in SLOT_CHOICES:
            skipped.append({"file": it["file_name"], "reason": f"无效目录 {slot}"})
            continue
        blob_name = it.get("blob") or ""
        blob_path = draft_dir / blob_name
        if not blob_path.is_file():
            skipped.append({"file": it["file_name"], "reason": "草稿文件缺失"})
            continue
        data = blob_path.read_bytes()
        note_bits = []
        if manifest.get("note"):
            note_bits.append(str(manifest["note"]))
        if it.get("from_zip"):
            note_bits.append(f"来自 ZIP:{it['from_zip']}")
        sug = it.get("suggested_slot")
        if sug and sug != slot:
            note_bits.append(f"原建议:{sug}→人工改为:{slot}")
        elif it.get("matched_by"):
            note_bits.append(str(it["matched_by"]))
        if it.get("clause_id"):
            note_bits.append(f"条款:{it['clause_id']}")
        full_note = " · ".join(note_bits)[:500]
        r = upload_material(
            conn,
            teacher_id,
            course_id,
            filename=it["file_name"],
            data=data,
            slot=slot,
            note=full_note,
        )
        if r.get("ok"):
            mat = r["material"]
            mat["match"] = {
                "method": it.get("method"),
                "suggested_slot": sug,
                "final_slot": slot,
                "matched_by": it.get("matched_by"),
                "human_edited": bool(sug and sug != slot),
            }
            accepted.append(mat)
        else:
            skipped.append({"file": it["file_name"], "reason": r.get("error") or "合入失败"})

    # 清理草稿
    try:
        import shutil

        shutil.rmtree(draft_dir, ignore_errors=True)
    except Exception:
        pass

    return {
        "ok": True,
        "accepted_count": len(accepted),
        "skipped_count": len(skipped),
        "materials": accepted,
        "skipped": skipped,
        "message": f"已确认合入 {len(accepted)} 个文件" + (f"；跳过 {len(skipped)} 个" if skipped else ""),
    }


def ingest_materials_batch(
    conn: sqlite3.Connection,
    teacher_id: str,
    course_id: str,
    *,
    files: list[dict[str, Any]],
    mode: str = "manual",
    slot: str = "03_course",
    note: str = "",
    use_ai: bool = True,
) -> dict[str, Any]:
    """兼容旧调用：默认走预览（需人工确认）。"""
    return preview_materials_ingest(
        conn,
        teacher_id,
        course_id,
        files=files,
        mode=mode,
        slot=slot,
        note=note,
        use_ai=use_ai,
    )


def delete_material(
    conn: sqlite3.Connection, teacher_id: str, material_id: str
) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM teacher_material WHERE material_id=?", (material_id,)
    ).fetchone()
    if not row:
        return {"ok": False, "error": "材料不存在"}
    if not _teacher_owns_course(conn, teacher_id, row["course_id"]):
        return {"ok": False, "error": "无权删除"}
    if (row["teacher_id"] or "").strip() != teacher_id:
        return {"ok": False, "error": "无权删除（仅上传者）"}
    path = ROOT / row["storage_path"]
    try:
        if path.is_file():
            path.unlink()
    except OSError:
        pass
    conn.execute("DELETE FROM teacher_material WHERE material_id=?", (material_id,))
    conn.commit()
    return {"ok": True}


def get_material_file(
    conn: sqlite3.Connection, teacher_id: str, material_id: str
) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM teacher_material WHERE material_id=?", (material_id,)
    ).fetchone()
    if not row:
        return {"ok": False, "error": "材料不存在"}
    if not _teacher_owns_course(conn, teacher_id, row["course_id"]):
        return {"ok": False, "error": "无权下载"}
    if (row["teacher_id"] or "").strip() != teacher_id:
        return {"ok": False, "error": "无权下载（仅上传者）"}
    path = ROOT / row["storage_path"]
    if not path.is_file():
        return {"ok": False, "error": "文件缺失"}
    return {"ok": True, "path": path, "file_name": row["file_name"]}


def list_assignments(
    conn: sqlite3.Connection, teacher_id: str, course_id: str
) -> dict[str, Any]:
    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权查看该课程"}
    rows = conn.execute(
        """SELECT a.*, e.name AS experiment_name,
                  (SELECT COUNT(*) FROM submission s WHERE s.assignment_id=a.assignment_id) AS submission_count,
                  (SELECT COUNT(*) FROM submission s
                    WHERE s.assignment_id=a.assignment_id AND s.status='submitted') AS pending_count,
                  (SELECT COUNT(*) FROM submission s
                    WHERE s.assignment_id=a.assignment_id AND s.status='accepted') AS accepted_count
           FROM assignment a
           LEFT JOIN experiment e ON e.experiment_id=a.experiment_id
           WHERE a.course_id=? AND a.teacher_id=?
           ORDER BY a.created_at DESC""",
        (course_id, teacher_id),
    ).fetchall()
    items = []
    for r in rows:
        d = dict(r)
        meta = _assignment_deadline_meta(d)
        d.update(meta)
        items.append(d)
    return {"ok": True, "items": items}


def polish_assignment_description(
    conn: sqlite3.Connection,
    teacher_id: str,
    course_id: str,
    *,
    draft: str,
    title: str = "",
    experiment_name: str = "",
) -> dict[str, Any]:
    """教师草稿 → AI/规则润色为可发给学生的布置说明。"""
    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权操作该课程"}
    raw = (draft or "").strip()
    if not raw:
        return {"ok": False, "error": "请先写几句题目要求或评分要点"}
    if len(raw) > 3000:
        raw = raw[:3000]
    course = conn.execute("SELECT name FROM course WHERE course_id=?", (course_id,)).fetchone()
    course_name = (course["name"] if course else "") or course_id
    title = (title or "").strip()
    experiment_name = (experiment_name or "").strip()

    # 无 Key 时的规则润色：结构化分段，不编造教师没写的硬性要求
    def _rule_polish(text: str) -> str:
        lines = [ln.strip() for ln in text.replace("\r\n", "\n").split("\n") if ln.strip()]
        body = "\n".join(f"- {ln.lstrip('-•* ')}" for ln in lines) if lines else f"- {text}"
        head = f"【{title}】" if title else "【实验作业说明】"
        bits = [
            head,
            f"课程：{course_name}" + (f" · 关联实验：{experiment_name}" if experiment_name else ""),
            "",
            "一、作业要求",
            body,
            "",
            "二、提交说明",
            "- 请下载《通用实验报告模板》，按强制命名规则提交。",
            "- 系统会做初步评审（不强制修改）；确认提交后由教师终审是否采信。",
            "",
            "三、评分关注点（据教师草稿整理）",
            "- 结构完整、数据/步骤可复核、结论有依据。",
        ]
        return "\n".join(bits)

    polished = None
    mode = "rule"
    try:
        from .content_audit import _deepseek_chat, _load_env

        _load_env()
        system = {
            "role": "system",
            "content": (
                "你是高校实验课助教，帮助教师润色「作业布置说明」。"
                "保留教师原意，不新增教师未提及的硬性扣分项或虚假截止规则。"
                "语言正式、条理清晰，适合发给学生。"
                "输出 JSON：{polished: string, tips: string[]}。"
                "polished 用中文，可含简短小标题；tips 为 1～3 条可选改进提示给教师看。"
            ),
        }
        user = {
            "role": "user",
            "content": (
                f"课程：{course_name}\n"
                f"布置标题：{title or '（未填）'}\n"
                f"关联实验：{experiment_name or '（不关联）'}\n\n"
                f"教师草稿：\n{raw}"
            ),
        }
        raw_json = _deepseek_chat([system, user], timeout=45)
        data = json.loads(raw_json)
        polished = str(data.get("polished") or "").strip()
        tips = data.get("tips") if isinstance(data.get("tips"), list) else []
        if polished:
            mode = "ai"
            return {
                "ok": True,
                "polished": polished[:4000],
                "tips": [str(t)[:200] for t in tips[:3]],
                "mode": mode,
                "message": "已用 AI 润色，可再改后再发布",
            }
    except Exception as e:
        polished = _rule_polish(raw)
        return {
            "ok": True,
            "polished": polished[:4000],
            "tips": ["当前无可用 AI Key 或调用失败，已用规则模板整理结构；有 Key 时会更自然。"],
            "mode": "rule_fallback",
            "message": f"已规则润色（{e.__class__.__name__}）",
        }

    polished = _rule_polish(raw)
    return {
        "ok": True,
        "polished": polished[:4000],
        "tips": [],
        "mode": mode,
        "message": "已整理说明结构",
    }


def create_assignment(
    conn: sqlite3.Connection, teacher_id: str, course_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    _ensure_assignment_columns(conn)
    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权操作该课程"}
    if not _course_offering_active(conn, course_id):
        return {"ok": False, "error": "本课已由认证端停开，不能再新建布置。如需继续请联系认证老师重新开课。"}
    title = (body.get("title") or "").strip()
    if not title:
        return {"ok": False, "error": "请填写布置标题"}
    now = _now()
    aid = f"ASN-{uuid.uuid4().hex[:12]}"
    exp_id = (body.get("experiment_id") or "").strip() or None
    if exp_id:
        ok = conn.execute(
            "SELECT 1 FROM experiment WHERE experiment_id=? AND course_id=?",
            (exp_id, course_id),
        ).fetchone()
        if not ok:
            return {"ok": False, "error": "实验不属于本课"}
    status = (body.get("status") or "open").strip()
    if status not in {"draft", "open", "closed"}:
        status = "open"
    allow_ext = (body.get("allow_ext") or ".pdf,.docx").strip()
    try:
        max_sub = int(body.get("max_submissions") if body.get("max_submissions") is not None else 0)
    except (TypeError, ValueError):
        max_sub = 0
    try:
        max_bytes = int(body.get("max_file_bytes") or DEFAULT_MAX_BYTES)
    except (TypeError, ValueError):
        max_bytes = DEFAULT_MAX_BYTES
    allow_late = 1 if body.get("allow_late") in (True, 1, "1", "true", "yes") else 0
    due_at = (body.get("due_at") or "").strip() or None
    conn.execute(
        """INSERT INTO assignment
           (assignment_id, course_id, experiment_id, teacher_id, title, description,
            allow_ext, max_submissions, due_at, status, created_at, updated_at,
            allow_late, max_file_bytes)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            aid,
            course_id,
            exp_id,
            teacher_id,
            title,
            (body.get("description") or "")[:4000],
            allow_ext,
            max_sub,
            due_at,
            status,
            now,
            now,
            allow_late,
            max_bytes,
        ),
    )
    conn.commit()
    enrolled = 0
    if status == "open":
        from .student_api import enroll_students_on_course

        enrolled = enroll_students_on_course(conn, course_id)
    return {
        "ok": True,
        "assignment_id": aid,
        "enrolled_students": enrolled,
        "message": (
            f"已布置；已同步 {enrolled} 名学生到本课选课名单。"
            if enrolled
            else "已布置。"
        ),
    }


def update_assignment(
    conn: sqlite3.Connection, teacher_id: str, assignment_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    row = _teacher_owns_assignment(conn, teacher_id, assignment_id)
    if not row:
        return {"ok": False, "error": "布置不存在或无权操作（仅创建者可改）"}
    fields = {}
    for key in ("title", "description", "allow_ext", "due_at", "status"):
        if key in body and body[key] is not None:
            fields[key] = body[key]
    if "max_submissions" in body:
        try:
            fields["max_submissions"] = int(body["max_submissions"])
        except (TypeError, ValueError):
            pass
    if "max_file_bytes" in body:
        try:
            fields["max_file_bytes"] = int(body["max_file_bytes"])
        except (TypeError, ValueError):
            pass
    if "allow_late" in body:
        fields["allow_late"] = (
            1 if body["allow_late"] in (True, 1, "1", "true", "yes") else 0
        )
    if "experiment_id" in body:
        exp_id = (body.get("experiment_id") or "").strip() or None
        if exp_id:
            ok = conn.execute(
                "SELECT 1 FROM experiment WHERE experiment_id=? AND course_id=?",
                (exp_id, row["course_id"]),
            ).fetchone()
            if not ok:
                return {"ok": False, "error": "实验不属于本课"}
        fields["experiment_id"] = exp_id
    if "status" in fields and fields["status"] not in {"draft", "open", "closed"}:
        return {"ok": False, "error": "status 无效"}
    if not fields:
        return {"ok": False, "error": "无更新字段"}
    fields["updated_at"] = _now()
    sets = ", ".join(f"{k}=?" for k in fields)
    conn.execute(
        f"UPDATE assignment SET {sets} WHERE assignment_id=?",
        [*fields.values(), assignment_id],
    )
    conn.commit()
    return {"ok": True}


def list_submissions_for_assignment(
    conn: sqlite3.Connection, teacher_id: str, assignment_id: str
) -> dict[str, Any]:
    a = _teacher_owns_assignment(conn, teacher_id, assignment_id)
    if not a:
        return {"ok": False, "error": "布置不存在或无权查看（仅创建者可批）"}
    course = conn.execute(
        "SELECT name FROM course WHERE course_id=?", (a["course_id"],)
    ).fetchone()
    rows = conn.execute(
        """SELECT s.*, u.username AS student_username, u.display_name AS student_name
           FROM submission s
           JOIN app_user u ON u.user_id=s.student_id
           WHERE s.assignment_id=?
           ORDER BY s.created_at DESC""",
        (assignment_id,),
    ).fetchall()
    items = []
    for r in rows:
        d = dict(r)
        d.pop("storage_path", None)
        d["status_label"] = STATUS_TEACHER.get(d.get("status"), d.get("status"))
        d["is_late"] = bool(d.get("is_late"))
        # 预检摘要给教师只读参考
        pj = d.get("precheck_json")
        if isinstance(pj, str) and pj.strip():
            try:
                d["precheck"] = json.loads(pj)
            except json.JSONDecodeError:
                d["precheck"] = None
        else:
            d["precheck"] = None
        items.append(d)
    meta = _assignment_deadline_meta(a)
    return {
        "ok": True,
        "assignment": {
            "assignment_id": a["assignment_id"],
            "title": a["title"],
            "course_id": a["course_id"],
            "course_name": course["name"] if course else a["course_id"],
            "status": a["status"],
            "due_at": a["due_at"],
            "allow_late": int(a["allow_late"] if "allow_late" in a.keys() else 0),
            **meta,
        },
        "items": items,
    }


def list_course_submissions(
    conn: sqlite3.Connection, teacher_id: str, course_id: str, status: str | None = None
) -> dict[str, Any]:
    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权查看"}
    sql = """SELECT s.*, a.title AS assignment_title, a.assignment_id,
                    u.username AS student_username, u.display_name AS student_name
             FROM submission s
             JOIN assignment a ON a.assignment_id=s.assignment_id
             JOIN app_user u ON u.user_id=s.student_id
             WHERE a.course_id=? AND a.teacher_id=?"""
    args: list[Any] = [course_id, teacher_id]
    if status:
        sql += " AND s.status=?"
        args.append(status)
    sql += " ORDER BY s.created_at DESC"
    items = []
    for r in conn.execute(sql, args):
        d = dict(r)
        d.pop("storage_path", None)
        d["status_label"] = STATUS_TEACHER.get(d.get("status"), d.get("status"))
        d["is_late"] = bool(d.get("is_late"))
        pj = d.get("precheck_json")
        if isinstance(pj, str) and pj.strip():
            try:
                d["precheck"] = json.loads(pj)
            except json.JSONDecodeError:
                d["precheck"] = None
        else:
            d["precheck"] = None
        items.append(d)
    return {"ok": True, "items": items}


def list_course_students(
    conn: sqlite3.Connection, teacher_id: str, course_id: str
) -> dict[str, Any]:
    """本课选课学生 + 交作业进度。不含密码、不含全校名单（全校导入在认证端）。"""
    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权查看"}
    _ensure_assignment_columns(conn)
    enrolled = [
        dict(r)
        for r in conn.execute(
            """SELECT u.user_id, u.username, u.display_name, u.org_code, m.created_at AS enrolled_at
               FROM course_member m
               JOIN app_user u ON u.user_id=m.user_id
               WHERE m.course_id=? AND m.member_role='student' AND u.role='student'
               ORDER BY u.org_code, u.display_name, u.username""",
            (course_id,),
        )
    ]
    extra_ids = [
        r["student_id"]
        for r in conn.execute(
            """SELECT DISTINCT s.student_id
               FROM submission s
               JOIN assignment a ON a.assignment_id=s.assignment_id
               WHERE a.course_id=? AND a.teacher_id=?""",
            (course_id, teacher_id),
        )
    ]
    known = {e["user_id"] for e in enrolled}
    for sid in extra_ids:
        if sid in known:
            continue
        u = conn.execute(
            """SELECT user_id, username, display_name, org_code
               FROM app_user WHERE user_id=? AND role='student'""",
            (sid,),
        ).fetchone()
        if not u:
            continue
        d = dict(u)
        d["enrolled_at"] = None
        enrolled.append(d)
        known.add(sid)

    asgs = [
        dict(r)
        for r in conn.execute(
            """SELECT assignment_id, title, status FROM assignment
               WHERE course_id=? AND teacher_id=?
               ORDER BY created_at DESC""",
            (course_id, teacher_id),
        )
    ]
    open_ids = {a["assignment_id"] for a in asgs if a.get("status") == "open"}
    asg_titles = {a["assignment_id"]: a.get("title") or "" for a in asgs}

    subs_by_student: dict[str, list[dict[str, Any]]] = {}
    for r in conn.execute(
        """SELECT s.student_id, s.assignment_id, s.status, s.created_at, s.file_name
           FROM submission s
           JOIN assignment a ON a.assignment_id=s.assignment_id
           WHERE a.course_id=? AND a.teacher_id=?
           ORDER BY s.created_at DESC""",
        (course_id, teacher_id),
    ):
        subs_by_student.setdefault(r["student_id"], []).append(dict(r))

    items: list[dict[str, Any]] = []
    never = pending = missing_open_n = 0
    for stu in enrolled:
        sid = stu["user_id"]
        slist = subs_by_student.get(sid) or []
        submitted_asg = {s["assignment_id"] for s in slist}
        missing_open = sorted(open_ids - submitted_asg)
        latest = slist[0] if slist else None
        has_pending = any(s.get("status") == "submitted" for s in slist)
        if not slist:
            never += 1
            progress = "未交" if open_ids else "无提交"
            progress_kind = "missing" if open_ids else "idle"
        elif has_pending:
            pending += 1
            progress = "待批"
            progress_kind = "pending"
        elif missing_open:
            missing_open_n += 1
            progress = f"部分未交 {len(submitted_asg & open_ids)}/{len(open_ids)}"
            progress_kind = "partial"
        else:
            st = latest.get("status") if latest else ""
            progress = STATUS_TEACHER.get(st, st or "已交")
            progress_kind = "done" if st == "accepted" else "ok"

        items.append(
            {
                "user_id": sid,
                "username": stu.get("username") or "",
                "display_name": stu.get("display_name") or "",
                "student_no": (stu.get("org_code") or "").strip(),
                "enrolled_at": stu.get("enrolled_at"),
                "submission_count": len(slist),
                "open_assignment_count": len(open_ids),
                "missing_open_count": len(missing_open),
                "latest_status": (latest or {}).get("status"),
                "latest_status_label": STATUS_TEACHER.get(
                    (latest or {}).get("status") or "", ""
                ),
                "latest_assignment_title": asg_titles.get(
                    (latest or {}).get("assignment_id") or "", ""
                ),
                "latest_at": (latest or {}).get("created_at"),
                "latest_file_name": (latest or {}).get("file_name") or "",
                "progress": progress,
                "progress_kind": progress_kind,
            }
        )

    return {
        "ok": True,
        "items": items,
        "summary": {
            "enrolled": len(items),
            "never_submitted": never,
            "pending": pending,
            "missing_open": missing_open_n + never if open_ids else missing_open_n,
            "open_assignments": len(open_ids),
            "assignments": len(asgs),
        },
        "hint": (
            "名单来自本课选课（认证端导入学生后，发布布置会同步进来）。"
            "老师只看本课学号/姓名和交没交，不含密码、不含其他课。"
            if items
            else "本课还没有学生。请认证端在「课程与用户管理」导入学生后，再发布一次布置以同步名单。"
        ),
    }


def get_submission_file(
    conn: sqlite3.Connection, teacher_id: str, submission_id: str
) -> dict[str, Any]:
    row = conn.execute(
        """SELECT s.*, a.course_id, a.assignment_id, a.teacher_id AS assignment_teacher_id
           FROM submission s
           JOIN assignment a ON a.assignment_id=s.assignment_id
           WHERE s.submission_id=?""",
        (submission_id,),
    ).fetchone()
    if not row:
        return {"ok": False, "error": "提交不存在"}
    if not _teacher_owns_assignment(conn, teacher_id, row["assignment_id"]):
        return {"ok": False, "error": "无权下载（仅布置创建者）"}
    path = ROOT / row["storage_path"]
    if not path.is_file():
        # 兼容绝对路径或其它写法
        from .file_access import resolve_storage_path

        alt = resolve_storage_path(row["storage_path"])
        if alt and alt.is_file():
            path = alt
        else:
            return {"ok": False, "error": "文件缺失"}
    from .file_access import guess_content_type

    return {
        "ok": True,
        "path": path,
        "file_name": row["file_name"],
        "content_type": guess_content_type(row["file_name"] or path.name),
    }


def preview_submission_file(
    conn: sqlite3.Connection, teacher_id: str, submission_id: str
) -> dict[str, Any]:
    info = get_submission_file(conn, teacher_id, submission_id)
    if not info.get("ok"):
        return info
    from .file_access import preview_local_file

    prev = preview_local_file(info["path"])
    if not prev.get("ok"):
        return prev
    prev["submission_id"] = submission_id
    prev["download_url"] = f"/api/teacher/submissions/{submission_id}/file"
    return prev


def get_course_artifact_file(
    conn: sqlite3.Connection, teacher_id: str, course_id: str, artifact_id: str
) -> dict[str, Any]:
    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权下载"}
    from .file_access import get_artifact_file

    return get_artifact_file(conn, artifact_id, course_id=course_id)


def review_submission(
    conn: sqlite3.Connection,
    teacher_id: str,
    submission_id: str,
    *,
    status: str,
    teacher_note: str = "",
) -> dict[str, Any]:
    if status not in {"accepted", "returned", "rejected", "submitted"}:
        return {"ok": False, "error": "status 须为 accepted / returned / rejected"}
    row = conn.execute(
        """SELECT s.*, a.course_id, a.assignment_id FROM submission s
           JOIN assignment a ON a.assignment_id=s.assignment_id
           WHERE s.submission_id=?""",
        (submission_id,),
    ).fetchone()
    if not row:
        return {"ok": False, "error": "提交不存在"}
    if not _teacher_owns_assignment(conn, teacher_id, row["assignment_id"]):
        return {"ok": False, "error": "无权批改（仅布置创建者）"}
    now = _now()
    conn.execute(
        """UPDATE submission
           SET status=?, teacher_note=?, reviewed_by=?, reviewed_at=?, updated_at=?
           WHERE submission_id=?""",
        (
            status,
            (teacher_note or "")[:2000],
            teacher_id,
            now,
            now,
            submission_id,
        ),
    )
    conn.commit()
    return {
        "ok": True,
        "submission_id": submission_id,
        "status": status,
        "status_label": STATUS_TEACHER.get(status, status),
    }


def build_accreditation_zip(
    conn: sqlite3.Connection, teacher_id: str, course_id: str
) -> dict[str, Any]:
    """静态材料 + 布置设计对照 + 采信作业 → 规范命名 ZIP。"""
    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权打包该课程"}
    from .package_handoff import build_course_accred_package

    return build_course_accred_package(conn, teacher_id, course_id)


def transfer_course_to_accred(
    conn: sqlite3.Connection, teacher_id: str, course_id: str, *, note: str = ""
) -> dict[str, Any]:
    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权传送该课程"}
    from .package_handoff import transfer_to_accred_inbox

    return transfer_to_accred_inbox(conn, teacher_id, course_id, note=note)


def list_course_handoffs(conn: sqlite3.Connection, teacher_id: str, course_id: str) -> dict[str, Any]:
    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权查看"}
    from .package_handoff import list_teacher_handoffs

    u = conn.execute(
        "SELECT username FROM app_user WHERE user_id=?", (teacher_id,)
    ).fetchone()
    c = conn.execute("SELECT name FROM course WHERE course_id=?", (course_id,)).fetchone()
    return list_teacher_handoffs(
        teacher_id,
        course_id,
        teacher_username=(u["username"] if u else "") or "",
        course_name=(c["name"] if c else "") or "",
    )


def _bind_ux():
    from . import teacher_ux as ux
    ux.bind_helpers(
        now=_now,
        ensure_assignment_columns=_ensure_assignment_columns,
        ensure_material_size_col=_ensure_material_size_col,
        teacher_owns_course=_teacher_owns_course,
    )
    return ux


def course_feedback_summary(conn, teacher_id, course_id, db_path=None):
    return _bind_ux().course_feedback_summary(conn, teacher_id, course_id, db_path=db_path)


def build_pack_plan(conn, teacher_id, course_id):
    return _bind_ux().build_pack_plan(conn, teacher_id, course_id)


def course_graph_summary(conn, teacher_id, course_id):
    return _bind_ux().course_graph_summary(conn, teacher_id, course_id)


def seed_demo_submissions(conn):
    return _bind_ux().seed_demo_submissions(conn)
