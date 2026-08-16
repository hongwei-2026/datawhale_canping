# -*- coding: utf-8 -*-
"""认证端同一登录角色上的两个抽屉：课程管理 / 材料负责。"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

from .auth_db import ensure_desk_cols, hash_password, user_public, _now


def has_desk(user: dict[str, Any] | None, desk: str) -> bool:
    if not user or user.get("role") != "accred":
        return False
    desks = user.get("desks") or {}
    if desk == "courses":
        return bool(desks.get("courses", True))
    if desk == "materials":
        return bool(desks.get("materials", True))
    return True


def deny_unless_desk(user: dict[str, Any] | None, desk: str) -> dict[str, Any] | None:
    if not user or user.get("role") != "accred":
        return {"ok": False, "error": "需要认证端登录", "http": 401}
    if not has_desk(user, desk):
        label = "课程管理" if desk == "courses" else "材料负责"
        return {
            "ok": False,
            "error": f"当前账号没有「{label}」抽屉。请办公室负责人在「课程与用户管理 → 认证办权限」开通。",
            "http": 403,
        }
    return None


def _can_admin_desks(user: dict[str, Any] | None) -> bool:
    if not user or user.get("role") != "accred":
        return False
    if (user.get("username") or "") == "accred":
        return True
    return bool((user.get("desks") or {}).get("full_office"))


def list_accred_staff(conn: sqlite3.Connection) -> dict[str, Any]:
    ensure_desk_cols(conn)
    rows = conn.execute(
        """SELECT * FROM app_user WHERE role='accred' ORDER BY username"""
    ).fetchall()
    return {"ok": True, "items": [user_public(r) for r in rows]}


def set_accred_desks(
    conn: sqlite3.Connection,
    *,
    actor: dict[str, Any],
    user_id: str,
    desk_courses: bool,
    desk_materials: bool,
) -> dict[str, Any]:
    ensure_desk_cols(conn)
    if not _can_admin_desks(actor):
        return {"ok": False, "error": "只有两个抽屉都开的办公室负责人，才能改别人的权限"}
    if not desk_courses and not desk_materials:
        return {"ok": False, "error": "至少保留一个抽屉，否则账号进不去任何业务页"}
    row = conn.execute(
        "SELECT * FROM app_user WHERE user_id=? AND role='accred'", (user_id,)
    ).fetchone()
    if not row:
        return {"ok": False, "error": "找不到该认证账号"}
    # 不能撤掉最后一个「两抽屉都开」的人
    if not (desk_courses and desk_materials):
        others = conn.execute(
            """SELECT COUNT(*) c FROM app_user
               WHERE role='accred' AND status='active' AND user_id!=?
                 AND COALESCE(desk_courses,1)=1 AND COALESCE(desk_materials,1)=1""",
            (user_id,),
        ).fetchone()["c"]
        cur = user_public(row)
        if (cur.get("desks") or {}).get("full_office") and others == 0:
            return {"ok": False, "error": "至少保留一名「课程管理 + 材料负责」都开的办公室负责人"}
    conn.execute(
        """UPDATE app_user SET desk_courses=?, desk_materials=?, updated_at=?
           WHERE user_id=?""",
        (1 if desk_courses else 0, 1 if desk_materials else 0, _now(), user_id),
    )
    conn.commit()
    fresh = conn.execute("SELECT * FROM app_user WHERE user_id=?", (user_id,)).fetchone()
    return {"ok": True, "user": user_public(fresh)}


def create_accred_staff(
    conn: sqlite3.Connection,
    *,
    actor: dict[str, Any],
    username: str,
    display_name: str,
    password: str,
    desk_courses: bool = True,
    desk_materials: bool = True,
) -> dict[str, Any]:
    ensure_desk_cols(conn)
    if not _can_admin_desks(actor):
        return {"ok": False, "error": "只有办公室负责人才能新增认证账号"}
    username = (username or "").strip()
    display_name = (display_name or "").strip() or username
    password = (password or "").strip()
    if not username or not password:
        return {"ok": False, "error": "账号和密码不能空"}
    if not desk_courses and not desk_materials:
        return {"ok": False, "error": "至少打开一个抽屉"}
    exists = conn.execute("SELECT 1 FROM app_user WHERE username=?", (username,)).fetchone()
    if exists:
        return {"ok": False, "error": "账号已存在"}
    pw_hash, salt = hash_password(password)
    uid = f"USR-{uuid.uuid4().hex[:12]}"
    now = _now()
    conn.execute(
        """INSERT INTO app_user
           (user_id, username, password_hash, salt, display_name, role, status,
            created_at, updated_at, desk_courses, desk_materials)
           VALUES (?,?,?,?,?,'accred','active',?,?,?,?)""",
        (
            uid,
            username,
            pw_hash,
            salt,
            display_name,
            now,
            now,
            1 if desk_courses else 0,
            1 if desk_materials else 0,
        ),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM app_user WHERE user_id=?", (uid,)).fetchone()
    return {"ok": True, "user": user_public(row)}
