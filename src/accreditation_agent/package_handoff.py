# -*- coding: utf-8 -*-
"""教师课程包增强打包 + 传送认证端收件箱。

ZIP 命名：教师账号_课程名_时间戳_accred.zip
包内除静态材料与采信作业外，附带布置设计对照与交接说明，供认证端整理。
"""

from __future__ import annotations

import io
import json
import re
import shutil
import sqlite3
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .db import ROOT
from .zip_package import CHAIN_DIRS, CHAIN_MEANING

ZIPS_DIR = ROOT / "storage" / "teacher_zips"
INBOX_DIR = ROOT / "storage" / "accred_inbox"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def _safe_token(s: str, n: int = 40) -> str:
    t = re.sub(r"[^\w\u4e00-\u9fff\-]+", "_", (s or "").strip(), flags=re.UNICODE)
    t = re.sub(r"_+", "_", t).strip("_") or "item"
    return t[:n]


def _safe_arc(name: str) -> str:
    base = Path(name or "file.bin").name
    base = re.sub(r"[^\w.\u4e00-\u9fff\-]+", "_", base, flags=re.UNICODE)
    return (base or "file.bin")[:160]


def _teacher_row(conn: sqlite3.Connection, teacher_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT user_id, username, display_name, role, org_code FROM app_user WHERE user_id=?",
        (teacher_id,),
    ).fetchone()


def package_download_name(
    *,
    teacher_name: str,
    teacher_no: str,
    course_name: str,
    course_id: str = "",
    stamp: str | None = None,
    teacher_username: str = "",
) -> str:
    """对外下载/传送文件名：名字_教师号_课程_时间.zip"""
    ts = stamp or _stamp()
    name = _safe_token(teacher_name or teacher_username or "教师", 24)
    no = _safe_token(teacher_no or teacher_username or "T0", 16)
    course = _safe_token(course_name or course_id or "课程", 32)
    return f"{name}_{no}_{course}_{ts}.zip"


def collect_assignment_design(
    conn: sqlite3.Connection, course_id: str, teacher_id: str | None = None
) -> list[dict[str, Any]]:
    """课程级布置对照（认证打包用：含同课各教师布置）。teacher_id 仅作兼容保留。"""
    rows = conn.execute(
        """SELECT a.*, e.name AS experiment_name,
                  u.username AS teacher_username, u.display_name AS teacher_name,
                  (SELECT COUNT(*) FROM submission s WHERE s.assignment_id=a.assignment_id) AS submission_count,
                  (SELECT COUNT(*) FROM submission s
                    WHERE s.assignment_id=a.assignment_id AND s.status='accepted') AS accepted_count,
                  (SELECT COUNT(*) FROM submission s
                    WHERE s.assignment_id=a.assignment_id AND s.status='submitted') AS pending_count
           FROM assignment a
           LEFT JOIN experiment e ON e.experiment_id=a.experiment_id
           LEFT JOIN app_user u ON u.user_id=a.teacher_id
           WHERE a.course_id=?
           ORDER BY a.created_at""",
        (course_id,),
    ).fetchall()
    out = []
    for r in rows:
        out.append(
            {
                "assignment_id": r["assignment_id"],
                "title": r["title"],
                "description": r["description"] or "",
                "experiment_id": r["experiment_id"],
                "experiment_name": r["experiment_name"],
                "teacher_id": r["teacher_id"],
                "teacher_username": r["teacher_username"],
                "teacher_name": r["teacher_name"],
                "status": r["status"],
                "due_at": r["due_at"],
                "allow_late": bool(r["allow_late"] if "allow_late" in r.keys() else 0),
                "allow_ext": r["allow_ext"],
                "max_submissions": r["max_submissions"],
                "submission_count": r["submission_count"],
                "accepted_count": r["accepted_count"],
                "pending_count": r["pending_count"],
                "created_at": r["created_at"],
            }
        )
    return out


def _assignment_design_txt(course_name: str, items: list[dict[str, Any]]) -> str:
    lines = [
        f"课程《{course_name}》· 教师布置作业对照说明",
        "用途：认证端对照「实验设计 / 布置要求 / 学生采信证据」是否一致。",
        "说明：含本课全部布置（不限打包教师本人）。",
        "",
    ]
    if not items:
        lines.append("（本课暂无布置）")
        return "\n".join(lines) + "\n"
    for i, a in enumerate(items, 1):
        owner = a.get("teacher_name") or a.get("teacher_username") or a.get("teacher_id") or "—"
        lines.extend(
            [
                f"—— 布置 {i} ——",
                f"标题：{a.get('title')}",
                f"布置教师：{owner}",
                f"关联实验：{a.get('experiment_name') or '（未关联）'}",
                f"状态：{a.get('status')} · 截止：{a.get('due_at') or '无'} · 迟交：{'允许' if a.get('allow_late') else '不允许'}",
                f"提交统计：共 {a.get('submission_count')} · 采信 {a.get('accepted_count')} · 待批 {a.get('pending_count')}",
                "布置说明：",
                (a.get("description") or "（无）").strip() or "（无）",
                "",
            ]
        )
    return "\n".join(lines) + "\n"


def _handoff_txt(
    *,
    course: dict[str, Any],
    teacher: dict[str, Any],
    materials_n: int,
    accepted_n: int,
    assignments: list[dict[str, Any]],
    filename: str,
) -> str:
    return (
        "认证端交接说明（教师端自动生成）\n"
        "================================\n"
        f"包文件名：{filename}\n"
        f"传送时间（UTC）：{_now()}\n"
        f"来源：教师端打包 · 须人工终审后方可入库\n\n"
        "一、课程\n"
        f"- 课程名：{course.get('name')}\n"
        f"- course_id：{course.get('course_id')}\n"
        f"- 课号：{course.get('course_code') or '（无）'}\n"
        f"- 学期：{course.get('semester') or course.get('year_term') or '（无）'}\n"
        f"- 学分：{course.get('credits') if course.get('credits') is not None else '（无）'}\n\n"
        "二、打包教师\n"
        f"- 姓名：{teacher.get('display_name') or teacher.get('username')}\n"
        f"- 登录名：{teacher.get('username')}\n"
        f"- user_id：{teacher.get('user_id')}\n\n"
        "三、包内容摘要\n"
        f"- 静态材料：{materials_n} 份（按能力链目录）\n"
        f"- 采信学生作业：{accepted_n} 份（07_assignments/）\n"
        f"- 布置设计条目：{len(assignments)} 条（见 03_course/布置作业对照说明.txt 与 assignment_design.json）\n\n"
        "四、认证端建议动作\n"
        "1. 在「教师传送包」点「接收并分析」，进入与普通 ZIP 相同的意见→终审流程；\n"
        "2. 对照布置说明检查实验设计是否支撑能力链；\n"
        "3. 采信作业仅作证据样本，终审仍由认证老师决定是否入库。\n"
    )


def build_course_accred_package(
    conn: sqlite3.Connection, teacher_id: str, course_id: str
) -> dict[str, Any]:
    """构建增强课程认证包（字节 + 规范文件名 + 交接元数据）。"""
    course = conn.execute("SELECT * FROM course WHERE course_id=?", (course_id,)).fetchone()
    if not course:
        return {"ok": False, "error": "课程不存在"}
    teacher = _teacher_row(conn, teacher_id)
    if not teacher:
        return {"ok": False, "error": "教师不存在"}

    materials = conn.execute(
        """SELECT * FROM teacher_material
           WHERE course_id=?
           ORDER BY slot, created_at""",
        (course_id,),
    ).fetchall()
    accepted = conn.execute(
        """SELECT s.*, a.title AS assignment_title, a.assignment_id, a.teacher_id AS assignment_teacher_id,
                  u.username AS student_username, u.display_name AS student_name
           FROM submission s
           JOIN assignment a ON a.assignment_id=s.assignment_id
           JOIN app_user u ON u.user_id=s.student_id
           WHERE a.course_id=? AND s.status='accepted'
           ORDER BY s.created_at""",
        (course_id,),
    ).fetchall()
    assignments = collect_assignment_design(conn, course_id, teacher_id)
    experiments = [
        dict(r)
        for r in conn.execute(
            """SELECT experiment_id, code, name, seq, description
               FROM experiment WHERE course_id=? ORDER BY seq, name""",
            (course_id,),
        ).fetchall()
    ]

    stamp = _stamp()
    filename = package_download_name(
        teacher_name=teacher["display_name"] or teacher["username"],
        teacher_no=(teacher["org_code"] if "org_code" in teacher.keys() else "") or teacher["username"],
        course_name=course["name"] or course_id,
        course_id=course_id,
        stamp=stamp,
        teacher_username=teacher["username"],
    )
    teacher_pub = {
        "user_id": teacher["user_id"],
        "username": teacher["username"],
        "display_name": teacher["display_name"] or teacher["username"],
    }
    course_pub = {
        "course_id": course["course_id"],
        "name": course["name"],
        "course_code": course["course_code"] or "",
        "course_type": course["course_type"] or "lab",
        "semester": course["semester"] or "",
        "year_term": course["semester"] or "",
        "credits": course["credits"],
        "program_id": course["program_id"] or "PROG-DEMO-EE",
    }
    meta = {
        **course_pub,
        "outcomes": [],
        "skills": [],
        "packaged_by": teacher_id,
        "packaged_by_username": teacher["username"],
        "packaged_by_name": teacher_pub["display_name"],
        "packaged_at": _now(),
        "source": "teacher_end",
        "package_filename": filename,
        "material_count": len(materials),
        "accepted_submission_count": len(accepted),
        "assignment_design_count": len(assignments),
        "experiment_count": len(experiments),
        "_comment": "教师端生成：静态材料 + 布置设计对照 + 采信作业；须经认证端终审后入库。",
    }
    pack_info = {
        "handoff": True,
        "filename": filename,
        "teacher": teacher_pub,
        "course": course_pub,
        "generated_at": meta["packaged_at"],
        "counts": {
            "materials": len(materials),
            "accepted_submissions": len(accepted),
            "assignments": len(assignments),
            "experiments": len(experiments),
        },
        "checklist_for_accred": [
            "核对课程名与任课教师",
            "阅读 03_course/布置作业对照说明.txt，评估实验设计",
            "核对 07_assignments 采信样本与布置是否匹配",
            "人工终审后决定是否写入认证库",
        ],
    }

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
        zf.writestr("pack_info.json", json.dumps(pack_info, ensure_ascii=False, indent=2))
        zf.writestr(
            "links.json",
            json.dumps({"links": [], "note": "教师端打包默认可空；认证端可补硬映射"}, ensure_ascii=False, indent=2),
        )
        zf.writestr(
            "ACCRED_HANDOFF.txt",
            _handoff_txt(
                course=course_pub,
                teacher=teacher_pub,
                materials_n=len(materials),
                accepted_n=len(accepted),
                assignments=assignments,
                filename=filename,
            ),
        )
        zf.writestr(
            "README.txt",
            (
                "教师端生成的认证课程包\n"
                f"规范文件名：{filename}\n"
                "必读：ACCRED_HANDOFF.txt、03_course/布置作业对照说明.txt\n"
                "目录说明见各子目录 README。\n"
                "仅含本教师登记的静态材料、布置设计与「采信通过」学生提交。\n"
                "认证端人工终审后方可入库。\n"
            ),
        )
        for slot in CHAIN_DIRS:
            zf.writestr(
                f"{slot}/README.txt",
                f"{CHAIN_MEANING.get(slot, slot)}\n可为空。\n",
            )

        zf.writestr(
            "03_course/assignment_design.json",
            json.dumps(
                {"course_id": course_id, "teacher_id": teacher_id, "assignments": assignments},
                ensure_ascii=False,
                indent=2,
            ),
        )
        zf.writestr(
            "03_course/布置作业对照说明.txt",
            _assignment_design_txt(course["name"] or course_id, assignments),
        )
        zf.writestr(
            "04_experiments/experiments_index.json",
            json.dumps({"experiments": experiments}, ensure_ascii=False, indent=2),
        )

        used_names: dict[str, int] = {}
        for m in materials:
            slot = m["slot"] if m["slot"] in CHAIN_DIRS else "03_course"
            src = ROOT / m["storage_path"]
            if not src.is_file():
                continue
            base = _safe_arc(m["file_name"])
            key = f"{slot}/{base}"
            n = used_names.get(key, 0)
            used_names[key] = n + 1
            arc = f"{slot}/{base}" if n == 0 else f"{slot}/{Path(base).stem}_{n}{Path(base).suffix}"
            zf.write(src, arcname=arc)

        for i, s in enumerate(accepted, start=1):
            src = ROOT / s["storage_path"]
            if not src.is_file():
                continue
            base = _safe_arc(s["file_name"])
            arc = f"07_assignments/{i:02d}_{base}"
            zf.write(src, arcname=arc)

        manifest = {
            "materials": [
                {
                    "slot": m["slot"],
                    "file_name": m["file_name"],
                    "material_id": m["material_id"],
                    "note": m["note"] if "note" in m.keys() else "",
                }
                for m in materials
            ],
            "assignments": assignments,
            "accepted_submissions": [
                {
                    "submission_id": s["submission_id"],
                    "file_name": s["file_name"],
                    "assignment_id": s["assignment_id"],
                    "assignment_title": s["assignment_title"],
                    "student_username": s["student_username"],
                    "student_name": s["student_name"],
                    "created_at": s["created_at"],
                }
                for s in accepted
            ],
            "experiments": experiments,
        }
        zf.writestr("pack_manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    blob = buf.getvalue()
    ZIPS_DIR.mkdir(parents=True, exist_ok=True)
    saved = ZIPS_DIR / f"{course_id}_{teacher['username']}_{stamp}.zip"
    saved.write_bytes(blob)
    return {
        "ok": True,
        "filename": filename,
        "bytes": blob,
        "size": len(blob),
        "material_count": len(materials),
        "accepted_count": len(accepted),
        "assignment_count": len(assignments),
        "saved_as": str(saved.relative_to(ROOT)).replace("\\", "/"),
        "pack_info": pack_info,
        "meta": meta,
    }


def transfer_to_accred_inbox(
    conn: sqlite3.Connection, teacher_id: str, course_id: str, *, note: str = ""
) -> dict[str, Any]:
    """打包并放入认证端收件箱，供认证老师接收分析。"""
    built = build_course_accred_package(conn, teacher_id, course_id)
    if not built.get("ok"):
        return built
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    pkg_id = f"PKG-{uuid.uuid4().hex[:12]}"
    dest_dir = INBOX_DIR / pkg_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    # 磁盘固定用 ASCII 名，避免 Windows/云端中文路径丢文件；对外仍用规范中文文件名
    zip_path = dest_dir / "package.zip"
    zip_path.write_bytes(built["bytes"])
    manifest = (built.get("pack_info") or {}).get("counts") or {}
    record = {
        "package_id": pkg_id,
        "status": "pending",
        "created_at": _now(),
        "note": (note or "")[:500],
        "filename": built["filename"],
        "size": built["size"],
        "teacher": built["pack_info"]["teacher"],
        "course": built["pack_info"]["course"],
        "counts": built["pack_info"]["counts"],
        "zip_rel": str(zip_path.relative_to(ROOT)).replace("\\", "/"),
        "zip_storage_name": "package.zip",
        "evidence_summary": {
            "materials": int(manifest.get("materials") or 0),
            "accepted_submissions": int(manifest.get("accepted_submissions") or 0),
            "assignments": int(manifest.get("assignments") or 0),
        },
        "meta": built.get("meta"),
    }
    (dest_dir / "inbox_meta.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {
        "ok": True,
        "package_id": pkg_id,
        "filename": built["filename"],
        "size": built["size"],
        "message": "已传送到认证端收件箱，请认证老师在「课程入库」→「教师传送包」接收。",
        "counts": built["pack_info"]["counts"],
        "course_name": built["pack_info"]["course"]["name"],
        "teacher_name": built["pack_info"]["teacher"]["display_name"],
    }


HANDOFF_STATUS_LABEL = {
    "pending": "已送达 · 待认证端接收",
    "accepted_preview": "已接收 · 终审中",
    "imported": "已终审入库",
    "dismissed": "认证端未采纳",
}


def _handoff_item(rec: dict[str, Any], dirname: str) -> dict[str, Any]:
    st = rec.get("status") or "pending"
    return {
        "package_id": rec.get("package_id") or dirname,
        "status": st,
        "status_label": HANDOFF_STATUS_LABEL.get(st, st),
        "created_at": rec.get("created_at"),
        "updated_at": rec.get("updated_at"),
        "filename": rec.get("filename"),
        "size": rec.get("size"),
        "note": rec.get("note") or "",
        "teacher": rec.get("teacher") or {},
        "course": rec.get("course") or {},
        "counts": rec.get("counts") or {},
    }


def list_teacher_handoffs(
    teacher_id: str,
    course_id: str,
    *,
    teacher_username: str = "",
    course_name: str = "",
) -> dict[str, Any]:
    """教师看自己传到认证端的包（含历史；课号变了仍按课名对上）。"""
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    tid = str(teacher_id or "")
    uname = (teacher_username or "").strip()
    cname = (course_name or "").strip()
    mine: list[dict[str, Any]] = []
    for d in sorted(INBOX_DIR.iterdir(), key=lambda p: p.name, reverse=True):
        if not d.is_dir():
            continue
        meta_path = d / "inbox_meta.json"
        if not meta_path.is_file():
            continue
        try:
            rec = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        teacher = rec.get("teacher") or {}
        rec_tid = str(teacher.get("user_id") or "")
        rec_un = str(teacher.get("username") or "").strip()
        if rec_tid != tid and (not uname or rec_un != uname):
            continue
        item = _handoff_item(rec, d.name)
        course = rec.get("course") or {}
        rec_cid = str(course.get("course_id") or "")
        rec_cn = str(course.get("name") or "").strip()
        item["this_course"] = rec_cid == str(course_id) or (bool(cname) and rec_cn == cname)
        item["course_name"] = rec_cn or rec_cid
        mine.append(item)
    mine.sort(key=lambda x: x.get("created_at") or "", reverse=True)
    current = [x for x in mine if x.get("this_course")]
    others = [x for x in mine if not x.get("this_course")]
    mine = current + others
    latest = (current or others or [None])[0]
    return {
        "ok": True,
        "items": mine,
        "latest": latest,
        "pending_count": sum(1 for x in mine if x.get("status") == "pending"),
        "imported_count": sum(1 for x in mine if x.get("status") == "imported"),
    }


def list_accred_inbox() -> dict[str, Any]:
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    items = []
    for d in sorted(INBOX_DIR.iterdir(), key=lambda p: p.name, reverse=True):
        if not d.is_dir():
            continue
        meta_path = d / "inbox_meta.json"
        if not meta_path.is_file():
            continue
        try:
            rec = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        items.append(_handoff_item(rec, d.name))
    pending = [x for x in items if x.get("status") == "pending"]
    return {"ok": True, "items": items, "pending_count": len(pending)}


def get_inbox_package(package_id: str) -> dict[str, Any]:
    pkg_id = (package_id or "").strip()
    dest_dir = INBOX_DIR / pkg_id
    meta_path = dest_dir / "inbox_meta.json"
    if not meta_path.is_file():
        return {"ok": False, "error": "传送包不存在"}
    try:
        rec = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        return {"ok": False, "error": "传送包元数据损坏"}

    candidates: list[Path] = []
    # 1) 新约定：package.zip
    candidates.append(dest_dir / "package.zip")
    # 2) meta 记录的相对路径
    zip_rel = str(rec.get("zip_rel") or "").strip()
    if zip_rel:
        candidates.append(ROOT / zip_rel)
    # 3) 规范展示名（历史中文文件名）
    fname = str(rec.get("filename") or "").strip()
    if fname:
        candidates.append(dest_dir / fname)
    # 4) 目录内任意 zip
    candidates.extend(sorted(dest_dir.glob("*.zip")))

    zip_path: Path | None = None
    seen: set[str] = set()
    for cand in candidates:
        key = str(cand.resolve()) if cand.exists() else str(cand)
        if key in seen:
            continue
        seen.add(key)
        try:
            if cand.is_file() and zipfile.is_zipfile(cand):
                zip_path = cand
                break
        except OSError:
            continue
    if not zip_path:
        return {
            "ok": False,
            "error": "ZIP 文件缺失或损坏。请让教师端重新「传送给认证端」。",
        }
    # 旧包若还不是 package.zip，补一份稳定副本，方便下次接收
    stable = dest_dir / "package.zip"
    if zip_path.resolve() != stable.resolve():
        try:
            if not stable.is_file():
                shutil.copy2(zip_path, stable)
                zip_path = stable
                rec["zip_rel"] = str(stable.relative_to(ROOT)).replace("\\", "/")
                rec["zip_storage_name"] = "package.zip"
                meta_path.write_text(
                    json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8"
                )
        except OSError:
            pass
    return {
        "ok": True,
        "record": rec,
        "path": zip_path,
        "filename": rec.get("filename") or zip_path.name,
        "bytes": zip_path.read_bytes(),
    }


def mark_inbox_status(package_id: str, status: str) -> dict[str, Any]:
    dest_dir = INBOX_DIR / (package_id or "").strip()
    meta_path = dest_dir / "inbox_meta.json"
    if not meta_path.is_file():
        return {"ok": False, "error": "传送包不存在"}
    rec = json.loads(meta_path.read_text(encoding="utf-8"))
    rec["status"] = status
    rec["updated_at"] = _now()
    meta_path.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "package_id": package_id, "status": status}


def accept_inbox_to_preview(
    package_id: str,
    *,
    mode: str = "supplement",
    use_ai: bool = False,
) -> dict[str, Any]:
    """认证端接收：把传送包送入现有 ZIP 预览/终审流水线。

    默认先走规则分类（use_ai=False），避免接收按钮因大模型超时/失败而整单失败。
    """
    from .import_session import get_pending_import, preview_course_zip

    info = get_inbox_package(package_id)
    if not info.get("ok"):
        return info
    pending = get_pending_import()
    if pending.get("pending"):
        return {
            "ok": False,
            "blocked": True,
            "pending": True,
            "session_id": pending.get("session_id"),
            "course_name": pending.get("course_name"),
            "error": (
                f"有课程「{pending.get('course_name') or '未命名'}」尚未完成人工终审，"
                "不能接收新的教师传送包。请先完成终审入库，或在入库页点「放弃本次」后再接收。"
            ),
        }
    rec = info["record"]
    course = rec.get("course") or {}
    course_id = course.get("course_id")
    course_name = course.get("name")
    teacher = rec.get("teacher") or {}
    teacher_id = teacher.get("user_id")
    # 已有课 → 补充；否则新建
    if mode not in {"create", "replace", "supplement"}:
        mode = "supplement" if course_id else "create"
    if mode == "supplement" and not course_id:
        mode = "create"
    # 目标课不存在时，改为新建，避免「补充失败」死路
    if mode in {"supplement", "replace"} and course_id:
        try:
            from .db import DEFAULT_DB, connect

            conn = connect(DEFAULT_DB)
            row = conn.execute(
                "SELECT course_id FROM course WHERE course_id=?", (course_id,)
            ).fetchone()
            conn.close()
            if not row:
                mode = "create"
        except Exception:
            pass
    try:
        result = preview_course_zip(
            info["path"],
            mode=mode,
            use_ai=bool(use_ai),
            course_id_override=course_id if mode != "create" else None,
            course_name_override=course_name if mode == "create" else None,
            year_term_override=course.get("semester") or course.get("year_term") or None,
            teacher_ids=[teacher_id] if teacher_id else None,
        )
    except Exception as e:
        return {
            "ok": False,
            "error": f"接收分析失败：{e}。可先关闭 AI 重试，或让教师端重新传送。",
        }
    if result.get("ok"):
        mark_inbox_status(package_id, "accepted_preview")
        result["inbox_package_id"] = package_id
        result["handoff_filename"] = info["filename"]
        result["message"] = (
            result.get("message")
            or f"已接收教师传送包「{info['filename']}」，请继续系统意见与人工终审。"
        )
        sid = result.get("session_id")
        if sid:
            preview_path = ROOT / "storage" / "import_sessions" / sid / "preview.json"
            if preview_path.is_file():
                try:
                    payload = json.loads(preview_path.read_text(encoding="utf-8"))
                    payload["inbox_package_id"] = package_id
                    payload["handoff_filename"] = info["filename"]
                    payload["handoff_teacher"] = teacher
                    preview_path.write_text(
                        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                except Exception:
                    pass
    return result


def delete_inbox_package(package_id: str) -> dict[str, Any]:
    dest_dir = INBOX_DIR / (package_id or "").strip()
    if not dest_dir.exists():
        return {"ok": False, "error": "不存在"}
    shutil.rmtree(dest_dir, ignore_errors=True)
    return {"ok": True}
