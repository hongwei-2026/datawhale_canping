# -*- coding: utf-8 -*-
"""专家组佐证包：人员职责 + 学生提交 + 教师批改 + 认证端接收/入库 + 分数变化。"""

from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .db import ROOT
from .import_session import SESSION_ROOT
from .package_handoff import INBOX_DIR

MAX_MATERIAL_BYTES = 40 * 1024 * 1024


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe(s: str, n: int = 40) -> str:
    t = "".join(ch if ch.isalnum() or ch in "-_." or "\u4e00" <= ch <= "\u9fff" else "_" for ch in (s or ""))
    return (t.strip("_") or "course")[:n]


def _q(conn, sql: str, args: tuple = ()) -> list[Any]:
    try:
        return conn.execute(sql, args).fetchall()
    except Exception:
        return []


def _people(conn, course_id: str) -> dict[str, Any]:
    teachers = [
        {
            "user_id": r["user_id"],
            "username": r["username"],
            "display_name": r["display_name"] or r["username"],
            "org_code": r["org_code"],
            "duty": "本课材料与条款佐证的教学侧负责人：布置、批改、打包交认证端",
        }
        for r in _q(
            conn,
            """SELECT u.user_id, u.username, u.display_name, u.org_code
               FROM course_member m JOIN app_user u ON u.user_id=m.user_id
               WHERE m.course_id=? AND m.member_role='teacher'
               ORDER BY u.display_name""",
            (course_id,),
        )
    ]
    assistants = [
        {
            "user_id": r["user_id"],
            "username": r["username"],
            "display_name": r["display_name"] or r["username"],
        }
        for r in _q(
            conn,
            """SELECT u.user_id, u.username, u.display_name
               FROM course_member m JOIN app_user u ON u.user_id=m.user_id
               WHERE m.course_id=? AND m.member_role='assistant'""",
            (course_id,),
        )
    ]
    students_n = _q(
        conn,
        "SELECT COUNT(*) AS c FROM course_member WHERE course_id=? AND member_role='student'",
        (course_id,),
    )
    return {
        "teachers": teachers,
        "assistants": assistants,
        "student_count": int(students_n[0]["c"]) if students_n else 0,
        "accred_duty": "认证端是材料负责人：接收传送包、人工终审入库、把达成分数回写教师端",
        "clause_owner_rule": "本课支撑条款的日常佐证由任课教师负责；入库拍板与专家交卷由认证端负责",
        "ownership_headline": "过程证据跟产生它的师生走；认证端只负责收包、终审和交专家，不改变教学侧归属。",
        "ownership_rules": [
            {
                "kind": "student_work",
                "title": "学生作业",
                "owner": "学生 + 布置/批改的那位老师",
                "note": "采信通过后才进课程证据包；传送人不是作业的新主人。",
            },
            {
                "kind": "teacher_material",
                "title": "老师上传的大纲/指导书等",
                "owner": "上传并传送的那位老师",
                "note": "静态教学材料挂在该老师名下。",
            },
            {
                "kind": "accred_gate",
                "title": "认证端终审 / 直接上传 ZIP",
                "owner": "本课任课老师仍是日常负责人；操作人记为认证端",
                "note": "「谁写的」只记这一步谁点的，不等于整份材料改姓。",
            },
        ],
    }


def _submissions(conn, course_id: str) -> list[dict[str, Any]]:
    rows = _q(
        conn,
        """SELECT s.submission_id, s.file_name, s.status, s.attempt, s.file_size,
                  s.created_at AS submitted_at, s.reviewed_at, s.teacher_note, s.precheck_note,
                  a.assignment_id, a.title AS assignment_title, a.experiment_id,
                  stu.username AS student_username, stu.display_name AS student_name, stu.org_code AS student_no,
                  tea.username AS reviewer_username, tea.display_name AS reviewer_name,
                  owner.display_name AS assign_teacher
           FROM submission s
           JOIN assignment a ON a.assignment_id=s.assignment_id
           JOIN app_user stu ON stu.user_id=s.student_id
           LEFT JOIN app_user tea ON tea.user_id=s.reviewed_by
           LEFT JOIN app_user owner ON owner.user_id=a.teacher_id
           WHERE a.course_id=?
           ORDER BY s.created_at""",
        (course_id,),
    )
    return [
        {
            "submission_id": r["submission_id"],
            "student": r["student_name"] or r["student_username"],
            "student_no": r["student_no"] or r["student_username"],
            "assignment": r["assignment_title"],
            "file_name": r["file_name"],
            "status": r["status"],
            "attempt": r["attempt"],
            "submitted_at": r["submitted_at"],
            "reviewed_at": r["reviewed_at"],
            "reviewer": r["reviewer_name"] or r["reviewer_username"],
            "assign_teacher": r["assign_teacher"],
            "teacher_note": r["teacher_note"] or "",
            "precheck_note": r["precheck_note"] or "",
        }
        for r in rows
    ]


def _teacher_uploads(conn, course_id: str) -> list[dict[str, Any]]:
    rows = _q(
        conn,
        """SELECT t.material_id, t.file_name, t.slot, t.note, t.file_size, t.created_at,
                  u.display_name, u.username
           FROM teacher_material t
           LEFT JOIN app_user u ON u.user_id=t.teacher_id
           WHERE t.course_id=?
           ORDER BY t.created_at""",
        (course_id,),
    )
    return [
        {
            "file_name": r["file_name"],
            "slot": r["slot"],
            "note": r["note"] or "",
            "teacher": r["display_name"] or r["username"],
            "created_at": r["created_at"],
            "size": r["file_size"],
        }
        for r in rows
    ]


def _evidence_from_imports(imports: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """从已终审入库会话还原「进入认证证据」的文件。

    不直读教师端 submission / teacher_material 表——那些只在教学侧，
    未传送、未终审前不应出现在认证端溯源。
    """
    submissions: list[dict[str, Any]] = []
    uploads: list[dict[str, Any]] = []
    skip_names = {
        "readme.txt",
        "meta.json",
        "pack_info.json",
        "links.json",
        "pack_manifest.json",
        "accred_handoff.txt",
        "assignment_design.json",
        "experiments_index.json",
        "布置作业对照说明.txt",
    }
    for im in imports:
        who = im.get("committed_by") or {}
        actor = who.get("display_name") or who.get("username") or "认证端"
        committed_at = im.get("committed_at") or im.get("created_at") or ""
        for f in im.get("files") or []:
            if str(f.get("decision") or "") != "accept":
                continue
            path = str(f.get("path") or "").replace("\\", "/")
            name = str(f.get("name") or Path(path).name or "").strip()
            if not name or name.lower() in skip_names:
                continue
            slot = str(f.get("human_slot") or f.get("system_slot") or "")
            row_at = f.get("decided_at") or committed_at
            if "07_assignments" in path or slot == "07_assignments":
                submissions.append(
                    {
                        "submission_id": None,
                        "student": "（来自教师传送包·采信作业）",
                        "student_no": "—",
                        "assignment": "采信作业入库",
                        "file_name": name,
                        "status": "imported",
                        "attempt": None,
                        "submitted_at": row_at,
                        "reviewed_at": row_at,
                        "reviewer": actor,
                        "assign_teacher": actor,
                        "teacher_note": "经认证端终审入库",
                        "precheck_note": "",
                        "source": "accred_import",
                        "session_id": im.get("session_id"),
                    }
                )
            else:
                uploads.append(
                    {
                        "file_name": name,
                        "slot": slot or "uncategorized",
                        "note": "经认证端终审入库",
                        "teacher": actor,
                        "created_at": row_at,
                        "size": None,
                        "source": "accred_import",
                        "session_id": im.get("session_id"),
                    }
                )
    return submissions, uploads


def _inbox_records(course_id: str) -> list[dict[str, Any]]:
    if not INBOX_DIR.is_dir():
        return []
    out = []
    for d in sorted(INBOX_DIR.iterdir()):
        meta = d / "inbox_meta.json"
        if not meta.is_file():
            continue
        try:
            rec = json.loads(meta.read_text(encoding="utf-8"))
        except Exception:
            continue
        course = rec.get("course") or {}
        if str(course.get("course_id") or "") != str(course_id):
            continue
        teacher = rec.get("teacher") or {}
        out.append(
            {
                "package_id": rec.get("package_id") or d.name,
                "status": rec.get("status"),
                "created_at": rec.get("created_at"),
                "updated_at": rec.get("updated_at"),
                "filename": rec.get("filename"),
                "size": rec.get("size"),
                "teacher": teacher.get("display_name") or teacher.get("username"),
                "note": rec.get("note") or "",
                "counts": rec.get("counts") or {},
            }
        )
    return out


def _default_accred_who(*, historic: bool = False) -> dict[str, Any]:
    return {
        "user_id": None,
        "username": "accred",
        "display_name": "认证端" + ("（历史未记名）" if historic else ""),
        "role": "accred",
    }


def _who_label(who: Any) -> str:
    if isinstance(who, dict):
        return str(who.get("display_name") or who.get("username") or "").strip()
    return str(who or "").strip()


def _normalize_file_decision(
    f: dict[str, Any],
    *,
    session_who: dict[str, Any] | None,
    decided_at_fallback: str | None,
) -> dict[str, Any]:
    """统一终审行：补全历史会话缺失的理由与操作人。"""
    sug = str(f.get("suggest") or "").strip()
    decision = str(f.get("decision") or "").strip()
    conflict = (decision == "accept" and sug in {"reject", "skip"}) or (
        decision == "reject" and sug == "accept"
    )
    reason_kind = str(f.get("reason_kind") or ("override" if conflict else "follow")).strip()
    raw_reason = str(f.get("override_reason") or f.get("reason") or "").strip()
    if raw_reason:
        reason = raw_reason
    elif reason_kind == "override":
        reason = "（历史记录未写覆盖理由）"
    elif decision == "accept":
        reason = "按系统建议入库"
    elif decision == "reject":
        reason = "按系统建议不入库"
    else:
        reason = "—"

    who = f.get("decided_by") or session_who
    historic = False
    if not isinstance(who, dict) or not _who_label(who):
        who = _default_accred_who(historic=True)
        historic = True
    else:
        who = {
            "user_id": who.get("user_id"),
            "username": who.get("username"),
            "display_name": who.get("display_name") or who.get("username") or "认证端",
            "role": who.get("role") or "accred",
        }

    return {
        "path": f.get("path"),
        "name": f.get("name"),
        "suggest": sug,
        "decision": decision,
        "reason_kind": reason_kind,
        "reason": reason,
        "override_reason": reason,
        "human_slot": f.get("human_slot"),
        "decided_by": who,
        "decided_at": f.get("decided_at") or decided_at_fallback,
        "historic_gap": historic or not raw_reason,
    }


def _import_traces(course_id: str) -> list[dict[str, Any]]:
    if not SESSION_ROOT.is_dir():
        return []
    out = []
    for d in sorted(SESSION_ROOT.iterdir()):
        if not d.is_dir():
            continue
        preview_p = d / "preview.json"
        if not preview_p.is_file():
            continue
        try:
            preview = json.loads(preview_p.read_text(encoding="utf-8"))
        except Exception:
            continue
        meta = preview.get("meta") or {}
        cid = str(preview.get("course_id_override") or meta.get("course_id") or "")
        if cid != str(course_id):
            continue
        commit = {}
        for name in ("commit_trace.json", "commit_result.json"):
            p = d / name
            if p.is_file():
                try:
                    commit = json.loads(p.read_text(encoding="utf-8"))
                    break
                except Exception:
                    continue
        # 已提交会话才进溯源；未终审的预览不展示空表
        committed_at = preview.get("human_committed_at") or commit.get("committed_at")
        if not committed_at and (commit.get("phase") or preview.get("phase")) != "committed":
            continue
        files = preview.get("files") or []
        who = commit.get("committed_by") or preview.get("committed_by")
        if not isinstance(who, dict) or not _who_label(who):
            who = _default_accred_who(historic=True)
        else:
            who = {
                "user_id": who.get("user_id"),
                "username": who.get("username"),
                "display_name": who.get("display_name") or who.get("username") or "认证端",
                "role": who.get("role") or "accred",
            }
        decided_at_fallback = committed_at or preview.get("human_committed_at")
        file_decisions: list[dict[str, Any]] = []
        dirty = False
        for f in files:
            if not f.get("decision"):
                continue
            norm = _normalize_file_decision(
                f, session_who=who, decided_at_fallback=decided_at_fallback
            )
            file_decisions.append(norm)
            # 把补全写回会话，专家 ZIP / 下次打开都能看见名字与理由
            if not f.get("override_reason"):
                f["override_reason"] = norm["reason"]
                dirty = True
            if not f.get("reason_kind"):
                f["reason_kind"] = norm["reason_kind"]
                dirty = True
            if not f.get("decided_by"):
                f["decided_by"] = norm["decided_by"]
                dirty = True
            if not f.get("decided_at") and norm.get("decided_at"):
                f["decided_at"] = norm["decided_at"]
                dirty = True
        if not preview.get("committed_by"):
            preview["committed_by"] = who
            dirty = True
        if dirty:
            try:
                preview_p.write_text(
                    json.dumps(preview, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except Exception:
                pass
        overrides = [x for x in file_decisions if x.get("reason_kind") == "override"]
        out.append(
            {
                "session_id": preview.get("session_id") or d.name,
                "mode": preview.get("mode"),
                "created_at": preview.get("created_at"),
                "committed_at": committed_at,
                "committed_by": who,
                "inbox_package_id": preview.get("inbox_package_id") or commit.get("inbox_package_id"),
                "phase": commit.get("phase") or preview.get("phase") or "committed",
                "accepted": (commit.get("human_review") or {}).get("summary", {}).get("accepted")
                or sum(1 for f in files if f.get("decision") == "accept"),
                "rejected": (commit.get("human_review") or {}).get("summary", {}).get("rejected")
                or sum(1 for f in files if f.get("decision") and f.get("decision") != "accept"),
                "overrides": overrides,
                "files": file_decisions,
            }
        )
    return out


def _score_history(course_id: str) -> dict[str, Any]:
    from .analyze_history import list_snapshots, load_latest_diff

    snaps = list_snapshots(course_id, limit=20)
    diff = load_latest_diff(course_id) or {}
    deltas = []
    for row in diff.get("clause_deltas") or []:
        deltas.append(
            {
                "clause_id": row.get("clause_id"),
                "title": row.get("title"),
                "before": row.get("before"),
                "after": row.get("after"),
                "delta": row.get("delta"),
                "direction": row.get("direction"),
                "why": row.get("why"),
                "related_files": row.get("related_files") or [],
            }
        )
    return {
        "snapshots": snaps,
        "latest_index_before": (diff.get("attainment") or {}).get("before"),
        "latest_index_after": (diff.get("attainment") or {}).get("after"),
        "clause_deltas": deltas,
        "headline": diff.get("summary") or "",
    }


def _md_people(people: dict[str, Any], course: dict[str, Any]) -> str:
    lines = [
        f"# 人员与条款职责 · {course.get('name') or course.get('course_id')}",
        "",
        f"- 课程编号：`{course.get('course_id')}`",
        f"- 学期：{course.get('year_term') or '—'}",
        f"- 职责口径：{people.get('clause_owner_rule')}",
        f"- 认证端：{people.get('accred_duty')}",
        f"- 归属口径：{people.get('ownership_headline')}",
        "",
        "## 材料归属（教学侧）",
        "",
    ]
    rules = people.get("ownership_rules") or []
    if rules:
        lines.append("| 材料 | 归属 | 说明 |")
        lines.append("|---|---|---|")
        for r in rules:
            lines.append(
                f"| {r.get('title') or ''} | {r.get('owner') or ''} | {r.get('note') or ''} |"
            )
        lines.append("")
    lines += [
        "## 任课教师（教学侧负责人）",
        "",
    ]
    if not people.get("teachers"):
        lines.append("（尚未分配教师。认证端仍可入库，但专家包会标明「条款日常负责人空缺」。）")
    else:
        lines.append("| 姓名 | 账号 / 教师号 | 职责 |")
        lines.append("|---|---|---|")
        for t in people["teachers"]:
            lines.append(
                f"| {t['display_name']} | {t['username']} / {t.get('org_code') or '—'} | {t['duty']} |"
            )
    lines += ["", f"在课学生人数：{people.get('student_count') or 0}", ""]
    return "\n".join(lines)


def _md_trace(
    submissions: list[dict[str, Any]],
    uploads: list[dict[str, Any]],
    inbox: list[dict[str, Any]],
    imports: list[dict[str, Any]],
    scores: dict[str, Any],
) -> str:
    lines = ["# 溯源记录", "", "## 1. 已进入认证证据的学生作业（终审入库）", ""]
    if not submissions:
        lines.append("尚无终审入库的学生作业。教师端作业在传送并终审前不会出现在认证端溯源。")
    else:
        lines.append("| 说明 | 文件 | 状态 | 入库时间 | 终审人 |")
        lines.append("|---|---|---|---|---|")
        for s in submissions:
            lines.append(
                f"| {s.get('assignment') or '采信作业'} | {s['file_name']} | "
                f"{s['status']} | {s['submitted_at'] or '—'} | {s.get('reviewer') or '—'} |"
            )
    lines += ["", "## 2. 已进入认证证据的教学材料（终审入库）", ""]
    if not uploads:
        lines.append("尚无终审入库的教学材料。教师端上传未传送/未终审前不出现在此。")
    else:
        lines.append("| 操作人 | 文件 | 槽位 | 时间 |")
        lines.append("|---|---|---|---|")
        for u in uploads:
            lines.append(f"| {u['teacher']} | {u['file_name']} | {u['slot']} | {u['created_at']} |")
    lines += ["", "## 3. 认证端接收传送包", ""]
    if not inbox:
        lines.append("无教师传送包记录（可能是认证端直接上传 ZIP）。")
    else:
        lines.append("| 包号 | 教师 | 文件 | 状态 | 送达 | 更新 |")
        lines.append("|---|---|---|---|---|---|")
        for i in inbox:
            lines.append(
                f"| {i['package_id']} | {i['teacher'] or '—'} | {i['filename']} | {i['status']} | "
                f"{i['created_at']} | {i.get('updated_at') or '—'} |"
            )
    lines += ["", "## 4. 认证端入库终审", ""]
    if not imports:
        lines.append("无入库会话留痕。")
    else:
        for it in imports:
            by = it.get("committed_by") or {}
            who = by.get("display_name") or by.get("username") or "认证端"
            lines.append(
                f"- 会话 `{it['session_id']}` · 方式 {it.get('mode')} · "
                f"采纳 {it.get('accepted')} / 拒绝 {it.get('rejected')} · "
                f"终审人 {who} · {it.get('committed_at') or it.get('created_at')}"
            )
            if it.get("inbox_package_id"):
                lines.append(f"  - 来自传送包 `{it['inbox_package_id']}`")
            for ov in it.get("overrides") or []:
                ov_who = _who_label(ov.get("decided_by")) or who
                lines.append(
                    f"  - 覆盖建议：{ov.get('name')} 建议={ov.get('suggest')} → 决定={ov.get('decision')}；"
                    f"理由：{ov.get('reason') or ov.get('override_reason') or '（未写）'}；"
                    f"终审人：{ov_who}"
                )
    lines += ["", "## 5. 导入前后分数变化", ""]
    deltas = scores.get("clause_deltas") or []
    if not deltas:
        lines.append("尚无导入前后快照对比。入库成功后会写入 analyze_history。")
    else:
        if scores.get("headline"):
            lines.append(str(scores["headline"]))
            lines.append("")
        lines.append("| 条款 | 导入前 | 导入后 | 变化 | 说明 |")
        lines.append("|---|---|---|---|---|")
        for d in deltas:
            lines.append(
                f"| {d.get('clause_id')} {d.get('title') or ''} | {d.get('before')} | {d.get('after')} | "
                f"{d.get('delta')} ({d.get('direction')}) | {d.get('why') or ''} |"
            )
    lines.append("")
    return "\n".join(lines)


def _timeline(
    submissions: list[dict[str, Any]],
    uploads: list[dict[str, Any]],
    inbox: list[dict[str, Any]],
    imports: list[dict[str, Any]],
    scores: dict[str, Any],
) -> list[dict[str, Any]]:
    """认证链时间线：传送 → 接收 → 终审入库 → 分数。

    不把教师端未入库的提交/上传画进来（即使同库同 course_id）。
    """
    items: list[dict[str, Any]] = []
    # 仅展示已入库证据摘要（来自终审），不再展开教学侧提交流水
    for s in submissions:
        items.append(
            {
                "at": s.get("submitted_at") or "",
                "kind": "student_submit",
                "title": "学生作业入库",
                "actor": s.get("reviewer") or "认证端",
                "detail": f"{s.get('file_name')} · 经终审进入认证证据",
            }
        )
    for u in uploads:
        items.append(
            {
                "at": u.get("created_at") or "",
                "kind": "teacher_upload",
                "title": "教学材料入库",
                "actor": u.get("teacher") or "认证端",
                "detail": f"{u.get('file_name')} · {u.get('slot')} · 经终审进入认证证据",
            }
        )
    for i in inbox:
        items.append(
            {
                "at": i.get("created_at") or "",
                "kind": "teacher_handoff",
                "title": "教师传送认证端",
                "actor": i.get("teacher"),
                "detail": f"{i.get('filename')} · {i.get('status')}",
            }
        )
        if i.get("updated_at") and i.get("status") not in {None, "pending"}:
            items.append(
                {
                    "at": i.get("updated_at") or "",
                    "kind": "accred_receive",
                    "title": "认证端接收/入库",
                    "actor": "认证端",
                    "detail": f"{i.get('package_id')} · {i.get('status')}",
                }
            )
    for im in imports:
        who = im.get("committed_by") or {}
        actor = who.get("display_name") or who.get("username") or "认证端"
        items.append(
            {
                "at": im.get("committed_at") or im.get("created_at") or "",
                "kind": "accred_commit",
                "title": "认证端终审入库",
                "actor": actor,
                "detail": f"采纳 {im.get('accepted')} / 拒绝 {im.get('rejected')} · 会话 {im.get('session_id')}",
                "files": im.get("files") or [],
            }
        )
    att = scores.get("latest_index_before"), scores.get("latest_index_after")
    if scores.get("clause_deltas"):
        items.append(
            {
                "at": "",
                "kind": "score_change",
                "title": "导入前后分数",
                "actor": "系统计算",
                "detail": scores.get("headline")
                or f"达成指数 {att[0] if att[0] is not None else '—'} → {att[1] if att[1] is not None else '—'}",
                "clause_deltas": scores.get("clause_deltas"),
            }
        )
    items.sort(key=lambda x: x.get("at") or "9999")
    return items


def course_provenance(conn, course_id: str) -> dict[str, Any]:
    """溯源页用的结构化记录（不打 ZIP）。

    口径：只展示已进入认证链路的证据（传送包 / 终审入库 / 分数变化）。
    教师端作业与未传送材料不同库表可见，也不应出现在认证端溯源。
    """
    course = conn.execute("SELECT * FROM course WHERE course_id=?", (course_id,)).fetchone()
    if not course:
        return {"ok": False, "error": "课程不存在"}
    course_d = dict(course)
    people = _people(conn, course_id)
    inbox = _inbox_records(course_id)
    imports = _import_traces(course_id)
    submissions, uploads = _evidence_from_imports(imports)
    scores = _score_history(course_id)
    return {
        "ok": True,
        "exported_at": _now(),
        "scope_note": (
            "本页只展示已进入认证链路的记录：教师传送、认证端接收、终审入库、分数变化。"
            "教师端未传送或未终审的作业/材料不会出现在此。"
        ),
        "course": {
            "course_id": course_d.get("course_id"),
            "name": course_d.get("name"),
            "year_term": course_d.get("year_term") or course_d.get("semester"),
            "program_id": course_d.get("program_id"),
        },
        "people": people,
        "student_submissions": submissions,
        "teacher_uploads": uploads,
        "accred_inbox": inbox,
        "accred_imports": imports,
        "score_history": scores,
        "timeline": _timeline(submissions, uploads, inbox, imports, scores),
        "evidence_pack_url": f"/api/courses/{course_id}/evidence-pack.zip",
    }


def build_course_evidence_pack(conn, course_id: str) -> dict[str, Any]:
    data = course_provenance(conn, course_id)
    if not data.get("ok"):
        return data
    course_d = data["course"]
    people = data["people"]
    submissions = data["student_submissions"]
    uploads = data["teacher_uploads"]
    inbox = data["accred_inbox"]
    imports = data["accred_imports"]
    scores = data["score_history"]

    provenance = {
        "exported_at": data["exported_at"],
        "purpose": "交给专家组的佐证包（含人员职责与全链路溯源，不是只打包文件）",
        "course": course_d,
        "people": people,
        "student_submissions": submissions,
        "teacher_uploads": uploads,
        "accred_inbox": inbox,
        "accred_imports": imports,
        "score_history": scores,
        "timeline": data.get("timeline") or [],
    }

    readme = "\n".join(
        [
            f"# 专家佐证包 · {course_d.get('name')}",
            "",
            "本包给专家组带走，不是教师端再交一次作业。",
            "",
            "内含：",
            "1. `01_人员与职责.md` — 谁对这门课的条款佐证负责",
            "2. `02_溯源记录.md` — 学生提交、教师批改、认证端接收/入库、导入前后分数",
            "3. `provenance.json` — 机器可读全量",
            "4. `03_入库材料/` — 当前已入库原件（若体积允许）",
            "",
            "口径：缺材料可以入库，但分数会低；人覆盖 AI 建议必须写理由，理由也在溯源里。",
            "归属：过程证据跟产生它的师生走；认证端收包/终审不改变教学侧归属。",
            "",
        ]
    )

    buf = io.BytesIO()
    copied = 0
    skipped = []
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("00_请先读.txt", readme)
        zf.writestr("01_人员与职责.md", _md_people(people, course_d))
        zf.writestr("02_溯源记录.md", _md_trace(submissions, uploads, inbox, imports, scores))
        zf.writestr("provenance.json", json.dumps(provenance, ensure_ascii=False, indent=2))

        from .file_access import resolve_storage_path
        from .zip_import import PACKAGE_STORE

        pkg_dir = PACKAGE_STORE / course_id
        used = 0
        if pkg_dir.is_dir():
            for f in sorted(pkg_dir.rglob("*")):
                if not f.is_file() or f.name == ".DS_Store":
                    continue
                size = f.stat().st_size
                if used + size > MAX_MATERIAL_BYTES:
                    skipped.append(str(f.relative_to(pkg_dir)))
                    continue
                zf.write(f, arcname=f"03_入库材料/{f.relative_to(pkg_dir).as_posix()}")
                used += size
                copied += 1
        else:
            rows = _q(
                conn,
                """SELECT DISTINCT a.file_name, a.storage_path
                   FROM artifact a
                   JOIN artifact_link al ON al.artifact_id=a.artifact_id
                   WHERE (al.entity_type='course' AND al.entity_id=?)
                      OR (al.entity_type='experiment' AND al.entity_id IN
                          (SELECT experiment_id FROM experiment WHERE course_id=?))""",
                (course_id, course_id),
            )
            src_row = conn.execute(
                "SELECT source_dir FROM course WHERE course_id=?", (course_id,)
            ).fetchone()
            src_dir = src_row["source_dir"] if src_row else None
            for r in rows:
                path = resolve_storage_path(r["storage_path"], src_dir)
                if not path or not path.is_file():
                    continue
                size = path.stat().st_size
                if used + size > MAX_MATERIAL_BYTES:
                    skipped.append(r["file_name"] or path.name)
                    continue
                zf.write(path, arcname=f"03_入库材料/{r['file_name'] or path.name}")
                used += size
                copied += 1
        if skipped:
            zf.writestr(
                "03_入库材料/_过大已省略.txt",
                "下列文件因体积未打进专家包，请在系统内按文件名下载：\n"
                + "\n".join(skipped[:80]),
            )

    name = f"{_safe(course_d.get('name') or course_id)}_专家佐证包.zip"
    return {
        "ok": True,
        "filename": name,
        "bytes": buf.getvalue(),
        "copied_files": copied,
        "skipped": skipped,
        "people": people,
        "submission_count": len(submissions),
        "inbox_count": len(inbox),
        "import_count": len(imports),
    }
