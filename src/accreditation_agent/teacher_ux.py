# -*- coding: utf-8 -*-
"""教师端：课程反馈（具体建议+可视化数据）、打包步骤预览、图谱详情、演示提交。"""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from .db import ROOT
from .lab_import import DEFAULT_DB
from .zip_package import CHAIN_DIRS, CHAIN_MEANING

# filled by teacher_api helpers to avoid circular imports at module load in some paths
_now = None  # type: ignore
_ensure_assignment_columns = None  # type: ignore
_ensure_material_size_col = None  # type: ignore
_teacher_owns_course = None  # type: ignore


def bind_helpers(*, now, ensure_assignment_columns, ensure_material_size_col, teacher_owns_course):
    global _now, _ensure_assignment_columns, _ensure_material_size_col, _teacher_owns_course
    _now = now
    _ensure_assignment_columns = ensure_assignment_columns
    _ensure_material_size_col = ensure_material_size_col
    _teacher_owns_course = teacher_owns_course


CLAUSE_TEACHER_GUIDE: dict[str, dict[str, Any]] = {
    "4.4.1": {
        "plain": "这条看的是：本实验课如何支撑毕业要求、课程目标与课设是否写清。",
        "need_files": [
            "《教学大纲》或课程简介（写明课程目标）",
            "「本课支撑哪些毕业要求」一页表（可简单表格）",
        ],
        "zip_slot": "01_outcomes 或 03_course",
        "how": "在「材料与打包」上传到 01_outcomes（支撑说明）或 03_course（大纲），采信作业后打 ZIP，交认证端终审再看本页。",
    },
    "4.4.3": {
        "plain": "这条看的是：是否有工程/专业基础相关的教学内容与材料（不只实验清单空名）。",
        "need_files": [
            "与实验相关的预习/原理讲义，或知识点说明",
            "实验指导书中写清用到的基础理论与计算方法",
        ],
        "zip_slot": "05_knowledge 或 04_experiments",
        "how": "讲义放到 05_knowledge，或把写清原理的指导书放到 04_experiments。",
    },
    "4.4.4": {
        "plain": "这条看的是：工程实践/实验项目是否真实存在并可核查。",
        "need_files": [
            "实验项目清单（名称、学时、目的）",
            "至少 1 份完整《实验指导书》（目的/步骤/数据记录/结果分析）",
        ],
        "zip_slot": "04_experiments",
        "how": "上传指导书到 04_experiments；学生报告采信后进 07_assignments。",
    },
    "4.6.1": {
        "plain": "这条看的是：实验室/设备/安全条件是否有书面证据，而不只靠口头说「有实验室」。",
        "need_files": [
            "实验室简介或用途说明",
            "主要设备或软件清单",
            "实验室安全制度或安全教育记录（任选其一先补）",
        ],
        "zip_slot": "06_resources",
        "how": "在「材料与打包」选 slot=06_resources 上传上述 PDF/Word。",
    },
    "4.6.2": {
        "plain": "这条看的是：学习条件与基础设施（机房、网络等）是否有材料支撑。",
        "need_files": ["机房/实训条件说明，或与实验相关的基础设施清单"],
        "zip_slot": "06_resources",
        "how": "与 4.6.1 可放同一目录 06_resources，文件名写清「基础设施/机房」。",
    },
    "4.7.1": {
        "plain": "这条看的是：有没有「课程目标 → 怎么考 → 考完怎么评价达成」的闭环，而不只交作业。",
        "need_files": [
            "成绩评定办法 / 评分标准（报告占比、预习、操作等）",
            "课程目标达成评价表或样例统计（哪怕一学期一份）",
        ],
        "zip_slot": "03_course",
        "how": "上传到 03_course；过程样本用学生采信报告进 07_assignments。",
    },
    "4.1.3": {
        "plain": "这条看的是：学习过程有没有被跟踪（形成性评价），不能只有期末一张总分。",
        "need_files": [
            "2～3 份学生实验报告样本（在「作业与提交」点「采信通过」）",
            "形成性评价说明或过程考核记录表（预习/操作/报告分项）",
        ],
        "zip_slot": "07_assignments + 03_course",
        "how": "先采信合格报告；再上传评分表到 03_course；打包交认证端。",
    },
    "4.3.4": {
        "plain": "这条偏「研究」：实验是否要求记录数据、分析结果，而不是只抄步骤。",
        "need_files": [
            "指导书中含数据记录与结果分析章节",
            "学生报告样本中有数据与分析（采信后进包）",
        ],
        "zip_slot": "04_experiments / 07_assignments",
        "how": "完善指导书并采信含数据分析的报告。",
    },
    "4.3.5": {
        "plain": "这条看现代工具：实验用了哪些仪器/软件，材料里要写得出来。",
        "need_files": ["仪器或软件清单", "指导书「环境与器材」写清工具名称"],
        "zip_slot": "06_resources 或 04_experiments",
        "how": "上传清单到 06_resources，或在指导书中写明。",
    },
}


def _guide_for(cid: str) -> dict[str, Any]:
    guide = CLAUSE_TEACHER_GUIDE.get(cid) or {}
    if guide:
        return guide
    for k, v in CLAUSE_TEACHER_GUIDE.items():
        if cid.startswith(k) or k.startswith(cid):
            return v
    return {}


def _enrich_weak_clause(ind: dict[str, Any]) -> dict[str, Any]:
    cid = str(ind.get("clause_id") or "")
    guide = _guide_for(cid)
    raw_opts = [str(x) for x in (ind.get("optimize") or []) if x]
    junk_bits = ("相关材料后重算", "后重算")
    cleaned = [
        o
        for o in raw_opts
        if not (any(j in o for j in junk_bits) and "上传" not in o and len(o) < 40)
    ]
    need_files = list(guide.get("need_files") or [])
    return {
        "clause_id": cid,
        "title": ind.get("title") or cid,
        "status": ind.get("status"),
        "score": ind.get("score"),
        "evidence_level": ind.get("evidence_level"),
        "plain": guide.get("plain")
        or f"条款 {cid} 当前为「{ind.get('status')}」，说明现有入库证据还撑不住这条。",
        "need_files": need_files
        or ["请补充可核查书面材料：大纲 / 指导书 / 评价表 / 学生样本（至少一类）。"],
        "zip_slot": guide.get("zip_slot") or "见材料与打包目录",
        "how": guide.get("how")
        or "在「材料与打包」上传文件，对学生合格作业「采信通过」，下载 ZIP 交认证端终审后再看本页。",
        "system_hints": cleaned[:4],
        "reasons": [
            {"title": r.get("title"), "detail": (r.get("detail") or "")[:280]}
            for r in (ind.get("reasons") or [])[:3]
            if isinstance(r, dict)
        ],
    }


def course_feedback_summary(
    conn: sqlite3.Connection, teacher_id: str, course_id: str, db_path: Path | str | None = None
) -> dict[str, Any]:
    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权查看"}
    from .lab_analyze import analyze_course_lab, build_mgmt_plan

    try:
        raw = analyze_course_lab(
            course_id,
            db_path=db_path or DEFAULT_DB,
            content_audit=False,
            content_ai=False,
        )
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"分析暂不可用：{e}"}

    stats = raw.get("stats") or {}
    indicators = raw.get("indicators") or []
    weak: list[dict] = []
    score_bars: list[dict] = []
    for ind in indicators:
        if not isinstance(ind, dict):
            continue
        st = ind.get("status")
        if st == "未纳入":
            continue
        score_bars.append(
            {
                "clause_id": ind.get("clause_id"),
                "title": ind.get("title"),
                "score": ind.get("score"),
                "status": st,
                "evidence_level": ind.get("evidence_level"),
                "weight": ind.get("weight"),
            }
        )
        if st in {"弱支撑", "材料缺口", "机制不完整", "无法判定"}:
            weak.append(_enrich_weak_clause(ind))

    conclusion = raw.get("conclusion") or {}
    if isinstance(conclusion, dict):
        conclusion_txt = (
            conclusion.get("headline")
            or f"{conclusion.get('verdict') or ''}（达成指数 {conclusion.get('attainment_index', '—')}）"
        ).strip()
    else:
        conclusion_txt = str(conclusion or "")

    opt_items = raw.get("optimize_priority") or []
    enriched_opt = []
    for o in opt_items[:10]:
        if not isinstance(o, dict):
            continue
        w = _enrich_weak_clause(
            {
                "clause_id": o.get("clause_id"),
                "title": o.get("title"),
                "status": o.get("status"),
                "optimize": o.get("actions") or [],
                "evidence_level": o.get("evidence_level"),
                "reasons": [],
            }
        )
        enriched_opt.append(
            {
                **o,
                "actions": [
                    f"请上传：{'；'.join(w['need_files'][:2])}",
                    f"放到目录：{w['zip_slot']}",
                    w["how"],
                ],
            }
        )
    cname = raw.get("course_name") or course_id
    mgmt = build_mgmt_plan(enriched_opt or opt_items, course_name=cname, scope="course")

    action_plan = []
    for i, w in enumerate(weak[:6], 1):
        action_plan.append(
            {
                "seq": i,
                "clause_id": w["clause_id"],
                "title": w["title"],
                "status": w["status"],
                "priority": "高" if w["status"] in {"材料缺口", "机制不完整"} else "中",
                "what_it_means": w["plain"],
                "upload_these": w["need_files"],
                "put_where": w["zip_slot"],
                "next_step": w["how"],
            }
        )

    sync = _course_analyze_sync_payload(course_id)

    return {
        "ok": True,
        "course_id": course_id,
        "course_name": cname,
        "stats": {
            "attainment_index": stats.get("attainment_index"),
            "avg_score": stats.get("avg_score"),
            "support_coverage": stats.get("support_coverage"),
            "e2_attainment_rate": stats.get("e2_attainment_rate"),
            "risk_weight": stats.get("risk_weight"),
            "material_counts": stats.get("material_counts"),
        },
        "conclusion": conclusion_txt,
        "score_bars": score_bars[:18],
        "weak_clauses": weak[:12],
        "action_plan": action_plan,
        "management_plan": mgmt,
        "analyze_sync": sync,
        "note": (
            "与认证端共用同一数据库：材料经认证端终审入库并生成快照后，"
            "本页「最新达成」会即时反映；「导入对比」展示最近一次入库前后对照与本批文件影响。"
        ),
    }


def _course_analyze_sync_payload(course_id: str) -> dict[str, Any]:
    """教师端可读的认证分析同步包：最新快照列表 + 最近一次导入对比。"""
    try:
        from .analyze_history import list_snapshots, load_latest_diff

        snaps = list_snapshots(course_id, limit=10)
        diff = load_latest_diff(course_id)
    except Exception as e:
        return {
            "ok": False,
            "error": str(e),
            "has_diff": False,
            "snapshots": [],
            "latest_diff": None,
        }

    slim_diff = None
    if isinstance(diff, dict) and diff:
        att = diff.get("attainment") or {}
        slim_diff = {
            "course_id": diff.get("course_id"),
            "course_name": diff.get("course_name"),
            "before_id": diff.get("before_id"),
            "after_id": diff.get("after_id"),
            "summary": diff.get("summary") or "",
            "attainment": att,
            "verdict": diff.get("verdict") or {},
            "files": {
                "batch_accepted": (diff.get("files") or {}).get("batch_accepted") or [],
                "batch_rejected": (diff.get("files") or {}).get("batch_rejected") or [],
                "added": (diff.get("files") or {}).get("added") or [],
            },
            "clause_deltas": (diff.get("clause_deltas") or [])[:16],
            "file_impacts": (diff.get("file_impacts") or [])[:20],
            "impact_matrix": diff.get("impact_matrix"),
            "legend": diff.get("legend") or {},
        }

    latest = snaps[0] if snaps else None
    return {
        "ok": True,
        "has_diff": bool(slim_diff),
        "snapshots": snaps,
        "latest_snapshot": latest,
        "latest_diff": slim_diff,
        "message": (
            "已同步认证端最近一次入库对比。"
            if slim_diff
            else (
                "尚无入库前后对比快照。认证端对本课完成补充/重导入库后，将在此显示升降与本批文件影响。"
                if not snaps
                else f"已有 {len(snaps)} 条分析快照，但尚无 latest_diff（可能为首次快照）。"
            )
        ),
    }


def build_pack_plan(conn: sqlite3.Connection, teacher_id: str, course_id: str) -> dict[str, Any]:
    _ensure_material_size_col(conn)
    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权查看"}
    course = conn.execute("SELECT * FROM course WHERE course_id=?", (course_id,)).fetchone()
    if not course:
        return {"ok": False, "error": "课程不存在"}

    materials = [
        dict(r)
        for r in conn.execute(
            """SELECT material_id, slot, file_name, file_size, note, created_at, teacher_id
               FROM teacher_material
               WHERE course_id=?
               ORDER BY slot, created_at""",
            (course_id,),
        )
    ]
    accepted = [
        dict(r)
        for r in conn.execute(
            """SELECT s.submission_id, s.file_name, s.file_size, s.created_at, s.precheck_note,
                      a.title AS assignment_title, a.teacher_id AS assignment_teacher_id,
                      u.display_name AS student_name, u.username
               FROM submission s
               JOIN assignment a ON a.assignment_id=s.assignment_id
               JOIN app_user u ON u.user_id=s.student_id
               WHERE a.course_id=? AND s.status='accepted'
               ORDER BY s.created_at""",
            (course_id,),
        )
    ]
    my_accepted_n = sum(1 for s in accepted if s.get("assignment_teacher_id") == teacher_id)
    pending_n = conn.execute(
        """SELECT COUNT(*) c FROM submission s
           JOIN assignment a ON a.assignment_id=s.assignment_id
           WHERE a.course_id=? AND s.status='submitted'""",
        (course_id,),
    ).fetchone()["c"]

    by_slot: dict[str, list] = {s: [] for s in CHAIN_DIRS}
    for m in materials:
        slot = m["slot"] if m["slot"] in by_slot else "03_course"
        by_slot.setdefault(slot, []).append(
            {"kind": "static", "name": m["file_name"], "size": m["file_size"], "note": m.get("note")}
        )
    for i, s in enumerate(accepted, 1):
        by_slot["07_assignments"].append(
            {
                "kind": "accepted_work",
                "name": f"{i:02d}_{s['file_name']}",
                "size": s["file_size"],
                "student": s.get("student_name") or s.get("username"),
                "assignment": s.get("assignment_title"),
            }
        )

    tree = [
        {
            "slot": slot,
            "label": CHAIN_MEANING.get(slot, slot),
            "count": len(by_slot.get(slot) or []),
            "items": by_slot.get(slot) or [],
            "empty_ok": True,
        }
        for slot in CHAIN_DIRS
    ]

    warnings = []
    if not materials:
        warnings.append("尚无静态材料：建议至少上传大纲(03_course)或实验指导书(04_experiments)。")
    if not accepted:
        warnings.append("尚无「采信通过」的学生作业：07_assignments/ 将为空（允许，但过程评价会偏弱）。")
    elif my_accepted_n < len(accepted):
        warnings.append(
            f"本课共采信 {len(accepted)} 份（含其他教师布置下的 {len(accepted) - my_accepted_n} 份），"
            "认证打包按课程汇总；作业批改仍只能管理自己创建的布置。"
        )
    if pending_n:
        warnings.append(f"还有 {pending_n} 份待批提交未采信，不会进入本次 ZIP。")
    warnings.append("包内含「布置作业对照说明」，供认证端评估实验设计；可下载或一键传送认证端。")

    steps = [
        {
            "step": 1,
            "title": "收集本课静态材料（课程设计 / 大纲 / 指导书等）",
            "status": "ok" if materials else "empty",
            "summary": f"共 {len(materials)} 个文件",
            "items": materials,
            "explain": "来源：教师在本页上传。系统登记文件名与目录 slot，此时不写认证库。",
        },
        {
            "step": 2,
            "title": "收集已采信的学生作业（本课全部布置）",
            "status": "ok" if accepted else "empty",
            "summary": f"采信 {len(accepted)} 份；待批 {pending_n} 份不纳入",
            "items": accepted,
            "explain": "认证打包按课程汇总全部「采信通过」作业。批改权限仍仅限自己创建的布置。",
        },
        {
            "step": 3,
            "title": "按能力链目录归类（与认证端 ZIP 约定一致）",
            "status": "ok",
            "summary": f"{sum(1 for t in tree if t['count'])} 个非空目录 / {len(CHAIN_DIRS)} 个槽位",
            "tree": tree,
            "explain": "静态材料按你选的 slot；采信作业一律进 07_assignments/。空目录允许。",
        },
        {
            "step": 4,
            "title": "生成包清单（meta.json + pack_manifest）",
            "status": "ok",
            "summary": "下载时写入 meta.json、各目录 README、pack_manifest.json",
            "meta_preview": {
                "course_id": course["course_id"],
                "name": course["name"],
                "course_code": course["course_code"] or "",
                "source": "teacher_end",
                "material_count": len(materials),
                "accepted_submission_count": len(accepted),
            },
            "explain": "点击「下载课程包 ZIP」或「传送给认证端」时执行；文件名含教师姓名_教师号_课程名_时间。",
        },
        {
            "step": 5,
            "title": "交给认证端人工终审",
            "status": "ready",
            "summary": "可下载自交，或一键传送；认证端在「教师传送包」接收",
            "explain": "认证端预览→采纳/拒绝→入库后图谱与反馈才更新。",
        },
    ]
    return {
        "ok": True,
        "course_id": course_id,
        "course_name": course["name"],
        "steps": steps,
        "warnings": warnings,
        "material_count": len(materials),
        "accepted_count": len(accepted),
        "pending_count": pending_n,
        "can_download": True,
    }


def course_graph_summary(conn: sqlite3.Connection, teacher_id: str, course_id: str) -> dict[str, Any]:
    if not _teacher_owns_course(conn, teacher_id, course_id):
        return {"ok": False, "error": "无权查看"}
    course = conn.execute("SELECT * FROM course WHERE course_id=?", (course_id,)).fetchone()
    if not course:
        return {"ok": False, "error": "课程不存在"}

    exp_cols = {r[1] for r in conn.execute("PRAGMA table_info(experiment)").fetchall()}
    sel = "experiment_id, name, seq"
    if "code" in exp_cols:
        sel += ", code"
    if "description" in exp_cols:
        sel += ", description"

    experiments = []
    for r in conn.execute(
        f"SELECT {sel} FROM experiment WHERE course_id=? ORDER BY seq", (course_id,)
    ):
        d = dict(r)
        arts = [
            {
                "artifact_id": a["artifact_id"],
                "file_name": a["file_name"],
                "role": a["role"],
                "download_url": f"/api/teacher/courses/{course_id}/artifacts/{a['artifact_id']}/file",
            }
            for a in conn.execute(
                """SELECT a.artifact_id, a.file_name, al.role FROM artifact_link al
                   JOIN artifact a ON a.artifact_id=al.artifact_id
                   WHERE al.entity_type='experiment' AND al.entity_id=?
                   ORDER BY a.file_name LIMIT 12""",
                (d["experiment_id"],),
            )
        ]
        experiments.append(
            {
                "id": d["experiment_id"],
                "label": d["name"] or d["experiment_id"],
                "type": "experiment",
                "seq": d["seq"],
                "detail": {
                    "name": d["name"],
                    "code": d.get("code") or "",
                    "description": (d.get("description") or "")[:500],
                    "linked_files": arts,
                    "hint": "实验节点来自认证库入库结果；点击可查看关联佐证。",
                },
            }
        )

    res_cols = {r[1] for r in conn.execute("PRAGMA table_info(resource)").fetchall()}
    rsel = "resource_id, name"
    for c in ("resource_type", "location"):
        if c in res_cols:
            rsel += f", {c}"
    resources = []
    for r in conn.execute(
        f"SELECT {rsel} FROM resource WHERE course_id=? ORDER BY name", (course_id,)
    ):
        d = dict(r)
        resources.append(
            {
                "id": d["resource_id"],
                "label": d["name"] or d["resource_id"],
                "type": "resource",
                "detail": {
                    "name": d["name"],
                    "resource_type": d.get("resource_type") or "",
                    "location": d.get("location") or "",
                    "hint": "教学资源（实验室/设备/软件等）。",
                },
            }
        )

    works = []
    for r in conn.execute(
        "SELECT work_id, title, work_type, student_label FROM student_work WHERE course_id=? ORDER BY title",
        (course_id,),
    ):
        d = dict(r)
        works.append(
            {
                "id": d["work_id"],
                "label": d["title"] or d["work_id"],
                "type": "student_work",
                "detail": {
                    "title": d["title"],
                    "work_type": d.get("work_type") or "",
                    "student_label": d.get("student_label") or "",
                    "hint": "已入库学生产出。教师端采信但未终审前不会出现在此。",
                },
            }
        )

    artifacts = []
    for r in conn.execute(
        """SELECT a.artifact_id, a.file_name, a.evidence_code, a.size_bytes, a.title,
                  al.role, al.entity_type, al.entity_id
           FROM artifact_link al
           JOIN artifact a ON a.artifact_id=al.artifact_id
           WHERE (al.entity_type='course' AND al.entity_id=?)
              OR (al.entity_type='experiment' AND al.entity_id IN
                  (SELECT experiment_id FROM experiment WHERE course_id=?))
           ORDER BY al.role, a.file_name
           LIMIT 80""",
        (course_id, course_id),
    ):
        d = dict(r)
        artifacts.append(
            {
                "id": d["artifact_id"],
                "label": d["file_name"] or d["artifact_id"],
                "type": "artifact",
                "role": d["role"],
                "detail": {
                    "file_name": d["file_name"],
                    "title": d.get("title") or "",
                    "evidence_code": d.get("evidence_code") or "",
                    "role": d["role"],
                    "size_bytes": d.get("size_bytes"),
                    "linked_to": f"{d['entity_type']}:{d['entity_id']}",
                    "artifact_id": d["artifact_id"],
                    "download_url": f"/api/teacher/courses/{course_id}/artifacts/{d['artifact_id']}/file",
                    "hint": "佐证文件已入库；可下载原文件查看内容。",
                },
            }
        )

    layers = [
        {"key": "experiments", "label": "实验项目", "standard": "4.4.4", "count": len(experiments), "items": experiments},
        {"key": "resources", "label": "教学资源", "standard": "4.6.1", "count": len(resources), "items": resources},
        {"key": "works", "label": "学生产出", "standard": "4.1.3", "count": len(works), "items": works},
        {"key": "artifacts", "label": "佐证文件", "standard": "证据", "count": len(artifacts), "items": artifacts},
    ]

    clause_ids: list[str] = []
    seen: set[str] = set()

    def _add_clause(cid: str) -> None:
        cid = (cid or "").strip()
        if not cid or cid in seen:
            return
        seen.add(cid)
        clause_ids.append(cid)

    # 库内支撑关系多数写 to_type=indicator，条款号在 bind_clause
    for r in conn.execute(
        """SELECT DISTINCT bind_clause AS clause_id
           FROM support_relation
           WHERE bind_clause IS NOT NULL AND TRIM(bind_clause) != ''
             AND (
               (from_type='course' AND from_id=?)
               OR (from_type='experiment' AND from_id IN
                   (SELECT experiment_id FROM experiment WHERE course_id=?))
             )
           ORDER BY bind_clause LIMIT 24""",
        (course_id, course_id),
    ):
        _add_clause(r["clause_id"])

    # 兼容少数直接 to_type=clause 的记录
    for r in conn.execute(
        """SELECT DISTINCT to_id AS clause_id
           FROM support_relation
           WHERE to_type='clause'
             AND (
               (from_type='course' AND from_id=?)
               OR (from_type='experiment' AND from_id IN
                   (SELECT experiment_id FROM experiment WHERE course_id=?))
             )
           ORDER BY to_id LIMIT 24""",
        (course_id, course_id),
    ):
        _add_clause(r["clause_id"])

    # 仍无映射时：用本课金字塔第二层对应条款 + 常见实验条款兜底
    if not clause_ids:
        for lid in ("4.4.4", "4.6.1", "4.1.3", "4.3.4", "4.3.5", "4.7.1"):
            _add_clause(lid)

    titles: dict[str, str] = {}
    try:
        for r in conn.execute(
            "SELECT clause_id, title FROM standard_clause WHERE clause_id IN (%s)"
            % ",".join("?" * len(clause_ids)),
            clause_ids,
        ):
            titles[r["clause_id"]] = r["title"] or r["clause_id"]
    except Exception:
        pass
    try:
        from .zip_package import load_level2_clauses

        for c in load_level2_clauses():
            cid = c.get("clause_id") or ""
            if cid and cid not in titles:
                titles[cid] = c.get("title") or cid
    except Exception:
        pass
    related_clauses = [
        {
            "clause_id": cid,
            "title": titles.get(cid)
            or next(
                (titles[k] for k in titles if cid.startswith(k) or k.startswith(cid)),
                cid,
            ),
        }
        for cid in clause_ids
    ]

    return {
        "ok": True,
        "course": {
            "course_id": course["course_id"],
            "name": course["name"],
            "course_code": course["course_code"],
            "year_term": course["semester"],
        },
        "layers": layers,
        "related_clauses": related_clauses,
        "note": "与认证端教学端金字塔同构，仅本课。点击第三层节点可看详情。",
        "viz_choice": "pyramid_only",
        "package_zip_url": f"/api/teacher/courses/{course_id}/zip",
    }


def seed_demo_submissions(conn: sqlite3.Connection) -> None:
    from .auth_db import DEMO_STUDENT_USERNAMES
    from .student_api import SUBMISSIONS_DIR

    _ensure_assignment_columns(conn)
    students = conn.execute(
        f"""SELECT user_id, username, display_name FROM app_user
            WHERE role='student' AND username IN ({",".join("?" * len(DEMO_STUDENT_USERNAMES))})
            ORDER BY username""",
        DEMO_STUDENT_USERNAMES,
    ).fetchall()
    if not students:
        return

    assignments = conn.execute(
        """SELECT a.assignment_id, a.course_id, a.title, c.name AS course_name
           FROM assignment a JOIN course c ON c.course_id=a.course_id
           WHERE a.status='open' ORDER BY a.created_at LIMIT 8"""
    ).fetchall()
    if not assignments:
        return

    now = _now()
    SUBMISSIONS_DIR.mkdir(parents=True, exist_ok=True)
    samples = [
        {
            "level": "ok",
            "summary": "结构较完整，章节齐全，可作为采信样本。",
            "issues": [],
            "warnings": [{"where": "思考题", "problem": "回答偏短", "fix": "可补充 2～3 句，不强制。"}],
            "sections_found": 8,
            "sections_total": 9,
            "chars": 2200,
            "ai_used": True,
            "teacher_hint": "建议采信：正文充实，数据与步骤清楚。",
            "encouragement": "整体规范。",
        },
        {
            "level": "caution",
            "summary": "大体是实验报告，但结果分析偏弱。",
            "issues": [],
            "warnings": [
                {"where": "六、结果分析", "problem": "分析过短，缺误差讨论", "fix": "补充数据对比与误差来源。"},
                {"where": "八、总结", "problem": "心得多为套话", "fix": "写出本次具体收获。"},
            ],
            "sections_found": 7,
            "sections_total": 9,
            "chars": 980,
            "ai_used": True,
            "teacher_hint": "可退回修改，或采信并备注「分析偏弱」。",
            "encouragement": "框架对了，分析写具体会更好。",
        },
        {
            "level": "concern",
            "summary": "疑似未按模板填写，正文过短，建议退回。",
            "issues": [
                {"where": "正文", "problem": "有效正文过短，多处仍像空白模板", "fix": "按通用实验报告模板填写后再交。"}
            ],
            "warnings": [],
            "sections_found": 2,
            "sections_total": 9,
            "chars": 120,
            "ai_used": False,
            "teacher_hint": "不建议采信为认证证据。",
            "encouragement": "先下载模板按章节写满。",
        },
    ]

    for asg in assignments:
        n = conn.execute(
            "SELECT COUNT(*) c FROM submission WHERE assignment_id=?", (asg["assignment_id"],)
        ).fetchone()["c"]
        if n >= 2:
            continue
        for i, stu in enumerate(students[:3]):
            if conn.execute(
                "SELECT 1 FROM submission WHERE assignment_id=? AND student_id=? LIMIT 1",
                (asg["assignment_id"], stu["user_id"]),
            ).fetchone():
                continue
            sample = samples[i % len(samples)]
            level_cn = {"ok": "较规范", "caution": "可改进", "concern": "问题较多"}.get(
                sample["level"], sample["level"]
            )
            note_lines = [sample["summary"], f"【初步评审 · {level_cn}】不强制修改；意见同步给老师"]
            for it in sample.get("issues") or []:
                note_lines.append(f"！ [{it['where']}] {it['problem']} → 建议：{it['fix']}")
            for it in sample.get("warnings") or []:
                note_lines.append(f"· [{it['where']}] {it['problem']} → {it['fix']}")
            if sample.get("teacher_hint"):
                note_lines.append(f"（给老师）{sample['teacher_hint']}")
            note = "\n".join(note_lines)
            pre = {
                **sample,
                "passed": sample["level"] != "concern",
                "blocking": False,
                "advisory": True,
                "note_text": note,
                "verdict": level_cn,
            }
            sid = f"SUB-{uuid.uuid4().hex[:12]}"
            cname = asg["course_name"] or "实验课"
            safe_cname = re.sub(r"[^\w\u4e00-\u9fff\-]+", "", cname)[:20] or "课程"
            fname = f"{stu['display_name']}_{stu['username']}_{safe_cname}_实验报告.txt"
            if sample["level"] == "concern":
                body = "（空白演示稿）\n请按模板填写。\n"
            else:
                body = (
                    f"一、实验目的\n完成{asg['title']}相关实验。\n\n"
                    f"二、实验环境与器材\n实验室设备与软件（演示）。\n\n"
                    f"三、实验原理\n简述原理。\n\n"
                    f"四、实验内容与步骤\n1. 接线 2. 通电 3. 测数据\n\n"
                    f"五、实验数据与实验现象\nU=5.0V I=0.02A\n\n"
                    f"六、实验数据处理与结果分析\n"
                    + ("数据与理论接近，误差来自表计精度。\n\n" if sample["level"] == "ok" else "略。\n\n")
                    + "七、实验问题与解决方案\n接触不良已重插。\n\n"
                    + "八、实验总结与心得体会\n掌握了测量方法。\n\n"
                    + "九、思考题\n略。\n"
                )
            dest_dir = SUBMISSIONS_DIR / asg["assignment_id"] / stu["user_id"]
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / f"{sid}_{fname}"
            dest.write_text(body, encoding="utf-8")
            rel = str(dest.relative_to(ROOT)).replace("\\", "/")
            conn.execute(
                """INSERT INTO submission
                   (submission_id, assignment_id, student_id, attempt, file_name, storage_path,
                    file_size, status, precheck_note, precheck_json, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,'submitted',?,?,?,?)""",
                (
                    sid,
                    asg["assignment_id"],
                    stu["user_id"],
                    1,
                    fname,
                    rel,
                    len(body.encode("utf-8")),
                    note,
                    json.dumps(pre, ensure_ascii=False),
                    now,
                    now,
                ),
            )
    conn.commit()
