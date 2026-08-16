from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .db import connect

REQUIRED_OUTCOMES = [f"4.3.{i}" for i in range(1, 12)]


@dataclass
class Finding:
    rule_id: str
    title: str
    passed: bool
    severity: str
    conclusion: str
    bind_clauses: list[str]
    process: str
    weight_contribution: float
    suggestion: str
    detail: dict[str, Any]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clause_weight(profile: dict, clauses: list[str]) -> float:
    weights = profile["weights"]
    group_map = profile["clause_group_map"]
    total = 0.0
    matched_groups = set()
    for group, members in group_map.items():
        if any(c in members or c.startswith("4.3") and group == "4.3" for c in clauses):
            if any(c in members for c in clauses):
                matched_groups.add(group)
    for group in matched_groups:
        total += float(weights.get(group, 0.0))
    if not matched_groups:
        total = float(weights.get("other", 0.03))
    return round(total, 4)


def analyze_course(
    course_id: str,
    profile_id: str = "lab-support-v1",
    db_path: str | None = None,
) -> dict:
    """统一入口：优先走 lab_analyze（图谱库 E0/E1/E2）；旧 course_entity 库回退 EXP checker。"""
    from pathlib import Path

    from .lab_import import DEFAULT_DB as LAB_DB

    path = Path(db_path) if db_path else LAB_DB
    conn = connect(path)
    try:
        has_lab = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='experiment'"
        ).fetchone()
        course_ok = (
            conn.execute(
                "SELECT 1 FROM course WHERE course_id=?", (course_id,)
            ).fetchone()
            if has_lab
            else None
        )
    finally:
        conn.close()

    if has_lab and course_ok:
        from .lab_analyze import analyze_course_lab

        lab = analyze_course_lab(
            course_id,
            profile_id=profile_id,
            db_path=path,
            content_audit=True,
            content_ai=False,
        )
        return _adapt_lab_result_to_legacy(lab, path)

    return _analyze_course_legacy_exp(course_id, profile_id=profile_id, db_path=path)


def _adapt_lab_result_to_legacy(lab: dict, db_path: Path | str) -> dict:
    """把 lab_analyze 结果适配为 CLI report 仍可读的 summary/findings 结构。"""
    findings = []
    for ind in lab.get("indicators") or []:
        level = ind.get("evidence_level") or "E0"
        status = ind.get("status") or ""
        score = ind.get("score")
        passed = level == "E2" or (isinstance(score, (int, float)) and score >= 75)
        if status == "未纳入":
            passed = True  # 未纳入不记为失败项
            severity = "通过"
            conclusion = "未纳入（本课未声明支撑，不计入加权）"
        elif level == "E2":
            severity = "通过"
            conclusion = status or "支撑充分"
        elif level == "E1":
            severity = "弱支撑"
            conclusion = status or "弱支撑"
            passed = False
        else:
            severity = "材料缺口" if status != "无法判定" else "不合规"
            conclusion = status or "无法判定"
            passed = False
        findings.append(
            {
                "rule_id": f"LAB-{ind.get('clause_id')}",
                "title": ind.get("title") or ind.get("clause_id"),
                "passed": passed,
                "severity": severity if not passed else "通过",
                "conclusion": conclusion,
                "bind_clauses": [ind.get("clause_id")],
                "process": ind.get("headline") or ind.get("detail") or "",
                "weight_contribution": 0.0 if passed else float(ind.get("weight") or 0),
                "suggestion": (ind.get("optimize") or ["保持证据完备"])[0]
                if isinstance(ind.get("optimize"), list)
                else (ind.get("optimize_hint") or "保持证据完备"),
                "detail": {
                    "evidence_level": level,
                    "score": score,
                    "from": "lab_analyze",
                },
            }
        )

    failed = [f for f in findings if not f["passed"]]
    summary = {
        "course_id": lab.get("course_id"),
        "course_name": lab.get("course_name"),
        "profile_id": lab.get("profile_id"),
        "profile_scene": "实验支撑分析（lab_analyze 统一路径）",
        "profile_version": "lab-v1",
        "standard_version": lab.get("standard_version") or "CEEAA-2024",
        "total_rules": len(findings),
        "passed": len(findings) - len(failed),
        "failed": len(failed),
        "overall": "合规" if not failed else "存在问题",
        "created_at": lab.get("created_at") or _now(),
        "attainment_index": (lab.get("stats") or {}).get("attainment_index"),
        "engine": "lab_analyze",
    }
    clauses = {
        i["clause_id"]: {
            "clause_id": i["clause_id"],
            "title": i.get("title") or i["clause_id"],
            "chapter": "",
            "text": (i.get("clause_text") or i.get("headline") or "")[:200],
        }
        for i in (lab.get("indicators") or [])
        if i.get("clause_id")
    }
    return {
        "run_id": f"lab-{lab.get('course_id')}",
        "summary": summary,
        "findings": findings,
        "clauses": clauses,
        "lab": lab,
    }


def _analyze_course_legacy_exp(
    course_id: str,
    profile_id: str = "lab-support-v1",
    db_path: str | None = None,
) -> dict:
    """旧 schema（course_entity）上的 EXP checker 路径。"""
    conn = connect(db_path)
    try:
        course = conn.execute(
            "SELECT * FROM course WHERE course_id=?", (course_id,)
        ).fetchone()
        if not course:
            raise ValueError(f"课程不存在: {course_id}")

        profile_row = conn.execute(
            "SELECT * FROM weight_profile WHERE profile_id=?", (profile_id,)
        ).fetchone()
        if not profile_row:
            raise ValueError(f"权重方案不存在: {profile_id}")

        profile = {
            "profile_id": profile_row["profile_id"],
            "scene": profile_row["scene"],
            "version": profile_row["version"],
            "weights": json.loads(profile_row["weights_json"]),
            "clause_group_map": json.loads(profile_row["clause_group_map_json"]),
        }

        rules = conn.execute("SELECT * FROM judgment_rule ORDER BY rule_id").fetchall()
        ctx = _build_context(conn, course)

        findings: list[Finding] = []
        for rule in rules:
            checker = CHECKERS[rule["expression"]]
            passed, process, detail = checker(ctx)
            bind = json.loads(rule["bind_clauses"])
            weight = _clause_weight(profile, bind)
            if passed:
                conclusion = "合规"
                suggestion = "当前检查项通过，可继续保持证据完备性。"
            else:
                conclusion = rule["severity"]
                suggestion = rule["suggestion"]
            findings.append(
                Finding(
                    rule_id=rule["rule_id"],
                    title=rule["title"],
                    passed=passed,
                    severity=rule["severity"] if not passed else "通过",
                    conclusion=conclusion,
                    bind_clauses=bind,
                    process=process,
                    weight_contribution=0.0 if passed else weight,
                    suggestion=suggestion,
                    detail=detail,
                )
            )

        failed = [f for f in findings if not f.passed]
        summary = {
            "course_id": course_id,
            "course_name": course["name"],
            "profile_id": profile_id,
            "profile_scene": profile["scene"],
            "profile_version": profile["version"],
            "standard_version": conn.execute(
                "SELECT value FROM meta WHERE key='standard_version'"
            ).fetchone()["value"],
            "total_rules": len(findings),
            "passed": len(findings) - len(failed),
            "failed": len(failed),
            "overall": "合规" if not failed else "存在问题",
            "created_at": _now(),
            "engine": "legacy_exp",
        }

        cur = conn.execute(
            """INSERT INTO analysis_run(course_id, profile_id, created_at, summary_json)
               VALUES (?,?,?,?)""",
            (course_id, profile_id, summary["created_at"], json.dumps(summary, ensure_ascii=False)),
        )
        run_id = cur.lastrowid
        for f in findings:
            conn.execute(
                """INSERT INTO analysis_finding
                   (run_id, rule_id, passed, severity, conclusion, bind_clauses,
                    process, weight_contribution, suggestion, detail_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    run_id,
                    f.rule_id,
                    1 if f.passed else 0,
                    f.severity,
                    f.conclusion,
                    json.dumps(f.bind_clauses, ensure_ascii=False),
                    f.process,
                    f.weight_contribution,
                    f.suggestion,
                    json.dumps(f.detail, ensure_ascii=False),
                ),
            )
        conn.commit()

        return {
            "run_id": run_id,
            "summary": summary,
            "findings": [asdict(f) for f in findings],
            "clauses": _clause_texts(conn, findings),
        }
    finally:
        conn.close()


def _clause_texts(conn, findings: list[Finding]) -> dict[str, dict]:
    ids = sorted({c for f in findings for c in f.bind_clauses})
    out = {}
    for cid in ids:
        row = conn.execute(
            "SELECT clause_id, title, text, chapter FROM standard_clause WHERE clause_id=?",
            (cid,),
        ).fetchone()
        if row:
            out[cid] = {
                "clause_id": row["clause_id"],
                "title": row["title"],
                "chapter": row["chapter"],
                "text": row["text"],
            }
    return out


def _build_context(conn, course) -> dict:
    course_id = course["course_id"]
    entities = conn.execute(
        "SELECT * FROM course_entity WHERE course_id=?", (course_id,)
    ).fetchall()
    files = conn.execute(
        "SELECT * FROM course_file WHERE course_id=?", (course_id,)
    ).fetchall()
    links = conn.execute(
        "SELECT * FROM course_link WHERE course_id=?", (course_id,)
    ).fetchall()

    by_type: dict[str, list] = {}
    for e in entities:
        by_type.setdefault(e["entity_type"], []).append(e)

    file_tags: list[str] = []
    files_by_entity: dict[tuple[str, str], list] = {}
    for f in files:
        tags = json.loads(f["tags_json"] or "[]")
        file_tags.extend(tags)
        key = (f["entity_type"], f["entity_key"])
        files_by_entity.setdefault(key, []).append({"path": f["rel_path"], "tags": tags})

    outcome_keys = {
        e["entity_key"] for e in by_type.get("outcome", []) if e["entity_key"].startswith("4.3.")
    }
    # also accept outcomes declared only as keys like GO1 mapped via meta
    outcome_clause_ids = set()
    for e in by_type.get("outcome", []):
        meta = json.loads(e["meta_json"] or "{}")
        if "clause_id" in meta:
            outcome_clause_ids.add(meta["clause_id"])
        if e["entity_key"] in REQUIRED_OUTCOMES:
            outcome_clause_ids.add(e["entity_key"])

    experiments = [e["entity_key"] for e in by_type.get("experiment", [])]
    exp_links = [
        l
        for l in links
        if l["from_type"] == "experiment" and l["to_type"] == "outcome"
    ]
    mapped_exps = {l["from_key"] for l in exp_links}
    mapped_outcome_targets = set()
    for l in exp_links:
        # to_key may be clause id or outcome entity key
        mapped_outcome_targets.add(l["to_key"])
        for e in by_type.get("outcome", []):
            if e["entity_key"] == l["to_key"]:
                meta = json.loads(e["meta_json"] or "{}")
                if "clause_id" in meta:
                    mapped_outcome_targets.add(meta["clause_id"])

    return {
        "course": dict(course),
        "by_type": by_type,
        "files": files,
        "file_tags": set(file_tags),
        "files_by_entity": files_by_entity,
        "links": links,
        "experiments": experiments,
        "mapped_exps": mapped_exps,
        "mapped_outcome_targets": mapped_outcome_targets,
        "outcome_clause_ids": outcome_clause_ids,
        "outcome_keys": outcome_keys,
    }


def check_practice_course_has_experiments(ctx: dict) -> tuple[bool, str, dict]:
    ctype = (ctx["course"].get("course_type") or "").lower()
    is_practice = ctype in {"lab", "practice", "实验", "实践"}
    exps = ctx["experiments"]
    if not is_practice:
        return True, f"课程类型为 {ctype or '未标注'}，不适用实践课程实验项目硬约束。", {}
    ok = len(exps) > 0
    process = (
        f"课程类型={ctype}；实验项目数={len(exps)}；项目={exps or '无'}。"
    )
    return ok, process, {"experiments": exps}


def check_experiments_mapped_to_outcomes(ctx: dict) -> tuple[bool, str, dict]:
    exps = ctx["experiments"]
    if not exps:
        return True, "无实验项目，跳过映射检查。", {}
    unmapped = [e for e in exps if e not in ctx["mapped_exps"]]
    ok = len(unmapped) == 0
    process = (
        f"实验项目={exps}；已映射={sorted(ctx['mapped_exps'])}；未映射={unmapped or '无'}。"
    )
    return ok, process, {"unmapped": unmapped}


def check_research_outcome_has_lab_materials(ctx: dict) -> tuple[bool, str, dict]:
    targets = ctx["mapped_outcome_targets"]
    needs = "4.3.4" in targets or any(
        json.loads(e["meta_json"] or {}).get("clause_id") == "4.3.4"
        for e in ctx["by_type"].get("outcome", [])
        if e["entity_key"] in {l["to_key"] for l in ctx["links"] if l["from_type"] == "experiment"}
    )
    # simpler: if any link points to outcome whose clause is 4.3.4
    research_exps = []
    for l in ctx["links"]:
        if l["from_type"] != "experiment" or l["to_type"] != "outcome":
            continue
        clause = l["to_key"]
        for e in ctx["by_type"].get("outcome", []):
            if e["entity_key"] == l["to_key"]:
                clause = json.loads(e["meta_json"] or {}).get("clause_id", clause)
        if clause == "4.3.4":
            research_exps.append(l["from_key"])

    if not research_exps:
        return True, "未发现映射到 4.3.4（研究）的实验项目，跳过。", {}

    missing = []
    for exp in research_exps:
        files = ctx["files_by_entity"].get(("experiment", exp), [])
        tags = {t for f in files for t in f["tags"]}
        if not ({"lab_guide", "lab_data"} & tags):
            missing.append(exp)
    ok = len(missing) == 0
    process = (
        f"映射到研究(4.3.4)的实验={research_exps}；"
        f"缺少指导书/数据分析材料的项目={missing or '无'}。"
    )
    return ok, process, {"research_exps": research_exps, "missing": missing}


def check_tool_outcome_has_resources(ctx: dict) -> tuple[bool, str, dict]:
    tool_linked = False
    for l in ctx["links"]:
        if l["from_type"] != "experiment" or l["to_type"] != "outcome":
            continue
        clause = l["to_key"]
        for e in ctx["by_type"].get("outcome", []):
            if e["entity_key"] == l["to_key"]:
                clause = json.loads(e["meta_json"] or {}).get("clause_id", clause)
        if clause == "4.3.5":
            tool_linked = True
            break
    if not tool_linked:
        return True, "未发现映射到 4.3.5（现代工具）的实验，跳过。", {}

    has_tool = "tool" in ctx["file_tags"] or any(
        "tool" in json.loads(f["tags_json"] or "[]")
        for f in ctx["files"]
        if f["entity_type"] == "resource"
    )
    process = f"存在 4.3.5 映射；教学资源中工具类材料={'有' if has_tool else '无'}。"
    return has_tool, process, {"has_tool_resource": has_tool}


def check_experiments_have_lab_support(ctx: dict) -> tuple[bool, str, dict]:
    if not ctx["experiments"]:
        return True, "无实验项目，跳过实验室支撑检查。", {}
    has_lab = bool({"lab_facility", "safety"} & ctx["file_tags"]) or any(
        f["entity_type"] == "resource"
        and ({"lab_facility", "safety"} & set(json.loads(f["tags_json"] or "[]")))
        for f in ctx["files"]
    )
    process = (
        f"实验项目数={len(ctx['experiments'])}；"
        f"实验室/安全类材料={'有' if has_lab else '无'}；"
        f"命中标签={sorted({'lab_facility', 'safety'} & ctx['file_tags'])}。"
    )
    return has_lab, process, {"has_lab_support": has_lab}


def check_course_goals_have_assessment(ctx: dict) -> tuple[bool, str, dict]:
    has_goal = "course_goal" in ctx["file_tags"] or any(
        f["entity_type"] == "course_doc" for f in ctx["files"]
    )
    # If course_doc files exist, treat as having goals material presence via filename tags
    goal_files = [f for f in ctx["files"] if "course_goal" in json.loads(f["tags_json"] or "[]")]
    assess_files = [f for f in ctx["files"] if "assessment" in json.loads(f["tags_json"] or "[]")]
    if not goal_files and not any(f["entity_type"] == "course_doc" for f in ctx["files"]):
        return True, "未检测到课程目标材料，跳过达成评价检查。", {}
    ok = len(assess_files) > 0
    process = (
        f"课程目标类文件={len(goal_files)}；达成评价类文件={len(assess_files)}。"
    )
    return ok, process, {
        "goal_files": [f["rel_path"] for f in goal_files],
        "assess_files": [f["rel_path"] for f in assess_files],
    }


def check_has_process_evidence(ctx: dict) -> tuple[bool, str, dict]:
    assign_files = [f for f in ctx["files"] if f["entity_type"] == "assignment"]
    tagged = [f for f in assign_files if "assignment" in json.loads(f["tags_json"] or "[]")]
    ok = len(assign_files) > 0
    process = f"学生作业/报告文件数={len(assign_files)}（其中文件名含报告/作业标记={len(tagged)}）。"
    return ok, process, {"assignment_count": len(assign_files)}


def check_practice_credit_ratio_ge_20(ctx: dict) -> tuple[bool, str, dict]:
    total = ctx["course"].get("total_credits")
    practice = ctx["course"].get("practice_credits")
    if total is None or practice is None or float(total) <= 0:
        return True, "未提供总学分/实践学分，跳过比例硬约束。", {}
    ratio = float(practice) / float(total)
    ok = ratio >= 0.20
    process = f"实践学分={practice}，总学分={total}，占比={ratio:.2%}（阈值≥20%）。"
    return ok, process, {"ratio": ratio}


def check_math_science_credit_ratio_ge_15(ctx: dict) -> tuple[bool, str, dict]:
    total = ctx["course"].get("total_credits")
    ms = ctx["course"].get("math_science_credits")
    if total is None or ms is None or float(total) <= 0:
        return True, "未提供总学分/数理学分，跳过比例硬约束。", {}
    ratio = float(ms) / float(total)
    ok = ratio >= 0.15
    process = f"数理学分={ms}，总学分={total}，占比={ratio:.2%}（阈值≥15%）。"
    return ok, process, {"ratio": ratio}


def check_outcomes_cover_all_11(ctx: dict) -> tuple[bool, str, dict]:
    covered = set(ctx["outcome_clause_ids"])
    missing = [c for c in REQUIRED_OUTCOMES if c not in covered]
    ok = len(missing) == 0
    process = f"已覆盖={sorted(covered)}；缺失={missing or '无'}。"
    return ok, process, {"covered": sorted(covered), "missing": missing}


CHECKERS = {
    "practice_course_has_experiments": check_practice_course_has_experiments,
    "experiments_mapped_to_outcomes": check_experiments_mapped_to_outcomes,
    "research_outcome_has_lab_materials": check_research_outcome_has_lab_materials,
    "tool_outcome_has_resources": check_tool_outcome_has_resources,
    "experiments_have_lab_support": check_experiments_have_lab_support,
    "course_goals_have_assessment": check_course_goals_have_assessment,
    "has_process_evidence": check_has_process_evidence,
    "practice_credit_ratio_ge_20": check_practice_credit_ratio_ge_20,
    "math_science_credit_ratio_ge_15": check_math_science_credit_ratio_ge_15,
    "outcomes_cover_all_11": check_outcomes_cover_all_11,
}
