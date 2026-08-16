# -*- coding: utf-8 -*-
"""认证端：学生与老师主数据（列表 + CSV/Excel 导入）。

导入后写入 app_user + org_code_pool（教师号/学号），无需再靠代码扩号生成。
"""

from __future__ import annotations

import csv
import io
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .auth_db import (
    ensure_org_code_col,
    hash_password,
    seed_org_code_pool,
)

DEFAULT_PASSWORD = "demo123"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def list_roster(conn: sqlite3.Connection) -> dict[str, Any]:
    """两张表数据：教师 / 学生。"""
    ensure_org_code_col(conn)
    seed_org_code_pool(conn)

    teachers = conn.execute(
        """SELECT user_id, username, display_name, org_code, status, created_at, updated_at
           FROM app_user WHERE role='teacher'
           ORDER BY org_code, username"""
    ).fetchall()
    students = conn.execute(
        """SELECT user_id, username, display_name, org_code, status, created_at, updated_at
           FROM app_user WHERE role='student'
           ORDER BY org_code, username"""
    ).fetchall()

    # 池中尚未注册的号（已导入待领 / 预留）
    pool_t = conn.execute(
        """SELECT code, status, note, created_at, claimed_at
           FROM org_code_pool WHERE role='teacher' ORDER BY code"""
    ).fetchall()
    pool_s = conn.execute(
        """SELECT code, status, note, created_at, claimed_at
           FROM org_code_pool WHERE role='student' ORDER BY code"""
    ).fetchall()

    def _user_row(r: sqlite3.Row, role: str) -> dict[str, Any]:
        code = (r["org_code"] or "").strip()
        return {
            "user_id": r["user_id"],
            "username": r["username"],
            "display_name": r["display_name"],
            "org_code": code,
            "teacher_no": code if role == "teacher" else "",
            "student_no": code if role == "student" else "",
            "status": r["status"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
            # 密码不明文回传
            "password_hint": "（已设置，导入时可重置）",
        }

    return {
        "ok": True,
        "teachers": [_user_row(r, "teacher") for r in teachers],
        "students": [_user_row(r, "student") for r in students],
        "pool_teachers": [dict(r) for r in pool_t],
        "pool_students": [dict(r) for r in pool_s],
        "import_template": {
            "teacher_headers": ["姓名", "账号", "密码", "教师号"],
            "student_headers": ["姓名", "账号", "密码", "学号"],
            "note": "密码可空，默认 demo123。账号建议用拼音或工号；教师号/学号必填且唯一。",
        },
    }


def _norm_header(h: str) -> str:
    s = (h or "").strip().lower().replace(" ", "")
    aliases = {
        "姓名": "name",
        "名字": "name",
        "名称": "name",
        "display_name": "name",
        "name": "name",
        "账号": "username",
        "用户名": "username",
        "登录名": "username",
        "username": "username",
        "account": "username",
        "密码": "password",
        "口令": "password",
        "password": "password",
        "教师号": "org_code",
        "教工号": "org_code",
        "工号": "org_code",
        "学号": "org_code",
        "org_code": "org_code",
        "teacher_no": "org_code",
        "student_no": "org_code",
        "角色": "role",
        "role": "role",
    }
    return aliases.get(s) or aliases.get((h or "").strip()) or s


def _parse_tabular(filename: str, data: bytes) -> tuple[list[str], list[dict[str, str]]]:
    """返回 (headers_raw, rows as dict keyed by normalized header)."""
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)
        try:
            raw_headers = [str(c).strip() if c is not None else "" for c in next(rows_iter)]
        except StopIteration:
            return [], []
        keys = [_norm_header(h) for h in raw_headers]
        out: list[dict[str, str]] = []
        for row in rows_iter:
            if not row or all(c is None or str(c).strip() == "" for c in row):
                continue
            item: dict[str, str] = {}
            for i, key in enumerate(keys):
                if not key or key.startswith("unnamed"):
                    continue
                val = row[i] if i < len(row) else ""
                item[key] = "" if val is None else str(val).strip()
            if any(item.values()):
                out.append(item)
        return raw_headers, out

    # CSV / TSV
    text = data.decode("utf-8-sig", errors="replace")
    sample = text[:2048]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    try:
        raw_headers = [str(c).strip() for c in next(reader)]
    except StopIteration:
        return [], []
    keys = [_norm_header(h) for h in raw_headers]
    out = []
    for row in reader:
        if not row or all(not str(c).strip() for c in row):
            continue
        item = {}
        for i, key in enumerate(keys):
            if not key:
                continue
            item[key] = str(row[i]).strip() if i < len(row) else ""
        if any(item.values()):
            out.append(item)
    return raw_headers, out


def _safe_username(raw: str, fallback: str) -> str:
    s = re.sub(r"[^\w.\-]+", "", (raw or "").strip())
    if len(s) >= 2:
        return s[:48]
    fb = re.sub(r"[^\w.\-]+", "", (fallback or "user").strip()) or "user"
    return fb[:48]


def _detect_sheet_kind(raw_headers: list[str], filename: str = "") -> str | None:
    """根据表头/文件名判断名单类型：teacher | student | None。"""
    hdr = " ".join(raw_headers or [])
    fn = (filename or "").replace("\\", "/").split("/")[-1].lower()
    has_tea = any(k in hdr for k in ("教师号", "教工号", "工号"))
    has_stu = "学号" in hdr
    # 表头同时出现时：以更具体的「教师号/学号」为准；都有则看文件名
    if has_tea and not has_stu:
        return "teacher"
    if has_stu and not has_tea:
        return "student"
    if has_tea and has_stu:
        if "教师" in fn or "teacher" in fn:
            return "teacher"
        if "学生" in fn or "student" in fn:
            return "student"
        return None
    if "教师" in fn or "teacher" in fn or "tea" in fn:
        return "teacher"
    if "学生" in fn or "student" in fn or "stu" in fn:
        return "student"
    return None


def _code_looks_like(role: str, code: str) -> bool | None:
    """号段前缀粗检：True 像该角色，False 明显像另一角色，None 无法判断。"""
    c = (code or "").strip().upper()
    if not c:
        return None
    if c.startswith("T") and c[1:].replace("-", "").isdigit():
        return role == "teacher"
    if c.startswith("S") and c[1:].replace("-", "").isdigit():
        return role == "student"
    return None


def import_roster_file(
    conn: sqlite3.Connection,
    *,
    filename: str,
    data: bytes,
    role: str | None = None,
    default_password: str = DEFAULT_PASSWORD,
    reset_password_if_exists: bool = False,
) -> dict[str, Any]:
    """从 CSV/Excel 导入教师或学生。

    role: teacher | student | None（从表内「角色」列或文件名推断）
    导错页（学生表导入到教师页 / 反之）会直接拒绝，避免建错角色。
    """
    ensure_org_code_col(conn)
    seed_org_code_pool(conn)
    if not data:
        return {"ok": False, "error": "文件为空"}

    raw_headers, rows = _parse_tabular(filename, data)
    if not rows:
        return {"ok": False, "error": "未解析到数据行，请确认表头含：姓名、账号、密码、教师号/学号"}

    role_hint = (role or "").strip().lower()
    if role_hint not in {"teacher", "student", ""}:
        return {"ok": False, "error": "role 须为 teacher 或 student"}

    sheet_kind = _detect_sheet_kind(raw_headers, filename)
    if role_hint and sheet_kind and role_hint != sheet_kind:
        want = "教师" if role_hint == "teacher" else "学生"
        got = "教师" if sheet_kind == "teacher" else "学生"
        return {
            "ok": False,
            "blocked": True,
            "mismatch": True,
            "error": (
                f"名单类型不匹配：当前在「{want}数据」页，但文件看起来是{got}名单"
                f"（表头/文件名含「{'教师号' if sheet_kind == 'teacher' else '学号'}」）。"
                f"请切换到「{got}数据」再导入，或下载对应模板。"
            ),
        }

    created = 0
    updated = 0
    skipped: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    now = _now()
    pwd_default = (default_password or DEFAULT_PASSWORD).strip() or DEFAULT_PASSWORD

    for idx, row in enumerate(rows, start=2):
        rrole = (row.get("role") or role_hint or "").strip().lower()
        if rrole in {"教师", "老师", "tea", "t"}:
            rrole = "teacher"
        elif rrole in {"学生", "stu", "s"}:
            rrole = "student"
        if not rrole:
            rrole = sheet_kind or ""
        if rrole not in {"teacher", "student"}:
            errors.append({"row": str(idx), "error": "无法判断角色，请在对应的教师/学生页导入"})
            continue

        # 行内角色与当前页不一致
        if role_hint and rrole != role_hint:
            errors.append(
                {
                    "row": str(idx),
                    "error": (
                        f"本行角色为「{'教师' if rrole == 'teacher' else '学生'}」，"
                        f"与当前「{'教师' if role_hint == 'teacher' else '学生'}数据」页不符，已跳过"
                    ),
                }
            )
            continue

        name = (row.get("name") or "").strip()
        code = (row.get("org_code") or "").strip().upper()
        username = _safe_username(row.get("username") or "", code or name)
        password = (row.get("password") or "").strip() or pwd_default
        label = "教师号" if rrole == "teacher" else "学号"

        if not code:
            errors.append({"row": str(idx), "error": f"缺少{label}"})
            continue
        if not re.match(r"^[A-Za-z0-9\-_]{3,32}$", code):
            errors.append({"row": str(idx), "error": f"{label}格式无效：{code}"})
            continue

        look = _code_looks_like(rrole, code)
        if look is False:
            other = "学号(S…)" if rrole == "teacher" else "教师号(T…)"
            errors.append(
                {
                    "row": str(idx),
                    "error": (
                        f"「{code}」更像{other}，不能作为"
                        f"{'教师号' if rrole == 'teacher' else '学号'}导入；请到正确的名单页导入"
                    ),
                }
            )
            continue
        if not name:
            name = username

        # 号已被其他账号占用？
        taken = conn.execute(
            "SELECT user_id, username FROM app_user WHERE org_code=? AND role=?",
            (code, rrole),
        ).fetchone()
        existing_user = conn.execute(
            "SELECT * FROM app_user WHERE username=?", (username,)
        ).fetchone()

        if taken and (not existing_user or taken["user_id"] != existing_user["user_id"]):
            errors.append(
                {
                    "row": str(idx),
                    "error": f"{label} {code} 已被账号 {taken['username']} 占用",
                }
            )
            continue

        # 确保池中有该号
        conn.execute(
            """INSERT OR IGNORE INTO org_code_pool
               (code, role, status, note, created_at)
               VALUES (?, ?, 'available', 'CSV/Excel 导入', ?)""",
            (code, rrole, now),
        )

        if existing_user:
            if existing_user["role"] != rrole:
                errors.append(
                    {
                        "row": str(idx),
                        "error": f"账号 {username} 已存在且角色为 {existing_user['role']}",
                    }
                )
                continue
            # 更新姓名 / 号；可选重置密码
            conn.execute(
                """UPDATE app_user
                   SET display_name=?, org_code=?, updated_at=?
                   WHERE user_id=?""",
                (name, code, now, existing_user["user_id"]),
            )
            if reset_password_if_exists and password:
                pw_hash, salt = hash_password(password)
                conn.execute(
                    """UPDATE app_user SET password_hash=?, salt=?, updated_at=?
                       WHERE user_id=?""",
                    (pw_hash, salt, now, existing_user["user_id"]),
                )
            conn.execute(
                """UPDATE org_code_pool
                   SET status='claimed', claimed_user_id=?, claimed_at=?
                   WHERE code=? AND role=?""",
                (existing_user["user_id"], now, code, rrole),
            )
            updated += 1
            continue

        # 新建账号
        if len(password) < 6:
            errors.append({"row": str(idx), "error": "密码至少 6 位"})
            continue
        pw_hash, salt = hash_password(password)
        uid = f"USR-{uuid.uuid4().hex[:12]}"
        try:
            conn.execute(
                """INSERT INTO app_user
                   (user_id, username, password_hash, salt, display_name, role, email, status,
                    created_at, updated_at, org_code)
                   VALUES (?,?,?,?,?,?,NULL,'active',?,?,?)""",
                (uid, username, pw_hash, salt, name, rrole, now, now, code),
            )
        except sqlite3.IntegrityError as e:
            errors.append({"row": str(idx), "error": f"写入失败：{e}"})
            continue
        conn.execute(
            """UPDATE org_code_pool
               SET status='claimed', claimed_user_id=?, claimed_at=?, note=COALESCE(note,'CSV/Excel 导入')
               WHERE code=? AND role=?""",
            (uid, now, code, rrole),
        )
        if rrole == "student":
            try:
                from .student_api import enroll_student_into_open_assignment_courses

                enroll_student_into_open_assignment_courses(conn, uid)
            except Exception:
                pass
        created += 1

    conn.commit()
    return {
        "ok": True,
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "errors": errors,
        "message": (
            f"导入完成：新建 {created}，更新 {updated}"
            + (f"，错误 {len(errors)} 行" if errors else "")
            + "。账号可立即登录；教师号/学号已写入系统。"
        ),
    }


def download_template_csv(role: str) -> tuple[str, bytes]:
    role = (role or "student").strip().lower()
    if role == "teacher":
        text = "姓名,账号,密码,教师号\n张老师,zhang.t,demo123,T2026101\n"
        name = "教师名单导入模板.csv"
    else:
        text = "姓名,账号,密码,学号\n王同学,wang.s,demo123,S2026101\n"
        name = "学生名单导入模板.csv"
    return name, text.encode("utf-8-sig")
