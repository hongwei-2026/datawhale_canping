# -*- coding: utf-8 -*-
"""认证端：新建课程壳 + 分配任课教师（course_member）。"""

from __future__ import annotations

import hashlib
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_course_offering_col(conn: sqlite3.Connection) -> None:
    """课程开课状态：active=进行中，stopped=已结束停开。"""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(course)").fetchall()}
    if "offering_status" not in cols:
        conn.execute(
            "ALTER TABLE course ADD COLUMN offering_status TEXT NOT NULL DEFAULT 'active'"
        )
        conn.commit()


def list_teachers(conn: sqlite3.Connection) -> dict[str, Any]:
    ensure_course_offering_col(conn)
    from .auth_db import ensure_org_code_col

    ensure_org_code_col(conn)
    rows = conn.execute(
        """SELECT user_id, username, display_name, status, org_code
           FROM app_user WHERE role='teacher' ORDER BY username"""
    ).fetchall()
    # 每位教师名下的课（含状态）
    links = conn.execute(
        """SELECT m.user_id, c.course_id, c.name, COALESCE(c.offering_status,'active') AS offering_status
           FROM course_member m
           JOIN course c ON c.course_id=m.course_id
           WHERE m.member_role='teacher'
           ORDER BY c.name"""
    ).fetchall()
    by_t: dict[str, list[dict[str, Any]]] = {}
    for L in links:
        by_t.setdefault(L["user_id"], []).append(
            {
                "course_id": L["course_id"],
                "name": L["name"],
                "offering_status": L["offering_status"] or "active",
            }
        )
    return {
        "ok": True,
        "items": [
            {
                "user_id": r["user_id"],
                "username": r["username"],
                "display_name": r["display_name"],
                "status": r["status"],
                "org_code": r["org_code"] or "",
                "teacher_no": r["org_code"] or "",
                "courses": by_t.get(r["user_id"]) or [],
                "active_course_count": sum(
                    1
                    for c in (by_t.get(r["user_id"]) or [])
                    if (c.get("offering_status") or "active") == "active"
                ),
            }
            for r in rows
        ],
    }


def list_courses_with_teachers(conn: sqlite3.Connection) -> dict[str, Any]:
    ensure_course_offering_col(conn)
    courses = conn.execute(
        """SELECT course_id, name, course_code, semester, course_type, notes,
                  COALESCE(offering_status,'active') AS offering_status
           FROM course
           ORDER BY CASE COALESCE(offering_status,'active') WHEN 'active' THEN 0 ELSE 1 END, name"""
    ).fetchall()
    members = conn.execute(
        """SELECT m.course_id, m.user_id, m.member_role, u.username, u.display_name
           FROM course_member m
           JOIN app_user u ON u.user_id=m.user_id
           WHERE m.member_role='teacher'
           ORDER BY u.username"""
    ).fetchall()
    by_c: dict[str, list[dict[str, Any]]] = {}
    for m in members:
        by_c.setdefault(m["course_id"], []).append(
            {
                "user_id": m["user_id"],
                "username": m["username"],
                "display_name": m["display_name"],
            }
        )
    items = []
    active_n = 0
    stopped_n = 0
    for c in courses:
        teachers = by_c.get(c["course_id"]) or []
        st = c["offering_status"] or "active"
        if st == "active":
            active_n += 1
        else:
            stopped_n += 1
        items.append(
            {
                "course_id": c["course_id"],
                "name": c["name"],
                "course_code": c["course_code"],
                "semester": c["semester"],
                "course_type": c["course_type"],
                "notes": c["notes"],
                "offering_status": st,
                "teachers": teachers,
                "teacher_count": len(teachers),
                "teacher_names": "、".join(
                    (t.get("display_name") or t.get("username") or "") for t in teachers
                ),
            }
        )
    return {
        "ok": True,
        "items": items,
        "count": len(items),
        "active_count": active_n,
        "stopped_count": stopped_n,
    }


def set_course_offering(
    conn: sqlite3.Connection,
    course_id: str,
    *,
    offering_status: str,
    close_assignments: bool = True,
) -> dict[str, Any]:
    """停开 / 重新开课。停开时默认关闭该课开放中的布置。"""
    ensure_course_offering_col(conn)
    st = (offering_status or "").strip().lower()
    if st not in {"active", "stopped"}:
        return {"ok": False, "error": "offering_status 须为 active 或 stopped"}
    course = conn.execute(
        "SELECT course_id, name, COALESCE(offering_status,'active') AS offering_status FROM course WHERE course_id=?",
        (course_id,),
    ).fetchone()
    if not course:
        return {"ok": False, "error": "课程不存在"}

    now = _now()
    conn.execute(
        "UPDATE course SET offering_status=? WHERE course_id=?",
        (st, course_id),
    )
    closed_n = 0
    if st == "stopped" and close_assignments:
        cur = conn.execute(
            """UPDATE assignment SET status='closed', updated_at=?
               WHERE course_id=? AND status IN ('open','draft')""",
            (now, course_id),
        )
        closed_n = cur.rowcount if cur.rowcount is not None else 0
    conn.commit()

    teachers = conn.execute(
        """SELECT u.username, u.display_name FROM course_member m
           JOIN app_user u ON u.user_id=m.user_id
           WHERE m.course_id=? AND m.member_role='teacher'""",
        (course_id,),
    ).fetchall()
    tnames = "、".join((r["display_name"] or r["username"]) for r in teachers) or "（无）"
    if st == "stopped":
        msg = (
            f"已停开「{course['name']}」。任课：{tnames}。"
            f"教师端不再作为进行中课程；"
            + (f"已关闭 {closed_n} 条开放布置。" if closed_n else "无开放布置需关闭。")
        )
    else:
        msg = f"已重新开课「{course['name']}」。任课：{tnames}。教师端可再次布置作业。"
    return {
        "ok": True,
        "course_id": course_id,
        "course_name": course["name"],
        "offering_status": st,
        "closed_assignments": closed_n,
        "message": msg,
    }

def create_course(
    conn: sqlite3.Connection,
    *,
    name: str,
    course_code: str = "",
    year_term: str = "",
    teacher_ids: list[str] | None = None,
    notes: str = "",
) -> dict[str, Any]:
    name = (name or "").strip()
    if not name:
        return {"ok": False, "error": "请填写课程名称"}
    course_id = "CRS-" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:10]
    exists = conn.execute(
        "SELECT course_id, name FROM course WHERE course_id=?", (course_id,)
    ).fetchone()
    if exists:
        return {
            "ok": False,
            "error": f"同名课程已存在：{exists['name']}（{course_id}）。请换名称，或到列表里给已有课分配教师。",
            "course_id": course_id,
        }
    now = _now()
    from .lab_import import PROGRAM_ID
    from .zip_import import _ensure_program

    _ensure_program(conn, PROGRAM_ID)
    ensure_course_offering_col(conn)
    conn.execute(
        """INSERT INTO course(course_id, program_id, course_code, name, course_type,
           credits, semester, source_dir, has_syllabus, notes, offering_status)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (
            course_id,
            PROGRAM_ID,
            (course_code or "").strip() or None,
            name,
            "lab",
            None,
            (year_term or "").strip() or None,
            None,
            0,
            (notes or "").strip()
            or "认证端新建课程壳；待 ZIP 补充材料 / 教师布置作业",
            "active",
        ),
    )
    bound = assign_teachers_to_course(conn, course_id, teacher_ids or [], replace=True)
    if not bound.get("ok"):
        conn.rollback()
        return bound
    conn.commit()
    return {
        "ok": True,
        "course_id": course_id,
        "name": name,
        "teachers": bound.get("teachers") or [],
        "message": (
            f"已新建课程「{name}」并分配 {len(bound.get('teachers') or [])} 名任课教师。"
            "教师端可见本课，可布置作业；材料请 ZIP 补充入库或由教师传送包导入。"
        ),
    }


def assign_teachers_to_course(
    conn: sqlite3.Connection,
    course_id: str,
    teacher_ids: list[str],
    *,
    replace: bool = True,
    commit: bool = False,
) -> dict[str, Any]:
    """把教师绑到 course_member.teacher；拥有布置作业 / 看本课诊断权限。"""
    course = conn.execute(
        "SELECT course_id, name FROM course WHERE course_id=?", (course_id,)
    ).fetchone()
    if not course:
        return {"ok": False, "error": "课程不存在"}

    ids = []
    for tid in teacher_ids or []:
        tid = str(tid or "").strip()
        if tid and tid not in ids:
            ids.append(tid)
    if not ids and replace:
        # 允许清空任课教师
        pass

    for tid in ids:
        u = conn.execute(
            "SELECT user_id, role, status FROM app_user WHERE user_id=?", (tid,)
        ).fetchone()
        if not u or u["role"] != "teacher":
            return {"ok": False, "error": f"无效教师账号：{tid}"}
        if u["status"] != "active":
            return {"ok": False, "error": f"教师账号未启用：{tid}"}

    now = _now()
    if replace:
        conn.execute(
            "DELETE FROM course_member WHERE course_id=? AND member_role='teacher'",
            (course_id,),
        )
    for tid in ids:
        if not replace:
            exists = conn.execute(
                """SELECT 1 FROM course_member
                   WHERE course_id=? AND user_id=? AND member_role='teacher'""",
                (course_id, tid),
            ).fetchone()
            if exists:
                continue
        conn.execute(
            """INSERT OR IGNORE INTO course_member
               (member_id, course_id, user_id, member_role, created_at)
               VALUES (?,?,?,'teacher',?)""",
            (f"MEM-{uuid.uuid4().hex[:12]}", course_id, tid, now),
        )

    rows = conn.execute(
        """SELECT m.user_id, u.username, u.display_name
           FROM course_member m
           JOIN app_user u ON u.user_id=m.user_id
           WHERE m.course_id=? AND m.member_role='teacher'
           ORDER BY u.username""",
        (course_id,),
    ).fetchall()
    teachers = [
        {
            "user_id": r["user_id"],
            "username": r["username"],
            "display_name": r["display_name"],
        }
        for r in rows
    ]
    if commit:
        conn.commit()
    return {
        "ok": True,
        "course_id": course_id,
        "course_name": course["name"],
        "teachers": teachers,
        "message": f"已更新「{course['name']}」任课教师 {len(teachers)} 人。",
    }


def ensure_teachers_on_course(
    conn: sqlite3.Connection,
    course_id: str,
    teacher_ids: list[str] | None,
    *,
    commit: bool = True,
) -> dict[str, Any]:
    """入库后追加绑定（不删已有教师）。teacher_ids 为空则跳过。"""
    ids = [str(x).strip() for x in (teacher_ids or []) if str(x).strip()]
    if not ids:
        return {"ok": True, "skipped": True, "teachers": []}
    return assign_teachers_to_course(
        conn, course_id, ids, replace=False, commit=commit
    )
