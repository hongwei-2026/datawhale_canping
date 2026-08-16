# -*- coding: utf-8 -*-
"""三端账号、会话与作业相关表（挂在 lab_graph.db，增量 ensure，不 wipe）。"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .db import connect
from .lab_import import DEFAULT_DB

AUTH_DDL = """
-- ========== 三端账号与作业（v0.1）==========
CREATE TABLE IF NOT EXISTS app_user (
  user_id TEXT PRIMARY KEY,
  username TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  salt TEXT NOT NULL,
  display_name TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('accred','teacher','student')),
  email TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_app_user_role ON app_user(role);

CREATE TABLE IF NOT EXISTS auth_session (
  session_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES app_user(user_id) ON DELETE CASCADE,
  token TEXT NOT NULL UNIQUE,
  expires_at TEXT NOT NULL,
  created_at TEXT NOT NULL,
  user_agent TEXT,
  ip TEXT
);
CREATE INDEX IF NOT EXISTS idx_auth_session_token ON auth_session(token);
CREATE INDEX IF NOT EXISTS idx_auth_session_user ON auth_session(user_id);

-- 课程成员（本期可不走分配工作流；预留绑定教师/学生到课）
CREATE TABLE IF NOT EXISTS course_member (
  member_id TEXT PRIMARY KEY,
  course_id TEXT NOT NULL REFERENCES course(course_id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES app_user(user_id) ON DELETE CASCADE,
  member_role TEXT NOT NULL CHECK(member_role IN ('teacher','student','assistant')),
  created_at TEXT NOT NULL,
  UNIQUE(course_id, user_id, member_role)
);
CREATE INDEX IF NOT EXISTS idx_course_member_user ON course_member(user_id);
CREATE INDEX IF NOT EXISTS idx_course_member_course ON course_member(course_id);

-- 教师布置的作业/实验任务（动态）
CREATE TABLE IF NOT EXISTS assignment (
  assignment_id TEXT PRIMARY KEY,
  course_id TEXT NOT NULL REFERENCES course(course_id) ON DELETE CASCADE,
  experiment_id TEXT REFERENCES experiment(experiment_id) ON DELETE SET NULL,
  teacher_id TEXT NOT NULL REFERENCES app_user(user_id),
  title TEXT NOT NULL,
  description TEXT,
  allow_ext TEXT NOT NULL DEFAULT '.pdf,.docx,.txt,.zip',
  max_submissions INTEGER NOT NULL DEFAULT 0,
  max_file_bytes INTEGER NOT NULL DEFAULT 20971520,
  allow_late INTEGER NOT NULL DEFAULT 0,
  due_at TEXT,
  status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('draft','open','closed')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assignment_course ON assignment(course_id);
CREATE INDEX IF NOT EXISTS idx_assignment_teacher ON assignment(teacher_id);

-- 学生提交（未采信前不进认证证据链）
CREATE TABLE IF NOT EXISTS submission (
  submission_id TEXT PRIMARY KEY,
  assignment_id TEXT NOT NULL REFERENCES assignment(assignment_id) ON DELETE CASCADE,
  student_id TEXT NOT NULL REFERENCES app_user(user_id) ON DELETE CASCADE,
  attempt INTEGER NOT NULL DEFAULT 1,
  file_name TEXT NOT NULL,
  storage_path TEXT NOT NULL,
  file_size INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'submitted'
    CHECK(status IN ('submitted','precheck_fail','returned','accepted','rejected')),
  precheck_note TEXT,
  teacher_note TEXT,
  reviewed_by TEXT REFERENCES app_user(user_id),
  reviewed_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_submission_assignment ON submission(assignment_id);
CREATE INDEX IF NOT EXISTS idx_submission_student ON submission(student_id);
CREATE INDEX IF NOT EXISTS idx_submission_status ON submission(status);

-- 教师侧静态材料登记（打包 ZIP 时用；文件落盘 storage/teacher_materials/）
CREATE TABLE IF NOT EXISTS teacher_material (
  material_id TEXT PRIMARY KEY,
  course_id TEXT NOT NULL REFERENCES course(course_id) ON DELETE CASCADE,
  teacher_id TEXT NOT NULL REFERENCES app_user(user_id),
  slot TEXT NOT NULL DEFAULT '03_course',
  file_name TEXT NOT NULL,
  storage_path TEXT NOT NULL,
  note TEXT,
  file_size INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_teacher_material_course ON teacher_material(course_id);

-- 可注册的教师号 / 学号池（未在池中或已占用则不可注册）
CREATE TABLE IF NOT EXISTS org_code_pool (
  code TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('teacher','student')),
  status TEXT NOT NULL DEFAULT 'available' CHECK(status IN ('available','claimed')),
  claimed_user_id TEXT REFERENCES app_user(user_id),
  note TEXT,
  created_at TEXT NOT NULL,
  claimed_at TEXT,
  PRIMARY KEY (code, role)
);
CREATE INDEX IF NOT EXISTS idx_org_code_pool_role_status ON org_code_pool(role, status);
"""

SESSION_DAYS = 14
COOKIE_NAME = "aa_session"
PBKDF2_ROUNDS = 120_000


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _expires(days: int = SESSION_DAYS) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_auth_tables(
    conn: sqlite3.Connection | None = None, db_path: Path | str | None = None
) -> sqlite3.Connection | None:
    """增量建表并种子演示账号。传入 conn 时不关闭；仅传 db_path 时自开自关。"""
    own = conn is None
    if own:
        conn = connect(Path(db_path) if db_path else DEFAULT_DB)
    try:
        conn.executescript(AUTH_DDL)
        conn.commit()
        ensure_org_code_col(conn)
        ensure_desk_cols(conn)
        seed_demo_users(conn)
        seed_org_code_pool(conn)
        backfill_missing_org_codes(conn)
        from .teacher_api import seed_teacher_demo
        from .student_api import seed_student_demo

        seed_teacher_demo(conn)
        seed_student_demo(conn)
    finally:
        if own and conn is not None:
            conn.close()
            return None
    return conn


def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), PBKDF2_ROUNDS
    ).hex()
    return digest, salt


def verify_password(password: str, password_hash: str, salt: str) -> bool:
    digest, _ = hash_password(password, salt)
    return hmac.compare_digest(digest, password_hash)


def ensure_org_code_col(conn: sqlite3.Connection) -> None:
    """教师号 / 学号（按角色语义不同，存同一字段 org_code）。"""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(app_user)").fetchall()}
    if "org_code" not in cols:
        conn.execute("ALTER TABLE app_user ADD COLUMN org_code TEXT")
        conn.commit()


def ensure_desk_cols(conn: sqlite3.Connection) -> None:
    """认证端同一角色的两个抽屉：课程管理 / 材料负责。默认都开。"""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(app_user)").fetchall()}
    changed = False
    if "desk_courses" not in cols:
        conn.execute("ALTER TABLE app_user ADD COLUMN desk_courses INTEGER NOT NULL DEFAULT 1")
        changed = True
    if "desk_materials" not in cols:
        conn.execute("ALTER TABLE app_user ADD COLUMN desk_materials INTEGER NOT NULL DEFAULT 1")
        changed = True
    if changed:
        conn.commit()


def _desk_flag(d: dict[str, Any], key: str) -> bool:
    if key not in d or d.get(key) is None:
        return True
    try:
        return int(d.get(key) or 0) != 0
    except (TypeError, ValueError):
        return bool(d.get(key))


def user_public(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    role = d.get("role") or ""
    org = d.get("org_code")
    out = {
        "user_id": d["user_id"],
        "username": d["username"],
        "display_name": d["display_name"],
        "role": role,
        "email": d.get("email"),
        "status": d.get("status") or "active",
        "created_at": d.get("created_at"),
        "org_code": org,
    }
    if role == "teacher":
        out["teacher_no"] = org
    elif role == "student":
        out["student_no"] = org
    elif role == "accred":
        courses = _desk_flag(d, "desk_courses")
        materials = _desk_flag(d, "desk_materials")
        out["desks"] = {
            "courses": courses,
            "materials": materials,
            "full_office": courses and materials,
        }
    return out


def seed_demo_users(conn: sqlite3.Connection) -> None:
    """内置演示账号（若不存在）。密码均为 demo123。教师/学生各至少 5 个。"""
    demos = [
        ("accred", "认证管理员", "accred"),
        ("teacher", "演示教师1", "teacher"),
        ("teacher2", "演示教师2", "teacher"),
        ("teacher3", "演示教师3", "teacher"),
        ("teacher4", "演示教师4", "teacher"),
        ("teacher5", "演示教师5", "teacher"),
        ("student", "演示学生1", "student"),
        ("student2", "演示学生2", "student"),
        ("student3", "演示学生3", "student"),
        ("student4", "演示学生4", "student"),
        ("student5", "演示学生5", "student"),
    ]
    now = _now()
    for username, display, role in demos:
        exists = conn.execute(
            "SELECT user_id FROM app_user WHERE username=?", (username,)
        ).fetchone()
        if exists:
            continue
        pw_hash, salt = hash_password("demo123")
        conn.execute(
            """INSERT INTO app_user
               (user_id, username, password_hash, salt, display_name, role, status, created_at, updated_at)
               VALUES (?,?,?,?,?,?, 'active', ?, ?)""",
            (f"USR-{uuid.uuid4().hex[:12]}", username, pw_hash, salt, display, role, now, now),
        )
    conn.commit()


DEMO_STUDENT_USERNAMES = ("student", "student2", "student3", "student4", "student5")

# 预置可注册号（演示用；乱填不在池内则拒绝）
SEED_TEACHER_NOS = tuple(f"T2026{i:03d}" for i in range(1, 11))  # T2026001～T2026010
SEED_STUDENT_NOS = tuple(f"S2026{i:03d}" for i in range(1, 21))  # S2026001～S2026020

# 演示账号固定号（与可注册池分开，避免抢号）
DEMO_FIXED_ORG_CODES = {
    ("teacher", "teacher"): "T1000001",
    ("teacher2", "teacher"): "T1000002",
    ("teacher3", "teacher"): "T1000003",
    ("teacher4", "teacher"): "T1000004",
    ("teacher5", "teacher"): "T1000005",
    ("student", "student"): "S1000001",
    ("student2", "student"): "S1000002",
    ("student3", "student"): "S1000003",
    ("student4", "student"): "S1000004",
    ("student5", "student"): "S1000005",
}


def seed_org_code_pool(conn: sqlite3.Connection) -> None:
    """写入教师号/学号白名单；已存在的号不覆盖状态。"""
    now = _now()
    for code in SEED_TEACHER_NOS:
        conn.execute(
            """INSERT OR IGNORE INTO org_code_pool
               (code, role, status, note, created_at)
               VALUES (?, 'teacher', 'available', '演示教师号池', ?)""",
            (code, now),
        )
    for code in SEED_STUDENT_NOS:
        conn.execute(
            """INSERT OR IGNORE INTO org_code_pool
               (code, role, status, note, created_at)
               VALUES (?, 'student', 'available', '演示学号池', ?)""",
            (code, now),
        )
    # 演示固定号也进池（直接占用）
    for (username, role), code in DEMO_FIXED_ORG_CODES.items():
        conn.execute(
            """INSERT OR IGNORE INTO org_code_pool
               (code, role, status, note, created_at)
               VALUES (?, ?, 'available', '演示账号固定号', ?)""",
            (code, role, now),
        )
    # 已有账号占用的号标记为 claimed
    for row in conn.execute(
        """SELECT user_id, role, UPPER(TRIM(org_code)) AS code FROM app_user
           WHERE org_code IS NOT NULL AND TRIM(org_code) != ''
             AND role IN ('teacher','student')"""
    ):
        conn.execute(
            """UPDATE org_code_pool
               SET status='claimed', claimed_user_id=COALESCE(claimed_user_id, ?),
                   claimed_at=COALESCE(claimed_at, ?)
               WHERE code=? AND role=?""",
            (row["user_id"], now, row["code"], row["role"]),
        )
    conn.commit()


def backfill_missing_org_codes(conn: sqlite3.Connection) -> dict[str, Any]:
    """给没有教师号/学号的账号补配号。"""
    ensure_org_code_col(conn)
    seed_org_code_pool(conn)
    now = _now()
    assigned: list[dict[str, str]] = []

    def _claim(uid: str, role: str, code: str, username: str) -> None:
        conn.execute(
            "UPDATE app_user SET org_code=?, updated_at=? WHERE user_id=?",
            (code, now, uid),
        )
        conn.execute(
            """INSERT OR IGNORE INTO org_code_pool
               (code, role, status, note, created_at)
               VALUES (?, ?, 'available', '补配号', ?)""",
            (code, role, now),
        )
        conn.execute(
            """UPDATE org_code_pool
               SET status='claimed', claimed_user_id=?, claimed_at=?
               WHERE code=? AND role=?""",
            (uid, now, code, role),
        )
        assigned.append({"username": username, "role": role, "org_code": code})

    # 1) 演示账号用固定号
    for (username, role), code in DEMO_FIXED_ORG_CODES.items():
        row = conn.execute(
            "SELECT user_id, org_code FROM app_user WHERE username=? AND role=?",
            (username, role),
        ).fetchone()
        if not row:
            continue
        cur = (row["org_code"] or "").strip()
        if cur:
            continue
        # 固定号若已被别人占用，改从池中取
        taken = conn.execute(
            """SELECT user_id FROM app_user
               WHERE org_code=? AND role=? AND user_id!=?""",
            (code, role, row["user_id"]),
        ).fetchone()
        if taken:
            continue
        _claim(row["user_id"], role, code, username)

    # 2) 其余无号账号：从可用池领取
    missing = conn.execute(
        """SELECT user_id, username, role FROM app_user
           WHERE role IN ('teacher','student')
             AND (org_code IS NULL OR TRIM(org_code)='')
           ORDER BY role, username"""
    ).fetchall()
    for row in missing:
        avail = conn.execute(
            """SELECT code FROM org_code_pool
               WHERE role=? AND status='available'
               ORDER BY code LIMIT 1""",
            (row["role"],),
        ).fetchone()
        if not avail:
            # 池空则自动扩号
            prefix = "T2099" if row["role"] == "teacher" else "S2099"
            n = conn.execute(
                """SELECT COUNT(*) c FROM org_code_pool WHERE role=? AND code LIKE ?""",
                (row["role"], f"{prefix}%"),
            ).fetchone()["c"]
            code = f"{prefix}{n + 1:03d}"
            conn.execute(
                """INSERT INTO org_code_pool
                   (code, role, status, note, created_at)
                   VALUES (?, ?, 'available', '自动扩号', ?)""",
                (code, row["role"], now),
            )
        else:
            code = avail["code"]
        _claim(row["user_id"], row["role"], code, row["username"])

    conn.commit()
    return {"ok": True, "assigned": assigned, "count": len(assigned)}


def list_available_org_codes(conn: sqlite3.Connection, role: str | None = None) -> dict[str, Any]:
    """注册页提示：返回尚未占用的号。"""
    seed_org_code_pool(conn)
    role = (role or "").strip().lower()
    if role in {"teacher", "student"}:
        rows = conn.execute(
            """SELECT code, role FROM org_code_pool
               WHERE role=? AND status='available' ORDER BY code""",
            (role,),
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT code, role FROM org_code_pool
               WHERE status='available' ORDER BY role, code"""
        ).fetchall()
    teachers = [r["code"] for r in rows if r["role"] == "teacher"]
    students = [r["code"] for r in rows if r["role"] == "student"]
    return {
        "ok": True,
        "teachers": teachers,
        "students": students,
        "hint": "仅可使用名单内且未被占用的教师号/学号注册；乱填无效。",
    }


def register_user(
    conn: sqlite3.Connection,
    *,
    username: str,
    password: str,
    display_name: str,
    role: str,
    email: str | None = None,
    org_code: str | None = None,
    teacher_no: str | None = None,
    student_no: str | None = None,
) -> dict[str, Any]:
    ensure_org_code_col(conn)
    seed_org_code_pool(conn)
    username = (username or "").strip()
    display_name = (display_name or "").strip() or username
    role = (role or "student").strip().lower()
    if role == "accred":
        return {"ok": False, "error": "认证端账号不可自助注册，请使用演示账号或联系管理员"}
    if role not in {"teacher", "student"}:
        return {"ok": False, "error": "角色须为教师或学生"}
    if not username or len(username) < 2:
        return {"ok": False, "error": "用户名至少 2 个字符"}
    if not password or len(password) < 6:
        return {"ok": False, "error": "密码至少 6 位"}
    code = (org_code or teacher_no or student_no or "").strip().upper()
    label = "教师号" if role == "teacher" else "学号"
    if not code:
        return {"ok": False, "error": f"请填写{label}"}
    pool = conn.execute(
        "SELECT code, status FROM org_code_pool WHERE code=? AND role=?",
        (code, role),
    ).fetchone()
    if not pool:
        return {
            "ok": False,
            "error": f"该{label}不在可注册名单中，请向管理员索取预发号",
        }
    if pool["status"] != "available":
        return {"ok": False, "error": f"该{label}已被注册占用"}
    if conn.execute("SELECT 1 FROM app_user WHERE username=?", (username,)).fetchone():
        return {"ok": False, "error": "用户名已存在"}
    dup = conn.execute(
        "SELECT username FROM app_user WHERE org_code=? AND role=?", (code, role)
    ).fetchone()
    if dup:
        return {"ok": False, "error": f"该{label}已被账号 {dup['username']} 使用"}
    now = _now()
    pw_hash, salt = hash_password(password)
    uid = f"USR-{uuid.uuid4().hex[:12]}"
    conn.execute(
        """INSERT INTO app_user
           (user_id, username, password_hash, salt, display_name, role, email, status, created_at, updated_at, org_code)
           VALUES (?,?,?,?,?,?,?, 'active', ?, ?, ?)""",
        (uid, username, pw_hash, salt, display_name, role, email or None, now, now, code),
    )
    conn.execute(
        """UPDATE org_code_pool
           SET status='claimed', claimed_user_id=?, claimed_at=?
           WHERE code=? AND role=?""",
        (uid, now, code, role),
    )
    conn.commit()
    # 新学生：自动加入有开放作业的课程，便于立刻收到布置
    if role == "student":
        try:
            from .student_api import enroll_student_into_open_assignment_courses

            enroll_student_into_open_assignment_courses(conn, uid)
        except Exception:
            pass
    row = conn.execute("SELECT * FROM app_user WHERE user_id=?", (uid,)).fetchone()
    return {"ok": True, "user": user_public(row)}


def create_session(
    conn: sqlite3.Connection,
    user_id: str,
    *,
    user_agent: str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    token = secrets.token_urlsafe(32)
    sid = f"SES-{uuid.uuid4().hex[:12]}"
    now = _now()
    exp = _expires()
    conn.execute(
        """INSERT INTO auth_session
           (session_id, user_id, token, expires_at, created_at, user_agent, ip)
           VALUES (?,?,?,?,?,?,?)""",
        (sid, user_id, token, exp, now, (user_agent or "")[:240], (ip or "")[:64]),
    )
    conn.commit()
    return {"session_id": sid, "token": token, "expires_at": exp}


def login_user(
    conn: sqlite3.Connection,
    username: str,
    password: str,
    *,
    user_agent: str | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    """登录：支持账号（username）或教师号/学号（org_code）。"""
    ensure_org_code_col(conn)
    login_id = (username or "").strip()
    if not login_id:
        return {"ok": False, "error": "请填写账号或教师号/学号"}
    row = conn.execute(
        "SELECT * FROM app_user WHERE username=? AND status='active'",
        (login_id,),
    ).fetchone()
    if not row:
        # 教师号 / 学号（不区分大小写）
        row = conn.execute(
            """SELECT * FROM app_user
               WHERE UPPER(TRIM(COALESCE(org_code,'')))=? AND status='active'
               LIMIT 1""",
            (login_id.upper(),),
        ).fetchone()
    if not row or not verify_password(password, row["password_hash"], row["salt"]):
        return {"ok": False, "error": "账号/教师号/学号或密码错误"}
    sess = create_session(conn, row["user_id"], user_agent=user_agent, ip=ip)
    return {"ok": True, "user": user_public(row), **sess}


def change_password(
    conn: sqlite3.Connection,
    *,
    login_id: str,
    old_password: str,
    new_password: str,
) -> dict[str, Any]:
    """已导入账号修改密码：账号与教师号/学号不可改，仅校验旧密码后设新密码。"""
    ensure_org_code_col(conn)
    login_id = (login_id or "").strip()
    if not login_id:
        return {"ok": False, "error": "请填写账号或教师号/学号"}
    if not new_password or len(new_password) < 6:
        return {"ok": False, "error": "新密码至少 6 位"}
    if new_password == old_password:
        return {"ok": False, "error": "新密码不能与当前密码相同"}

    row = conn.execute(
        "SELECT * FROM app_user WHERE username=? AND status='active'",
        (login_id,),
    ).fetchone()
    if not row:
        row = conn.execute(
            """SELECT * FROM app_user
               WHERE UPPER(TRIM(COALESCE(org_code,'')))=? AND status='active'
               LIMIT 1""",
            (login_id.upper(),),
        ).fetchone()
    if not row:
        return {"ok": False, "error": "未找到该账号。请确认认证端已导入名单"}
    if row["role"] == "accred":
        return {"ok": False, "error": "认证端演示账号请联系管理员改密"}
    if not verify_password(old_password or "", row["password_hash"], row["salt"]):
        return {"ok": False, "error": "当前密码不正确"}

    now = _now()
    pw_hash, salt = hash_password(new_password)
    conn.execute(
        """UPDATE app_user SET password_hash=?, salt=?, updated_at=?
           WHERE user_id=?""",
        (pw_hash, salt, now, row["user_id"]),
    )
    conn.commit()
    return {
        "ok": True,
        "message": "密码已更新，请使用新密码登录",
        "user": {
            "username": row["username"],
            "display_name": row["display_name"],
            "org_code": (row["org_code"] if "org_code" in row.keys() else "") or "",
            "role": row["role"],
        },
    }


def logout_token(conn: sqlite3.Connection, token: str | None) -> dict[str, Any]:
    if not token:
        return {"ok": True}
    conn.execute("DELETE FROM auth_session WHERE token=?", (token,))
    conn.commit()
    return {"ok": True}


def get_user_by_token(conn: sqlite3.Connection, token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    row = conn.execute(
        """SELECT u.* FROM auth_session s
           JOIN app_user u ON u.user_id = s.user_id
           WHERE s.token=? AND u.status='active'""",
        (token,),
    ).fetchone()
    if not row:
        return None
    # 过期检查
    sess = conn.execute(
        "SELECT expires_at FROM auth_session WHERE token=?", (token,)
    ).fetchone()
    if not sess:
        return None
    try:
        exp = datetime.strptime(sess["expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
        if exp < datetime.now(timezone.utc):
            conn.execute("DELETE FROM auth_session WHERE token=?", (token,))
            conn.commit()
            return None
    except Exception:
        return None
    return user_public(row)


def parse_cookie_header(header: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    if not header:
        return out
    for part in header.split(";"):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def extract_token_from_handler(handler) -> str | None:
    cookies = parse_cookie_header(handler.headers.get("Cookie"))
    tok = cookies.get(COOKIE_NAME)
    if tok:
        return tok
    auth = handler.headers.get("Authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


def set_session_cookie(handler, token: str, expires_at: str) -> None:
    # SimpleHTTP 头须 latin-1；token 为 ascii
    handler.send_header(
        "Set-Cookie",
        f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_DAYS * 86400}",
    )


def clear_session_cookie(handler) -> None:
    handler.send_header(
        "Set-Cookie",
        f"{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0",
    )
