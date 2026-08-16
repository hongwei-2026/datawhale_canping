# -*- coding: utf-8 -*-
"""学生端：布置列表、详情、提交与预检（不进认证证据链）。"""

from __future__ import annotations

import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .auth_db import extract_token_from_handler, get_user_by_token, user_public
from .db import ROOT
from .lab_import import DEFAULT_DB

SUBMISSIONS_DIR = ROOT / "storage" / "submissions"
DEFAULT_MAX_BYTES = 20 * 1024 * 1024  # 20MB

STATUS_LABEL = {
    "submitted": "已提交",
    "precheck_fail": "预检未过",
    "returned": "退回修改",
    "accepted": "已批改",
    "rejected": "未通过",
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.strptime(s.strip()[:19], "%Y-%m-%dT%H:%M:%S").replace(
            tzinfo=timezone.utc
        )
    except Exception:
        try:
            return datetime.strptime(s.strip()[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except Exception:
            return None


def require_student(handler, conn: sqlite3.Connection) -> dict[str, Any] | None:
    user = get_user_by_token(conn, extract_token_from_handler(handler))
    if not user or user.get("role") != "student":
        return None
    return user


def _ensure_assignment_columns(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(assignment)").fetchall()}
    if "allow_late" not in cols:
        conn.execute("ALTER TABLE assignment ADD COLUMN allow_late INTEGER NOT NULL DEFAULT 0")
    if "max_file_bytes" not in cols:
        conn.execute(
            f"ALTER TABLE assignment ADD COLUMN max_file_bytes INTEGER NOT NULL DEFAULT {DEFAULT_MAX_BYTES}"
        )
    conn.commit()
    # 0 = 不限次数；放开历史布置的次数上限
    try:
        conn.execute("UPDATE assignment SET max_submissions=0 WHERE max_submissions IS NULL OR max_submissions>0")
        conn.commit()
    except Exception:
        pass
    scol = {r[1] for r in conn.execute("PRAGMA table_info(submission)").fetchall()}
    if "precheck_json" not in scol:
        conn.execute("ALTER TABLE submission ADD COLUMN precheck_json TEXT")
        conn.commit()
    if "is_late" not in scol:
        conn.execute("ALTER TABLE submission ADD COLUMN is_late INTEGER NOT NULL DEFAULT 0")
        conn.commit()


def _unlimited(max_submissions: int | None) -> bool:
    return int(max_submissions or 0) <= 0


def seed_student_demo(conn: sqlite3.Connection) -> None:
    """演示：5 名学生绑定库内全部课程。布置与教师课属由 seed_teacher_demo 负责。"""
    from .auth_db import DEMO_STUDENT_USERNAMES

    _ensure_assignment_columns(conn)
    students = conn.execute(
        f"""SELECT user_id, username FROM app_user
            WHERE role='student' AND username IN ({",".join("?" * len(DEMO_STUDENT_USERNAMES))})""",
        DEMO_STUDENT_USERNAMES,
    ).fetchall()
    if not students:
        return

    courses = conn.execute("SELECT course_id, name FROM course ORDER BY name").fetchall()
    if not courses:
        return

    now = _now()
    for course in courses:
        cid = course["course_id"]
        for student in students:
            mem = conn.execute(
                """SELECT member_id FROM course_member
                   WHERE course_id=? AND user_id=? AND member_role='student'""",
                (cid, student["user_id"]),
            ).fetchone()
            if not mem:
                conn.execute(
                    """INSERT INTO course_member (member_id, course_id, user_id, member_role, created_at)
                       VALUES (?,?,?,'student',?)""",
                    (f"MEM-{uuid.uuid4().hex[:12]}", cid, student["user_id"], now),
                )
    conn.commit()


def enroll_students_on_course(
    conn: sqlite3.Connection, course_id: str, *, student_ids: list[str] | None = None
) -> int:
    """把学生加入 course_member（布置作业后学生端才能看到）。返回新绑定人数。"""
    now = _now()
    if student_ids is None:
        rows = conn.execute(
            "SELECT user_id FROM app_user WHERE role='student' AND status='active'"
        ).fetchall()
        student_ids = [r["user_id"] for r in rows]
    added = 0
    for sid in student_ids:
        sid = str(sid or "").strip()
        if not sid:
            continue
        mem = conn.execute(
            """SELECT member_id FROM course_member
               WHERE course_id=? AND user_id=? AND member_role='student'""",
            (course_id, sid),
        ).fetchone()
        if mem:
            continue
        conn.execute(
            """INSERT INTO course_member (member_id, course_id, user_id, member_role, created_at)
               VALUES (?,?,?,'student',?)""",
            (f"MEM-{uuid.uuid4().hex[:12]}", course_id, sid, now),
        )
        added += 1
    if added:
        conn.commit()
    return added


def enroll_student_into_open_assignment_courses(
    conn: sqlite3.Connection, student_id: str
) -> int:
    """新注册学生：自动加入当前有开放作业的课程。"""
    courses = conn.execute(
        """SELECT DISTINCT course_id FROM assignment WHERE status='open'"""
    ).fetchall()
    n = 0
    for c in courses:
        n += enroll_students_on_course(conn, c["course_id"], student_ids=[student_id])
    return n



def _ext_ok(filename: str, allow_ext: str) -> bool:
    name = (filename or "").lower()
    dot = name.rfind(".")
    if dot < 0:
        return False
    ext = name[dot:]
    allowed = [e.strip().lower() for e in (allow_ext or "").split(",") if e.strip()]
    if not allowed:
        return True
    return ext in allowed


def _safe_filename(name: str) -> str:
    base = Path(name or "upload.bin").name
    base = re.sub(r"[^\w.\u4e00-\u9fff\-]+", "_", base, flags=re.UNICODE)
    return (base or "upload.bin")[:180]


def _course_token(course_name: str) -> str:
    s = re.sub(r"[^\w\u4e00-\u9fff]+", "", (course_name or "").strip(), flags=re.UNICODE)
    return (s or "课程")[:24]


def build_filename_example(
    *,
    display_name: str,
    username: str = "",
    org_code: str = "",
    course_name: str,
    assignment_title: str = "",
    allow_ext: str = ".docx,.pdf",
) -> dict[str, str]:
    """强制命名：姓名_学号_课程名（预习则加 _预习）。"""
    name = re.sub(r"[^\w\u4e00-\u9fff\-]+", "", (display_name or "姓名").strip(), flags=re.UNICODE) or "姓名"
    stu_no = re.sub(r"[^\w\-]+", "", (org_code or "").strip()) or "学号"
    course = _course_token(course_name)
    title = assignment_title or ""
    is_prep = "预习" in title
    exts = [e.strip().lower() for e in (allow_ext or "").split(",") if e.strip()]
    prefer = ".docx" if ".docx" in exts else (exts[0] if exts else ".docx")
    if is_prep:
        pattern = "姓名_学号_课程名_预习" + prefer
        example = f"{name}_{stu_no}_{course}_预习{prefer}"
        rule = (
            f"文件名须为：姓名_学号_课程名_预习{prefer} "
            f"（学号须与账号绑定的学号一致；课程名用于系统预检提示）。"
        )
    else:
        pattern = "姓名_学号_课程名" + prefer
        example = f"{name}_{stu_no}_{course}{prefer}"
        rule = (
            f"文件名须为：姓名_学号_课程名{prefer} "
            f"（学号须与账号绑定的学号一致；课程名用于系统预检提示）。"
        )
    return {
        "pattern": pattern,
        "example": example,
        "rule": rule,
        "kind": "prep" if is_prep else "report",
        "org_code": stu_no,
    }


def validate_forced_file_rules(
    filename: str,
    *,
    allow_ext: str,
    username: str = "",
    org_code: str = "",
    display_name: str = "",
    course_name: str = "",
    assignment_title: str = "",
) -> dict[str, Any]:
    """只强制：扩展名 + 命名格式（姓名_学号_课程…）。不通过则阻断上传/评审。"""
    raw = Path(filename or "").name
    hint = build_filename_example(
        display_name=display_name or username or "姓名",
        username=username,
        org_code=org_code,
        course_name=course_name,
        assignment_title=assignment_title,
        allow_ext=allow_ext,
    )
    if not raw or raw.startswith("."):
        return {"ok": False, "error": f"文件名无效。{hint['rule']} 示例：{hint['example']}"}

    # 禁止直接交模板下载名
    banned = {
        "lab_report_template.docx",
        "通用实验报告模板.docx",
        "通用实验报告模板.md",
    }
    if raw.lower() in {b.lower() for b in banned} or raw.endswith("_实验报告模板.docx"):
        return {
            "ok": False,
            "error": f"请勿直接提交空白模板文件。请按命名规则另存后再交。示例：{hint['example']}",
        }

    if not _ext_ok(raw, allow_ext):
        return {
            "ok": False,
            "error": f"文件类型不符合要求，允许：{allow_ext}。{hint['rule']} 示例：{hint['example']}",
        }

    stem = Path(raw).stem
    user = (username or "").strip()
    code = (org_code or "").strip()
    is_prep = hint["kind"] == "prep"

    if is_prep and not stem.endswith("_预习"):
        return {
            "ok": False,
            "error": (
                f"预习作业文件名须以「_预习」结尾。"
                f"{hint['rule']} 示例：{hint['example']}"
            ),
        }

    # 去掉可选后缀后再分段
    check_stem = stem
    for suffix in ("_预习", "_实验报告"):
        if check_stem.endswith(suffix):
            check_stem = check_stem[: -len(suffix)]
            break

    parts = [p for p in check_stem.split("_") if p]
    if len(parts) < 3:
        return {
            "ok": False,
            "error": (
                f"文件命名分段不足：请用下划线分隔「姓名_学号_课程名」。"
                f"示例：{hint['example']}"
            ),
        }

    # 学号必须作为下划线分段之一（优先）；兼容旧规则中的登录名
    code_l = code.lower()
    user_l = user.lower()
    has_code = bool(code) and any(p.lower() == code_l for p in parts)
    has_user = bool(user) and any(p.lower() == user_l for p in parts)
    if code and not has_code:
        # 兼容：若仍用登录名分段且与旧文件一致，暂允许但提示
        if has_user:
            pass
        else:
            return {
                "ok": False,
                "error": (
                    f"文件名须包含你的学号分段「{code}」（姓名_学号_课程名…）。"
                    f"{hint['rule']} 示例：{hint['example']}"
                ),
            }
    elif not code and user and not has_user:
        return {
            "ok": False,
            "error": (
                f"账号未绑定学号，且文件名未包含登录名「{user}」。请联系认证端导入学号后再交。"
                f"示例：{hint['example']}"
            ),
        }

    return {"ok": True, "hint": hint}


def _assignment_row_public(row: sqlite3.Row, *, my_status: str | None, attempts: int) -> dict:
    due = row["due_at"]
    due_dt = _parse_iso(due)
    now = datetime.now(timezone.utc)
    overdue = bool(due_dt and now > due_dt)
    allow_late = int(row["allow_late"] if "allow_late" in row.keys() else 0)
    max_bytes = int(
        row["max_file_bytes"] if "max_file_bytes" in row.keys() else DEFAULT_MAX_BYTES
    )
    max_sub = int(row["max_submissions"] or 0)
    under_limit = _unlimited(max_sub) or attempts < max_sub
    can_submit = row["status"] == "open" and ((not overdue) or allow_late) and under_limit
    if row["status"] == "closed":
        status_label = "已关闭"
    elif overdue and allow_late:
        status_label = "开放·可迟交"
    elif overdue:
        status_label = "已截止"
    elif row["status"] == "open":
        status_label = "开放"
    else:
        status_label = row["status"]
    return {
        "assignment_id": row["assignment_id"],
        "course_id": row["course_id"],
        "course_name": row["course_name"] if "course_name" in row.keys() else None,
        "experiment_id": row["experiment_id"],
        "experiment_name": row["experiment_name"] if "experiment_name" in row.keys() else None,
        "title": row["title"],
        "description": row["description"],
        "allow_ext": row["allow_ext"],
        "max_submissions": max_sub,
        "unlimited_submissions": _unlimited(max_sub),
        "max_file_bytes": max_bytes,
        "due_at": due,
        "allow_late": bool(allow_late),
        "status": row["status"],
        "status_label": status_label,
        "overdue": overdue,
        "attempts_used": attempts,
        "can_submit": can_submit,
        "my_latest_status": my_status,
        "my_latest_status_label": STATUS_LABEL.get(my_status or "", "未提交")
        if my_status
        else "未提交",
        "has_report_template": True,
        "report_template_url": f"/api/student/assignments/{row['assignment_id']}/report-template.docx",
    }


def list_assignments_for_student(conn: sqlite3.Connection, student_id: str) -> list[dict]:
    _ensure_assignment_columns(conn)
    rows = conn.execute(
        """
        SELECT a.*, c.name AS course_name, e.name AS experiment_name
        FROM assignment a
        JOIN course c ON c.course_id = a.course_id
        JOIN course_member m
          ON m.course_id = a.course_id AND m.user_id = ? AND m.member_role = 'student'
        LEFT JOIN experiment e ON e.experiment_id = a.experiment_id
        WHERE a.status IN ('open', 'closed')
        ORDER BY
          CASE a.status WHEN 'open' THEN 0 ELSE 1 END,
          a.due_at IS NULL, a.due_at, a.created_at DESC
        """,
        (student_id,),
    ).fetchall()
    out = []
    for row in rows:
        subs = conn.execute(
            """SELECT status FROM submission
               WHERE assignment_id=? AND student_id=?
               ORDER BY attempt DESC, created_at DESC""",
            (row["assignment_id"], student_id),
        ).fetchall()
        attempts = len(subs)
        latest = subs[0]["status"] if subs else None
        out.append(_assignment_row_public(row, my_status=latest, attempts=attempts))
    return out


def get_assignment_detail(
    conn: sqlite3.Connection, student_id: str, assignment_id: str
) -> dict[str, Any]:
    _ensure_assignment_columns(conn)
    row = conn.execute(
        """
        SELECT a.*, c.name AS course_name, e.name AS experiment_name
        FROM assignment a
        JOIN course c ON c.course_id = a.course_id
        JOIN course_member m
          ON m.course_id = a.course_id AND m.user_id = ? AND m.member_role = 'student'
        LEFT JOIN experiment e ON e.experiment_id = a.experiment_id
        WHERE a.assignment_id = ?
        """,
        (student_id, assignment_id),
    ).fetchone()
    if not row:
        return {"ok": False, "error": "找不到该布置，或你未选此课"}
    subs = conn.execute(
        """SELECT submission_id, attempt, file_name, file_size, status, is_late,
                  precheck_note, precheck_json, teacher_note, created_at, updated_at, reviewed_at
           FROM submission
           WHERE assignment_id=? AND student_id=?
           ORDER BY attempt DESC""",
        (assignment_id, student_id),
    ).fetchall()
    attempts = len(subs)
    latest = subs[0]["status"] if subs else None
    info = _assignment_row_public(row, my_status=latest, attempts=attempts)
    from .report_precheck import STANDARDS_FOR_STUDENT

    info["precheck_standards"] = STANDARDS_FOR_STUDENT
    # 强制命名提示（需登录名；调用方若知用户可覆盖）
    stu = conn.execute(
        "SELECT username, display_name, org_code FROM app_user WHERE user_id=?", (student_id,)
    ).fetchone()
    if stu:
        info["filename_rule"] = build_filename_example(
            display_name=stu["display_name"] or stu["username"],
            username=stu["username"],
            org_code=stu["org_code"] or "",
            course_name=info.get("course_name") or "",
            assignment_title=info.get("title") or "",
            allow_ext=info.get("allow_ext") or ".docx,.pdf",
        )
    history = []
    for s in subs:
        precheck_obj = None
        raw_json = s["precheck_json"] if "precheck_json" in s.keys() else None
        if raw_json:
            try:
                import json as _json

                precheck_obj = _json.loads(raw_json)
            except Exception:
                precheck_obj = None
        history.append(
            {
                "submission_id": s["submission_id"],
                "attempt": s["attempt"],
                "file_name": s["file_name"],
                "file_size": s["file_size"],
                "status": s["status"],
                "status_label": STATUS_LABEL.get(s["status"], s["status"]),
                "is_late": bool(s["is_late"]) if "is_late" in s.keys() else False,
                "precheck_note": s["precheck_note"],
                "precheck": precheck_obj,
                "teacher_note": s["teacher_note"],
                "created_at": s["created_at"],
                "updated_at": s["updated_at"],
                "reviewed_at": s["reviewed_at"],
            }
        )
    return {"ok": True, "assignment": info, "submissions": history}


def _draft_dir(student_id: str, assignment_id: str, draft_id: str) -> Path:
    return ROOT / "storage" / "submission_drafts" / student_id / assignment_id / draft_id


def review_assignment(
    conn: sqlite3.Connection,
    student_id: str,
    assignment_id: str,
    *,
    filename: str,
    data: bytes,
) -> dict[str, Any]:
    """上传后仅做初步评审，不入库。学生看完意见再决定是否确认提交。"""
    _ensure_assignment_columns(conn)
    detail = get_assignment_detail(conn, student_id, assignment_id)
    if not detail.get("ok"):
        return detail
    a = detail["assignment"]

    if a["status"] != "open":
        return {"ok": False, "error": "该布置已关闭，无法提交"}
    if a["overdue"] and not a["allow_late"]:
        return {"ok": False, "error": "已过截止时间，且不允许迟交"}

    raw_name = Path(filename or "").name
    stu = conn.execute(
        "SELECT username, display_name, org_code FROM app_user WHERE user_id=?", (student_id,)
    ).fetchone()
    if not stu:
        return {"ok": False, "error": "用户不存在"}
    forced = validate_forced_file_rules(
        raw_name,
        allow_ext=a["allow_ext"],
        username=stu["username"],
        org_code=stu["org_code"] or "",
        display_name=stu["display_name"] or stu["username"],
        course_name=str(a.get("course_name") or ""),
        assignment_title=str(a.get("title") or ""),
    )
    if not forced.get("ok"):
        return {
            "ok": False,
            "error": forced.get("error") or "文件命名或类型不符合强制要求",
            "filename_rule": forced.get("hint")
            or build_filename_example(
                display_name=stu["display_name"] or stu["username"],
                username=stu["username"],
                org_code=stu["org_code"] or "",
                course_name=str(a.get("course_name") or ""),
                assignment_title=str(a.get("title") or ""),
                allow_ext=a["allow_ext"],
            ),
        }

    safe_name = _safe_filename(raw_name)
    # 落盘名仍须满足强制规则（防清洗后破坏命名）
    forced2 = validate_forced_file_rules(
        safe_name,
        allow_ext=a["allow_ext"],
        username=stu["username"],
        org_code=stu["org_code"] or "",
        display_name=stu["display_name"] or stu["username"],
        course_name=str(a.get("course_name") or ""),
        assignment_title=str(a.get("title") or ""),
    )
    if not forced2.get("ok"):
        return {
            "ok": False,
            "error": "文件名含无法保留的字符，请按示例仅用汉字/字母/数字/下划线重命名后再交。"
            f" 示例：{(forced.get('hint') or {}).get('example') or ''}",
            "filename_rule": forced.get("hint"),
        }

    size = len(data or b"")
    if size <= 0:
        return {"ok": False, "error": "空文件"}
    if size > int(a["max_file_bytes"]):
        mb = int(a["max_file_bytes"]) / (1024 * 1024)
        return {"ok": False, "error": f"文件过大（上限约 {mb:.0f} MB）"}

    draft_id = f"DFT-{uuid.uuid4().hex[:12]}"
    ddir = _draft_dir(student_id, assignment_id, draft_id)
    ddir.mkdir(parents=True, exist_ok=True)
    fpath = ddir / safe_name
    fpath.write_bytes(data)

    from .report_precheck import format_precheck_for_storage, run_report_precheck
    from .report_template import assignment_uses_report_template

    if assignment_uses_report_template(a) and "预习" not in str(a.get("title") or ""):
        pre = run_report_precheck(
            path=fpath,
            filename=safe_name,
            course_name=str(a.get("course_name") or ""),
            assignment_title=str(a.get("title") or ""),
            use_ai=True,
        )
    else:
        pre = {
            "passed": True,
            "level": "ok",
            "verdict": "ok",
            "blocking": False,
            "advisory": True,
            "summary": "初步评审：本布置非强制报告模板。确认提交后由教师审阅。",
            "issues": [],
            "warnings": [],
            "ai_used": False,
            "note_text": "初步评审：待教师审阅（不强制）。",
        }
    # 交错/乱交检测：允许学生提交，但系统警告 + 同步给老师终审。
    expected_course_token = _course_token(str(a.get("course_name") or ""))
    detected_course_token = ""
    try:
        stem = Path(safe_name).stem
        suffix_token = "_预习" if stem.endswith("_预习") else "_实验报告"
        if stem.endswith(suffix_token):
            base = stem[: -len(suffix_token)]
            if base.endswith("_"):
                base = base[:-1]
            parts = [p for p in base.split("_") if p]
            detected_course_part = parts[-1] if len(parts) >= 3 else ""
            detected_course_token = _course_token(detected_course_part)
    except Exception:
        detected_course_token = ""

    if expected_course_token and detected_course_token and detected_course_token != expected_course_token:
        pre.setdefault("warnings", []).append(
            {
                "code": "cross_course",
                "where": "交错/乱交检测",
                "problem": "检测到文件名中的课程名与当前布置所属课程不匹配（疑似交错作业）。系统将把此警告同步给老师终审。",
                "fix": "建议确认是否选对布置；如确为本人误交，请在正文说明（老师会据此终审）。",
            }
        )
        if pre.get("level") in {None, "ok"}:
            pre["level"] = "caution"
            pre["verdict"] = "caution"
            pre["passed"] = False
        if pre.get("summary"):
            pre["summary"] = f"{pre['summary']}（疑似交错作业，建议老师重点核对课程匹配。）"
    if a.get("overdue") and a.get("allow_late"):
        pre.setdefault("warnings", []).append(
            {
                "code": "late",
                "where": "截止时间",
                "problem": "已过截止时间（教师允许迟交）。",
                "fix": "可仍确认提交；是否记迟交由老师决定。",
            }
        )

    pre["blocking"] = False
    pre["advisory"] = True
    meta = {
        "draft_id": draft_id,
        "assignment_id": assignment_id,
        "student_id": student_id,
        "file_name": safe_name,
        "file_size": size,
        "created_at": _now(),
        "precheck": pre,
        "precheck_json": format_precheck_for_storage(pre),
    }
    (ddir / "meta.json").write_text(
        __import__("json").dumps(meta, ensure_ascii=False), encoding="utf-8"
    )
    return {
        "ok": True,
        "draft_id": draft_id,
        "file_name": safe_name,
        "file_size": size,
        "precheck": pre,
        "message": "已生成初步评审。想改就先别交；确认提交后意见会同步给老师。",
    }


def confirm_draft_submit(
    conn: sqlite3.Connection,
    student_id: str,
    assignment_id: str,
    draft_id: str,
) -> dict[str, Any]:
    """学生确认提交：无论初步评审如何，均入库并同步意见给老师。"""
    import json as _json
    import shutil

    _ensure_assignment_columns(conn)
    detail = get_assignment_detail(conn, student_id, assignment_id)
    if not detail.get("ok"):
        return detail
    a = detail["assignment"]
    if a["status"] != "open":
        return {"ok": False, "error": "该布置已关闭，无法提交"}
    if a["overdue"] and not a["allow_late"]:
        return {"ok": False, "error": "已过截止时间，且不允许迟交"}

    attempts = a["attempts_used"]
    max_sub = int(a.get("max_submissions") or 0)
    if not _unlimited(max_sub) and attempts >= max_sub:
        return {"ok": False, "error": f"已达提交次数上限（{max_sub} 次）"}

    draft_id = (draft_id or "").strip()
    ddir = _draft_dir(student_id, assignment_id, draft_id)
    meta_path = ddir / "meta.json"
    if not meta_path.is_file():
        return {"ok": False, "error": "找不到草稿，请重新上传获取评审"}
    try:
        meta = _json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        return {"ok": False, "error": "草稿损坏，请重新上传"}
    if meta.get("student_id") != student_id or meta.get("assignment_id") != assignment_id:
        return {"ok": False, "error": "草稿与当前账号不匹配"}

    safe_name = meta.get("file_name") or "upload.bin"
    src = ddir / safe_name
    if not src.is_file():
        return {"ok": False, "error": "草稿文件缺失，请重新上传"}

    attempt = attempts + 1
    sid = f"SUB-{uuid.uuid4().hex[:12]}"
    rel = Path("storage") / "submissions" / assignment_id / student_id / f"{attempt}_{safe_name}"
    abs_path = ROOT / rel
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, abs_path)

    pre = meta.get("precheck") or {}
    pre["blocking"] = False
    pre["advisory"] = True
    note = pre.get("note_text") or pre.get("summary") or "已提交，待教师终审。"
    pre_json = meta.get("precheck_json") or "{}"
    now = _now()
    # 无论初步意见如何，确认后一律 submitted，意见留给老师
    status = "submitted"
    is_late = 1 if a.get("overdue") else 0
    cols = {r[1] for r in conn.execute("PRAGMA table_info(submission)").fetchall()}
    if "is_late" not in cols:
        conn.execute("ALTER TABLE submission ADD COLUMN is_late INTEGER NOT NULL DEFAULT 0")
        conn.commit()
    conn.execute(
        """INSERT INTO submission
           (submission_id, assignment_id, student_id, attempt, file_name, storage_path,
            file_size, status, precheck_note, precheck_json, is_late, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            sid,
            assignment_id,
            student_id,
            attempt,
            safe_name,
            str(rel).replace("\\", "/"),
            int(meta.get("file_size") or abs_path.stat().st_size),
            status,
            str(note)[:4000],
            pre_json if isinstance(pre_json, str) else _json.dumps(pre_json, ensure_ascii=False),
            is_late,
            now,
            now,
        ),
    )
    conn.commit()
    try:
        shutil.rmtree(ddir, ignore_errors=True)
    except Exception:
        pass
    return {
        "ok": True,
        "precheck_passed": bool(pre.get("passed")),
        "precheck": pre,
        "submission": {
            "submission_id": sid,
            "attempt": attempt,
            "file_name": safe_name,
            "file_size": int(meta.get("file_size") or 0),
            "status": status,
            "status_label": STATUS_LABEL.get(status, status),
            "is_late": bool(is_late),
            "precheck_note": note,
            "created_at": now,
        },
        "assignment": get_assignment_detail(conn, student_id, assignment_id).get("assignment"),
        "message": "已提交给老师。系统/AI 初步评审已同步，由老师终审。",
    }


def submit_assignment(
    conn: sqlite3.Connection,
    student_id: str,
    assignment_id: str,
    *,
    filename: str,
    data: bytes,
) -> dict[str, Any]:
    """兼容旧接口：一步上传=评审草稿（不自动入库）。请前端走 review → confirm。"""
    return review_assignment(
        conn, student_id, assignment_id, filename=filename, data=data
    )


def get_own_submission_file(
    conn: sqlite3.Connection, student_id: str, submission_id: str
) -> dict[str, Any]:
    row = conn.execute(
        """SELECT * FROM submission WHERE submission_id=? AND student_id=?""",
        (submission_id, student_id),
    ).fetchone()
    if not row:
        return {"ok": False, "error": "找不到提交记录"}
    path = ROOT / row["storage_path"]
    if not path.is_file():
        return {"ok": False, "error": "文件不存在"}
    return {
        "ok": True,
        "path": path,
        "file_name": row["file_name"],
        "size": row["file_size"],
    }
