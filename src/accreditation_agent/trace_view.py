"""关联追溯视图：认证侧（标准）/ 教学侧（课程材料）两栏浏览；路径防循环。"""

from __future__ import annotations

import sqlite3

from .serve_data import _label

# 层 rank：仅用于展示分层标签，不再锁死导航方向
RANK = {
    "clause": 0,
    "gr": 1,
    "indicator": 1,
    "course": 2,
    "experiment": 3,
    "resource": 3,
    "student_work": 3,
    "artifact": 4,
    "table": -1,
    "info": 2,
}

LAYER_NAME = {
    0: "工程标准",
    1: "毕业要求",
    2: "课程",
    3: "实验/资源/产出",
    4: "佐证材料",
}


def rank_of(etype: str) -> int:
    return RANK.get(etype, 9)


def _node(etype: str, eid: str, label: str, kind: str = "", hint: str = "") -> dict:
    return {
        "type": etype,
        "id": eid,
        "label": label,
        "kind": kind or etype,
        "hint": hint,
        "rank": rank_of(etype),
    }


def _with_side_aliases(view: dict) -> dict:
    """统一暴露 to_standard / to_teaching（兼容旧 upward / downward）。

    注意：不能用 base 里的空列表盖住真实关联；空列表视为未填充。
    """
    upward = list(view.get("upward") or [])
    downward = list(view.get("downward") or [])
    auth = list(view.get("to_standard") or [])
    teach = list(view.get("to_teaching") or [])
    if not auth:
        auth = upward
    if not teach:
        teach = downward
    if not upward:
        upward = auth
    if not downward:
        downward = teach
    view["upward"] = upward
    view["downward"] = downward
    view["to_standard"] = auth
    view["to_teaching"] = teach
    return view


def build_trace_view(conn: sqlite3.Connection, etype: str, eid: str, course_id: str | None = None) -> dict:
    """返回当前节点 + 认证侧/教学侧关联 + 金字塔层 + 可选矩阵。"""
    base = {
        "type": etype,
        "id": eid,
        "rank": rank_of(etype),
        "layer_name": LAYER_NAME.get(rank_of(etype), "其他"),
        "upward": [],
        "downward": [],
        "pyramid_levels": [],
        "matrix": None,
        "terminal_up": rank_of(etype) <= 0,
        "terminal_down": rank_of(etype) >= 4,
    }

    if etype == "clause":
        return _with_side_aliases({**base, **_view_clause(conn, eid)})
    if etype == "gr":
        return _with_side_aliases({**base, **_view_gr(conn, eid)})
    if etype == "indicator":
        return _with_side_aliases({**base, **_view_indicator(conn, eid)})
    if etype == "course":
        return _with_side_aliases({**base, **_view_course(conn, eid)})
    if etype == "experiment":
        return _with_side_aliases({**base, **_view_experiment(conn, eid)})
    if etype == "resource":
        return _with_side_aliases({**base, **_view_resource(conn, eid)})
    if etype == "student_work":
        return _with_side_aliases({**base, **_view_student_work(conn, eid)})
    if etype == "artifact":
        return _with_side_aliases({**base, **_view_artifact(conn, eid)})
    if etype == "table":
        return _with_side_aliases({**base, **_view_table(conn, eid)})

    return _with_side_aliases(
        {
            **base,
            "kind": "未知",
            "title": eid,
            "what": "未知对象",
            "standard_text": None,
            "fields": [],
        }
    )


def _view_clause(conn, eid: str) -> dict:
    row = conn.execute("SELECT * FROM standard_clause WHERE clause_id=?", (eid,)).fetchone()
    if not row:
        return {
            "kind": "未知",
            "title": eid,
            "what": "未找到标准条款",
            "standard_text": None,
            "fields": [],
            "upward": [],
            "downward": [],
            "to_standard": [],
            "to_teaching": [],
            "pyramid_levels": [],
            "matrix": None,
            "terminal_up": True,
            "coverage": {"has_teaching_links": False, "reason": "条款不存在"},
        }

    # --- 教学侧关联（真正有数据的映射）---
    grs = conn.execute(
        "SELECT gr_id, code, title, clause_id FROM graduation_requirement WHERE clause_id=?",
        (eid,),
    ).fetchall()
    to_teaching = [
        _node(
            "gr",
            g["gr_id"],
            f"{g['code']} · {g['title']}",
            "毕业要求",
            f"本专业对标准条款 {g['clause_id']} 落成的能力条目（与上方「工程标准」同号不同实体）",
        )
        for g in grs
    ]

    exp_rows = conn.execute(
        """SELECT DISTINCT e.experiment_id, e.code, e.name, e.course_id, c.name AS course_name
           FROM support_relation sr
           JOIN experiment e ON e.experiment_id = sr.from_id
           JOIN course c ON c.course_id = e.course_id
           WHERE sr.relation_type='EXP_SUPPORTS_INDICATOR' AND sr.bind_clause=?
           LIMIT 60""",
        (eid,),
    ).fetchall()
    courses = {}
    for e in exp_rows:
        courses[e["course_id"]] = e["course_name"]
        to_teaching.append(
            _node(
                "experiment",
                e["experiment_id"],
                f"{e['course_name']} / {e['code'] or ''} {e['name']}".strip(),
                "支撑实验",
                f"支撑关系绑定条款 {eid}",
            )
        )
    for cid, cname in courses.items():
        to_teaching.append(_node("course", cid, cname, "相关课程", f"该课程有实验支撑 {eid}"))

    # 软关联：学生过程类条款 ← 有学生产出/评分方案的课程
    soft_notes = []
    if eid in {"4.1.2", "4.1.3"}:
        soft_courses = conn.execute(
            """SELECT DISTINCT c.course_id, c.name,
                      (SELECT COUNT(*) FROM student_work sw WHERE sw.course_id=c.course_id) AS work_n,
                      (SELECT COUNT(*) FROM assessment_scheme a WHERE a.course_id=c.course_id) AS asm_n
               FROM course c
               WHERE EXISTS (SELECT 1 FROM student_work sw WHERE sw.course_id=c.course_id)
                  OR EXISTS (SELECT 1 FROM assessment_scheme a WHERE a.course_id=c.course_id)
               ORDER BY c.name"""
        ).fetchall()
        if eid == "4.1.3" and soft_courses:
            for c in soft_courses:
                to_teaching.append(
                    _node(
                        "course",
                        c["course_id"],
                        c["name"],
                        "过程性证据·课程",
                        f"弱关联：有学生产出{c['work_n']} / 评价方案{c['asm_n']}（对应形成性评价 4.1.3）",
                    )
                )
            soft_notes.append("已按「学生产出/评价方案」把部分课程弱关联到 4.1.3。")
        elif eid == "4.1.2":
            soft_notes.append(
                "4.1.2 侧重思政引领与学业/职业/心理指导制度，当前实验资料包几乎不包含这类材料，因此没有课程硬映射。"
            )
            if soft_courses:
                soft_notes.append(
                    f"库中有 {len(soft_courses)} 门课含过程性材料，更贴近 4.1.3；可先查看 4.1.3。"
                )
                to_teaching.append(
                    _node("clause", "4.1.3", "标准 4.1.3 学习过程跟踪与形成性评价", "相关条款", "同属「学生」章节，现有数据更匹配")
                )

    # 证据类型 / 判定规则（认证侧辅助，不是课程）
    to_standard = []  # 条款已是顶层；放「同章其他条款」方便跳转，而不是假向上
    siblings = conn.execute(
        """SELECT clause_id, title, focus_lab FROM standard_clause
           WHERE chapter=? AND level=2 AND clause_id!=? ORDER BY clause_id""",
        (row["chapter"], eid),
    ).fetchall()
    for s in siblings:
        to_standard.append(
            _node(
                "clause",
                s["clause_id"],
                f"{s['clause_id']} {s['title']}",
                "同章条款",
                "实验高相关" if s["focus_lab"] else "同章节切换",
            )
        )

    # 证据类型字典里绑定本条款的
    evidence_hits = []
    for ev in conn.execute("SELECT evidence_code, name, bind_clauses FROM evidence_type").fetchall():
        try:
            binds = __import__("json").loads(ev["bind_clauses"] or "[]")
        except Exception:
            binds = []
        if eid in binds:
            evidence_hits.append(f"{ev['evidence_code']} {ev['name']}")

    rule_hits = []
    for ru in conn.execute("SELECT rule_id, title, bind_clauses FROM judgment_rule").fetchall():
        try:
            binds = __import__("json").loads(ru["bind_clauses"] or "[]")
        except Exception:
            binds = []
        if eid in binds or any(str(b).startswith(eid) for b in binds):
            rule_hits.append(f"{ru['rule_id']} {ru['title']}")

    to_teaching = _dedupe(to_teaching)
    has_hard = bool(grs or exp_rows or courses)
    has_any_teaching = len([n for n in to_teaching if n["type"] in {"course", "experiment", "gr", "student_work"}]) > 0

    if has_hard:
        reason = f"已找到毕业要求 {len(grs)}、相关课程 {len(courses)}、支撑实验 {len(exp_rows)}。"
    elif has_any_teaching:
        reason = "无硬支撑矩阵映射，但有弱关联/相关条款可供继续查看。"
    else:
        reason = (
            f"当前实验教学数据库尚未把课程/实验映射到 {eid}。"
            "本库导入数据以实验指导书、资源、学生报告为主，主要覆盖 4.3.4/4.3.5、4.4.4、4.6.1、4.7.1 等实验高相关条款；"
            f"「{row['title']}」类条款需要思政/指导制度类材料后才能建立课程关联。"
        )
        # suggest lab-focused clauses
        for tip_id, tip_title in [
            ("4.3.4", "研究"),
            ("4.3.5", "使用现代工具"),
            ("4.4.4", "工程实践与毕业设计（论文）"),
            ("4.6.1", "实验室及实习实训基地"),
            ("4.7.1", "教学过程质量监控与达成评价"),
        ]:
            to_teaching.append(
                _node("clause", tip_id, f"标准 {tip_id} {tip_title}", "建议先看", "现有实验数据在这些条款上有映射")
            )

    if soft_notes:
        reason = reason + " " + " ".join(soft_notes)

    pyramid = [
        {"title": "工程标准（当前）", "nodes": [_node("clause", eid, f"{row['clause_id']} {row['title']}", "当前")]},
        {"title": "同章可切换条款", "nodes": to_standard[:8]},
        {"title": "教学侧关联", "nodes": [n for n in to_teaching if n["type"] in {"gr", "course", "experiment"}][:16]},
    ]

    matrix = _matrix_for_clause(conn, eid, exp_rows) if exp_rows else None

    return {
        "kind": "工程标准条款",
        "title": f"{row['clause_id']} {row['title']}",
        "clause_id": row["clause_id"],
        "what": (
            f"这是 CEEAA-2024 通用标准条款（章节：{row['chapter']}）。"
            "从这里应能看到「有哪些课程/实验在支撑它」；如果没有，会明确说明是数据未映射，而不是导航坏了。"
        ),
        "standard_text": row["text"],
        "fields": [
            {"label": "章节", "value": row["chapter"]},
            {"label": "实验高相关", "value": "是" if row["focus_lab"] else "否"},
            {"label": "证据类型命中", "value": "；".join(evidence_hits) or "（字典中无直接绑定）"},
            {"label": "判定规则命中", "value": "；".join(rule_hits) or "（无）"},
        ],
        # 兼容旧字段
        "upward": to_standard,
        "downward": to_teaching,
        "to_standard": to_standard,
        "to_teaching": to_teaching,
        "pyramid_levels": pyramid,
        "matrix": matrix,
        "terminal_up": True,
        "terminal_down": not has_any_teaching,
        "coverage": {
            "has_teaching_links": has_any_teaching,
            "has_hard_links": has_hard,
            "reason": reason,
            "gr_count": len(grs),
            "course_count": len(courses),
            "experiment_count": len(exp_rows),
        },
    }


def _matrix_for_clause(conn, clause_id: str, exp_rows) -> dict:
    cols = [clause_id]
    rows = []
    cells = {}
    for e in exp_rows[:30]:
        rid = e["experiment_id"]
        rows.append({"id": rid, "label": f"{e['code'] or ''} {e['name']}".strip(), "type": "experiment"})
        hit = conn.execute(
            """SELECT strength FROM support_relation
               WHERE relation_type='EXP_SUPPORTS_INDICATOR' AND from_id=? AND bind_clause=? LIMIT 1""",
            (rid, clause_id),
        ).fetchone()
        if hit:
            cells[f"{rid}||{clause_id}"] = hit["strength"] or "secondary"
    return {"row_header": "实验", "col_header": "标准条款", "rows": rows, "cols": cols, "cells": cells}


def _view_gr(conn, eid: str) -> dict:
    row = conn.execute("SELECT * FROM graduation_requirement WHERE gr_id=?", (eid,)).fetchone()
    if not row:
        return _missing("毕业要求", eid)

    upward = [
        _node("clause", row["clause_id"], f"标准 {row['clause_id']}", "工程标准", "向上：回到国家标准原文（终点）")
    ]
    inds = conn.execute("SELECT * FROM indicator WHERE gr_id=?", (eid,)).fetchall()
    downward = []
    exp_ids = []
    for i in inds:
        for r in conn.execute(
            """SELECT from_id FROM support_relation
               WHERE relation_type='EXP_SUPPORTS_INDICATOR' AND to_id=? LIMIT 30""",
            (i["indicator_id"],),
        ):
            exp_ids.append(r["from_id"])
            downward.append(
                _node(
                    "experiment",
                    r["from_id"],
                    _label(conn, "experiment", r["from_id"]),
                    "支撑实验",
                    "向下",
                )
            )
    courses = {}
    for xid in exp_ids:
        e = conn.execute("SELECT course_id FROM experiment WHERE experiment_id=?", (xid,)).fetchone()
        if e:
            c = conn.execute("SELECT name FROM course WHERE course_id=?", (e["course_id"],)).fetchone()
            if c:
                courses[e["course_id"]] = c["name"]
    for cid, name in courses.items():
        downward.append(_node("course", cid, name, "课程", "向下"))

    downward = _dedupe(downward)
    clause = conn.execute(
        "SELECT title, text FROM standard_clause WHERE clause_id=?", (row["clause_id"],)
    ).fetchone()

    pyramid = [
        {"title": "工程标准（上）", "nodes": upward},
        {"title": "毕业要求（当前）", "nodes": [_node("gr", eid, f"{row['code']} {row['title']}", "当前")]},
        {"title": "课程", "nodes": [_node("course", cid, name, "课程") for cid, name in list(courses.items())[:12]]},
        {
            "title": "实验",
            "nodes": [_node("experiment", x, _label(conn, "experiment", x), "实验") for x in exp_ids[:16]],
        },
    ]

    return {
        "kind": "毕业要求",
        "title": f"{row['clause_id']} {row['title']}（{row['code']}）",
        "clause_id": row["clause_id"],
        "what": "专业对国家标准能力条款的落地条目。向上看标准原文，向下看哪些课程/实验在支撑它。",
        "standard_text": clause["text"] if clause else row["statement"],
        "fields": [
            {"label": "专业编号", "value": row["code"]},
            {"label": "绑定条款", "value": row["clause_id"]},
            {"label": "专业表述", "value": row["statement"]},
        ],
        "upward": upward,
        "downward": downward,
        "pyramid_levels": pyramid,
        "matrix": None,
        "terminal_up": False,
        "terminal_down": False,
    }


def _view_indicator(conn, eid: str) -> dict:
    row = conn.execute("SELECT * FROM indicator WHERE indicator_id=?", (eid,)).fetchone()
    if not row:
        return _missing("指标点", eid)
    gr = conn.execute(
        "SELECT * FROM graduation_requirement WHERE gr_id=?", (row["gr_id"],)
    ).fetchone()
    upward = []
    if gr:
        upward = [
            _node("gr", gr["gr_id"], f"{gr['clause_id']} {gr['title']}", "毕业要求", "向上"),
            _node("clause", gr["clause_id"], f"标准 {gr['clause_id']}", "工程标准", "向上终点"),
        ]
    downward = []
    for r in conn.execute(
        """SELECT from_id FROM support_relation
           WHERE relation_type='EXP_SUPPORTS_INDICATOR' AND to_id=? LIMIT 30""",
        (eid,),
    ):
        downward.append(
            _node("experiment", r["from_id"], _label(conn, "experiment", r["from_id"]), "实验", "向下")
        )
    return {
        "kind": "指标点",
        "title": row["code"],
        "clause_id": gr["clause_id"] if gr else None,
        "what": "把毕业要求拆成可评价的小目标。矩阵里的支撑点通常落到指标点。",
        "standard_text": row["statement"],
        "fields": [{"label": "观测建议", "value": row["measure_hint"] or "（空）"}],
        "upward": upward,
        "downward": _dedupe(downward),
        "pyramid_levels": [
            {"title": "向上", "nodes": upward},
            {"title": "当前指标点", "nodes": [_node("indicator", eid, row["code"], "当前")]},
            {"title": "向下·实验", "nodes": downward[:16]},
        ],
        "matrix": None,
        "terminal_up": False,
        "terminal_down": False,
    }


def _view_course(conn, eid: str) -> dict:
    row = conn.execute("SELECT * FROM course WHERE course_id=?", (eid,)).fetchone()
    if not row:
        return _missing("课程", eid)

    # upward: distinct clauses/grs supported by this course's experiments
    upward = []
    for r in conn.execute(
        """SELECT DISTINCT sr.bind_clause, sr.to_id
           FROM support_relation sr
           JOIN experiment e ON e.experiment_id = sr.from_id
           WHERE e.course_id=? AND sr.relation_type='EXP_SUPPORTS_INDICATOR'""",
        (eid,),
    ):
        if r["bind_clause"]:
            upward.append(_node("clause", r["bind_clause"], f"标准 {r['bind_clause']}", "工程标准", "向上终点"))
        ind = conn.execute(
            """SELECT i.indicator_id, i.code, g.gr_id, g.clause_id, g.title
               FROM indicator i JOIN graduation_requirement g ON g.gr_id=i.gr_id
               WHERE i.indicator_id=?""",
            (r["to_id"],),
        ).fetchone()
        if ind:
            upward.append(
                _node("gr", ind["gr_id"], f"{ind['clause_id']} {ind['title']}", "毕业要求", "向上")
            )
    upward = _dedupe(upward)

    exps = conn.execute(
        "SELECT experiment_id, code, name FROM experiment WHERE course_id=? ORDER BY seq", (eid,)
    ).fetchall()
    ress = conn.execute(
        "SELECT resource_id, name FROM resource WHERE course_id=?", (eid,)
    ).fetchall()
    works = conn.execute(
        "SELECT work_id, student_label, title FROM student_work WHERE course_id=? LIMIT 30",
        (eid,),
    ).fetchall()
    arts = conn.execute(
        """SELECT a.storage_path, a.file_name FROM artifact_link al
           JOIN artifact a ON a.artifact_id=al.artifact_id
           WHERE al.entity_type='course' AND al.entity_id=? LIMIT 30""",
        (eid,),
    ).fetchall()

    downward = (
        [_node("experiment", e["experiment_id"], f"{e['code'] or ''} {e['name']}".strip(), "实验", "向下") for e in exps]
        + [_node("resource", r["resource_id"], r["name"], "资源", "向下") for r in ress]
        + [
            _node("student_work", w["work_id"], w["student_label"] or (w["title"] or "")[:20], "学生产出", "向下")
            for w in works
        ]
        + [_node("artifact", a["storage_path"], a["file_name"], "佐证", "向下") for a in arts]
    )

    # matrix experiments x clauses for this course
    cols = sorted({n["id"] for n in upward if n["type"] == "clause"} or {"4.3.4", "4.3.5"})
    cells = {}
    rows_m = []
    for e in exps:
        rows_m.append(
            {"id": e["experiment_id"], "label": f"{e['code'] or ''} {e['name']}".strip(), "type": "experiment"}
        )
        for cl in cols:
            hit = conn.execute(
                """SELECT strength FROM support_relation
                   WHERE from_id=? AND bind_clause=? AND relation_type='EXP_SUPPORTS_INDICATOR' LIMIT 1""",
                (e["experiment_id"], cl),
            ).fetchone()
            if hit:
                cells[f"{e['experiment_id']}||{cl}"] = hit["strength"] or "secondary"

    pyramid = [
        {"title": "向上·工程标准/毕业要求", "nodes": upward[:12]},
        {"title": "当前·课程", "nodes": [_node("course", eid, row["name"], "当前")]},
        {"title": "向下·实验", "nodes": [_node("experiment", e["experiment_id"], f"{e['code'] or ''} {e['name']}".strip(), "实验") for e in exps[:16]]},
        {"title": "向下·资源/产出/文件", "nodes": downward[len(exps) : len(exps) + 16]},
    ]

    return {
        "kind": "课程",
        "title": row["name"],
        "clause_id": None,
        "what": "课程居中层：向上追溯认证标准，向下展开实验与证据。不会左右横跳造成循环。",
        "standard_text": None,
        "fields": [
            {"label": "课程代码", "value": row["course_code"] or "（缺失）"},
            {"label": "有大纲", "value": "是" if row["has_syllabus"] else "否"},
        ],
        "upward": upward,
        "downward": downward,
        "pyramid_levels": pyramid,
        "matrix": {
            "row_header": "实验",
            "col_header": "标准条款",
            "rows": rows_m,
            "cols": cols,
            "cells": cells,
        },
        "terminal_up": False,
        "terminal_down": False,
    }


def _view_experiment(conn, eid: str) -> dict:
    row = conn.execute("SELECT * FROM experiment WHERE experiment_id=?", (eid,)).fetchone()
    if not row:
        return _missing("实验", eid)
    course = conn.execute(
        "SELECT course_id, name FROM course WHERE course_id=?", (row["course_id"],)
    ).fetchone()

    upward = []
    if course:
        upward.append(_node("course", course["course_id"], course["name"], "课程", "向上"))
    for r in conn.execute(
        """SELECT to_id, bind_clause, strength FROM support_relation
           WHERE from_id=? AND relation_type='EXP_SUPPORTS_INDICATOR'""",
        (eid,),
    ):
        if r["bind_clause"]:
            upward.append(
                _node("clause", r["bind_clause"], f"标准 {r['bind_clause']}", "工程标准", "向上终点")
            )
        ind = conn.execute(
            """SELECT i.indicator_id, i.code, g.gr_id, g.clause_id, g.title
               FROM indicator i JOIN graduation_requirement g ON g.gr_id=i.gr_id
               WHERE i.indicator_id=?""",
            (r["to_id"],),
        ).fetchone()
        if ind:
            upward.append(
                _node("gr", ind["gr_id"], f"{ind['clause_id']} {ind['title']}（{ind['code']}）", "毕业要求", "向上")
            )
    upward = _dedupe(upward)

    downward = []
    for r in conn.execute(
        """SELECT to_id FROM support_relation
           WHERE from_id=? AND relation_type='EXP_USES_RESOURCE'""",
        (eid,),
    ):
        downward.append(
            _node("resource", r["to_id"], _label(conn, "resource", r["to_id"]), "资源", "向下")
        )
    for w in conn.execute(
        "SELECT work_id, student_label FROM student_work WHERE experiment_id=? LIMIT 20", (eid,)
    ):
        downward.append(
            _node("student_work", w["work_id"], w["student_label"] or w["work_id"], "学生产出", "向下")
        )
    for a in conn.execute(
        """SELECT a.storage_path, a.file_name FROM artifact_link al
           JOIN artifact a ON a.artifact_id=al.artifact_id
           WHERE al.entity_type='experiment' AND al.entity_id=?""",
        (eid,),
    ):
        downward.append(_node("artifact", a["storage_path"], a["file_name"], "佐证", "向下·底层"))

    cols = sorted({n["id"] for n in upward if n["type"] == "clause"} or {"4.3.4", "4.3.5"})
    cells = {}
    for cl in cols:
        hit = conn.execute(
            """SELECT strength FROM support_relation
               WHERE from_id=? AND bind_clause=? AND relation_type='EXP_SUPPORTS_INDICATOR' LIMIT 1""",
            (eid, cl),
        ).fetchone()
        if hit:
            cells[f"{eid}||{cl}"] = hit["strength"] or "secondary"

    title = f"{row['code'] or ''} {row['name']}".strip()
    current = _node("experiment", eid, title, "当前")
    pyramid = _layered_upward_pyramid(upward, current=current, downward=downward)

    return {
        "kind": "实验项目",
        "title": title,
        "clause_id": next((n["id"] for n in upward if n["type"] == "clause"), "4.4.4"),
        "what": "实验是教学执行单元。向上追溯它证明哪条认证标准；向下查看资源与学生证据。到达标准条款后不能再往上绕回造成循环。",
        "standard_text": None,
        "fields": [
            {"label": "来源文件", "value": row["source_file_hint"] or "（空）"},
            {"label": "所属课程", "value": course["name"] if course else ""},
        ],
        "upward": upward,
        "downward": _dedupe(downward),
        "pyramid_levels": pyramid,
        "matrix": {
            "row_header": "本实验",
            "col_header": "标准条款",
            "rows": [{"id": eid, "label": title, "type": "experiment"}],
            "cols": cols,
            "cells": cells,
        },
        "terminal_up": False,
        "terminal_down": len(downward) == 0,
    }


def _view_resource(conn, eid: str) -> dict:
    row = conn.execute("SELECT * FROM resource WHERE resource_id=?", (eid,)).fetchone()
    if not row:
        return _missing("资源", eid)
    upward = []
    if row["course_id"]:
        upward.append(
            _node("course", row["course_id"], _label(conn, "course", row["course_id"]), "课程", "向上")
        )
    for r in conn.execute(
        """SELECT DISTINCT sr.bind_clause FROM support_relation sr
           JOIN support_relation use ON use.from_id = sr.from_id
           WHERE use.relation_type='EXP_USES_RESOURCE' AND use.to_id=?
             AND sr.relation_type='EXP_SUPPORTS_INDICATOR' AND sr.bind_clause IS NOT NULL""",
        (eid,),
    ):
        upward.append(_node("clause", r["bind_clause"], f"标准 {r['bind_clause']}", "工程标准", "向上终点"))
    # 同层实验不放入 upward（避免同层横跳）；只在金字塔里展示上下文
    related_exps = []
    for r in conn.execute(
        """SELECT from_id FROM support_relation
           WHERE relation_type='EXP_USES_RESOURCE' AND to_id=?""",
        (eid,),
    ):
        related_exps.append(
            _node("experiment", r["from_id"], _label(conn, "experiment", r["from_id"]), "相关实验", "若要看实验请改以实验为起点向上追溯")
        )
    upward = _dedupe(upward)
    return {
        "kind": "教学资源",
        "title": row["name"],
        "clause_id": "4.6.1",
        "what": "资源本身通常是底层支撑。向上经实验/课程追溯到标准；一般不再向下。",
        "standard_text": None,
        "fields": [{"label": "类型", "value": row["resource_type"]}],
        "upward": upward,
        "downward": [],
        "pyramid_levels": [
            {"title": "向上·课程/标准", "nodes": upward[:12]},
            {"title": "当前·资源", "nodes": [_node("resource", eid, row["name"], "当前")]},
            {"title": "相关实验（上下文，不作为同层跳转）", "nodes": related_exps[:12]},
        ],
        "matrix": None,
        "terminal_up": False,
        "terminal_down": True,
    }


def _view_student_work(conn, eid: str) -> dict:
    row = conn.execute("SELECT * FROM student_work WHERE work_id=?", (eid,)).fetchone()
    if not row:
        return _missing("学生产出", eid)
    upward = []
    if row["experiment_id"]:
        upward.append(
            _node("experiment", row["experiment_id"], _label(conn, "experiment", row["experiment_id"]), "实验", "向上")
        )
    if row["course_id"]:
        upward.append(
            _node("course", row["course_id"], _label(conn, "course", row["course_id"]), "课程", "向上")
        )
    # climb to clauses via experiment
    if row["experiment_id"]:
        for r in conn.execute(
            """SELECT DISTINCT bind_clause FROM support_relation
               WHERE from_id=? AND relation_type='EXP_SUPPORTS_INDICATOR' AND bind_clause IS NOT NULL""",
            (row["experiment_id"],),
        ):
            upward.append(_node("clause", r["bind_clause"], f"标准 {r['bind_clause']}", "工程标准", "向上终点"))
    upward = _dedupe(upward)
    downward = []
    for a in conn.execute(
        """SELECT a.storage_path, a.file_name FROM artifact_link al
           JOIN artifact a ON a.artifact_id=al.artifact_id
           WHERE al.entity_type='student_work' AND al.entity_id=?""",
        (eid,),
    ):
        downward.append(_node("artifact", a["storage_path"], a["file_name"], "佐证文件", "向下底层"))
    current = _node("student_work", eid, row["student_label"] or row["title"] or "产出", "当前")
    return {
        "kind": "学生产出",
        "title": row["title"] or row["work_id"],
        "clause_id": "4.1.3",
        "what": "过程性证据。向上追溯它属于哪次实验/哪条标准；向下只到文件。",
        "standard_text": None,
        "fields": [{"label": "学生", "value": row["student_label"] or ""}],
        "upward": upward,
        "downward": downward,
        "pyramid_levels": _layered_upward_pyramid(upward, current=current, downward=downward),
        "matrix": None,
        "terminal_up": False,
        "terminal_down": len(downward) == 0,
    }


def _view_artifact(conn, eid: str) -> dict:
    row = conn.execute(
        "SELECT * FROM artifact WHERE storage_path=? OR file_name=?", (eid, eid)
    ).fetchone()
    if not row:
        return _missing("佐证文件", eid)
    direct = []
    for al in conn.execute(
        "SELECT entity_type, entity_id, role FROM artifact_link WHERE artifact_id=?",
        (row["artifact_id"],),
    ):
        et = al["entity_type"]
        if et in {"course", "experiment", "student_work", "resource"}:
            kind_map = {
                "course": "课程",
                "experiment": "实验",
                "student_work": "学生产出",
                "resource": "资源",
            }
            direct.append(
                _node(
                    et,
                    al["entity_id"],
                    _label(conn, et, al["entity_id"]),
                    kind_map.get(et, f"挂载·{al['role']}"),
                    "向上",
                )
            )
    upward = _enrich_artifact_chain(conn, direct)
    current = _node("artifact", row["storage_path"], row["file_name"], "当前")
    return {
        "kind": "佐证文件",
        "title": row["file_name"],
        "clause_id": next((n["id"] for n in upward if n["type"] == "clause"), None),
        "what": "证据层最底部。向上按「标准 → 课程 → 实验/产出 → 文件」分层回溯，不能再往下。",
        "standard_text": None,
        "fields": [
            {"label": "证据编码", "value": row["evidence_code"] or "（空）"},
            {"label": "路径", "value": row["storage_path"]},
        ],
        "upward": upward,
        "downward": [],
        "pyramid_levels": _layered_upward_pyramid(upward, current=current),
        "matrix": None,
        "terminal_up": False,
        "terminal_down": True,
    }


def _view_table(conn, eid: str) -> dict:
    from .serve_data import TABLE_META

    meta = next((t for t in TABLE_META if t["name"] == eid), None)
    if not meta:
        return _missing("数据表", eid)
    count = 0
    try:
        count = conn.execute(f"SELECT COUNT(*) c FROM {eid}").fetchone()["c"]
    except sqlite3.Error:
        pass
    return {
        "kind": "数据库表",
        "title": meta["name"],
        "clause_id": None,
        "what": meta["meaning"] + "（库表说明页，与认证追溯链分开，不会串进课程循环。）",
        "standard_text": f"对应标准：{meta['standard']}",
        "fields": [
            {"label": "记录数", "value": str(count)},
            {"label": "字段", "value": "；".join(f["name"] for f in meta["fields"])},
        ],
        "upward": [],
        "downward": [],
        "pyramid_levels": [],
        "matrix": None,
        "terminal_up": True,
        "terminal_down": True,
    }


def _missing(kind: str, eid: str) -> dict:
    return {
        "kind": kind,
        "title": eid,
        "what": f"未找到{kind}",
        "standard_text": None,
        "fields": [],
        "upward": [],
        "downward": [],
        "pyramid_levels": [],
        "matrix": None,
        "terminal_up": True,
        "terminal_down": True,
    }


def _dedupe(nodes: list[dict]) -> list[dict]:
    seen = set()
    out = []
    for n in nodes:
        key = (n.get("type"), n.get("id"))
        if key in seen:
            continue
        seen.add(key)
        out.append(n)
    return out


def _kind_label(n: dict) -> str:
    t = n.get("type") or ""
    return {
        "clause": "工程标准",
        "gr": "毕业要求",
        "indicator": "指标点",
        "course": "课程",
        "experiment": "实验",
        "resource": "资源",
        "student_work": "学生产出",
        "artifact": "佐证文件",
    }.get(t, n.get("kind") or t)


def _layered_upward_pyramid(
    upward: list[dict],
    *,
    current: dict,
    downward: list[dict] | None = None,
) -> list[dict]:
    """把混在一起的 upward 拆成：标准/毕要 → 课程 → 实验层 → 当前 → 向下。"""
    up = _dedupe(upward)
    std = [n for n in up if n.get("type") in {"clause", "gr", "indicator"}]
    courses = [n for n in up if n.get("type") == "course"]
    mid = [n for n in up if n.get("type") in {"experiment", "resource", "student_work"}]
    other = [
        n
        for n in up
        if n.get("type") not in {"clause", "gr", "indicator", "course", "experiment", "resource", "student_work"}
    ]
    levels: list[dict] = []
    if std:
        levels.append({"title": "工程标准 / 毕业要求", "nodes": std})
    if courses:
        levels.append({"title": "课程", "nodes": courses})
    if mid:
        levels.append({"title": "实验 / 产出 / 资源", "nodes": mid})
    if other:
        levels.append({"title": "其他关联", "nodes": other})
    levels.append({"title": f"当前·{_kind_label(current)}", "nodes": [current]})
    down = _dedupe(downward or [])
    if down:
        levels.append({"title": "向下·证据与材料", "nodes": down[:20]})
    return levels


def _clauses_for_experiment(conn: sqlite3.Connection, experiment_id: str) -> list[dict]:
    nodes = []
    for r in conn.execute(
        """SELECT DISTINCT bind_clause FROM support_relation
           WHERE from_id=? AND relation_type='EXP_SUPPORTS_INDICATOR' AND bind_clause IS NOT NULL""",
        (experiment_id,),
    ):
        nodes.append(
            _node("clause", r["bind_clause"], f"标准 {r['bind_clause']}", "工程标准", "向上终点")
        )
    return nodes


def _course_node_for_experiment(conn: sqlite3.Connection, experiment_id: str) -> dict | None:
    row = conn.execute(
        """SELECT c.course_id, c.name FROM experiment e
           JOIN course c ON c.course_id=e.course_id
           WHERE e.experiment_id=?""",
        (experiment_id,),
    ).fetchone()
    if not row:
        return None
    return _node("course", row["course_id"], row["name"], "课程", "向上")


def _enrich_artifact_chain(conn: sqlite3.Connection, direct: list[dict]) -> list[dict]:
    """从文件直挂节点补齐课程、标准，便于分层。"""
    out = list(direct)
    for n in list(direct):
        if n["type"] == "experiment":
            c = _course_node_for_experiment(conn, n["id"])
            if c:
                out.append(c)
            out.extend(_clauses_for_experiment(conn, n["id"]))
        elif n["type"] == "student_work":
            w = conn.execute(
                "SELECT course_id, experiment_id FROM student_work WHERE work_id=?",
                (n["id"],),
            ).fetchone()
            if not w:
                continue
            if w["course_id"]:
                out.append(
                    _node(
                        "course",
                        w["course_id"],
                        _label(conn, "course", w["course_id"]),
                        "课程",
                        "向上",
                    )
                )
            if w["experiment_id"]:
                out.append(
                    _node(
                        "experiment",
                        w["experiment_id"],
                        _label(conn, "experiment", w["experiment_id"]),
                        "实验",
                        "向上",
                    )
                )
                out.extend(_clauses_for_experiment(conn, w["experiment_id"]))
        elif n["type"] == "resource":
            # 资源若挂在实验上，可经 support_relation 反查
            for r in conn.execute(
                """SELECT from_id FROM support_relation
                   WHERE to_id=? AND relation_type='EXP_USES_RESOURCE' LIMIT 8""",
                (n["id"],),
            ):
                out.append(
                    _node(
                        "experiment",
                        r["from_id"],
                        _label(conn, "experiment", r["from_id"]),
                        "实验",
                        "向上",
                    )
                )
                c = _course_node_for_experiment(conn, r["from_id"])
                if c:
                    out.append(c)
                out.extend(_clauses_for_experiment(conn, r["from_id"]))
    return _dedupe(out)
