"""从工程标准条款出发的关系图谱（标准 → 毕业要求 → 技能 → 课程 → 实验/知识点 → 资源）。"""

from __future__ import annotations

import sqlite3


def build_clause_graph(conn: sqlite3.Connection, clause_id: str, max_exps: int = 24) -> dict:
    """以一条标准条款为根，展开教学支撑树（显性包含技能与知识点）。"""
    clause = conn.execute(
        "SELECT clause_id, title, chapter, text, focus_lab FROM standard_clause WHERE clause_id=?",
        (clause_id,),
    ).fetchone()
    if not clause:
        return {"error": "clause not found", "clause_id": clause_id}

    nodes: dict[str, dict] = {}
    edges: list[dict] = []

    def add_node(ntype: str, nid: str, label: str, layer: int, meta: dict | None = None) -> str:
        key = f"{ntype}:{nid}"
        if key not in nodes:
            nodes[key] = {
                "key": key,
                "type": ntype,
                "id": nid,
                "label": label,
                "layer": layer,
                "meta": meta or {},
            }
        return key

    def add_edge(src: str, dst: str, relation: str) -> None:
        edges.append({"from": src, "to": dst, "relation": relation})

    root = add_node(
        "clause",
        clause["clause_id"],
        f"{clause['clause_id']} {clause['title']}",
        0,
        {"chapter": clause["chapter"], "focus_lab": bool(clause["focus_lab"])},
    )

    grs = conn.execute(
        "SELECT gr_id, code, title, clause_id FROM graduation_requirement WHERE clause_id=?",
        (clause_id,),
    ).fetchall()
    for g in grs:
        gk = add_node("gr", g["gr_id"], f"{g['code']} {g['title']}", 1)
        add_edge(root, gk, "落地为")

    # 技能：挂在毕业要求旁（题目主线「技能」节点）
    skills = conn.execute(
        """SELECT skill_id, name, category FROM skill
           ORDER BY name LIMIT 10"""
    ).fetchall()
    skill_keys = []
    for sk in skills:
        skk = add_node("skill", sk["skill_id"], sk["name"], 2, {"category": sk["category"]})
        skill_keys.append(skk)
        if grs:
            add_edge(f"gr:{grs[0]['gr_id']}", skk, "能力技能")
        else:
            add_edge(root, skk, "能力技能")

    exp_rows = conn.execute(
        """SELECT DISTINCT e.experiment_id, e.code, e.name, e.course_id, c.name AS course_name
           FROM support_relation sr
           JOIN experiment e ON e.experiment_id = sr.from_id
           JOIN course c ON c.course_id = e.course_id
           WHERE sr.relation_type='EXP_SUPPORTS_INDICATOR' AND sr.bind_clause=?
           ORDER BY c.name, e.code
           LIMIT ?""",
        (clause_id, max_exps),
    ).fetchall()

    course_keys: dict[str, str] = {}
    for e in exp_rows:
        ck = course_keys.get(e["course_id"])
        if not ck:
            ck = add_node("course", e["course_id"], e["course_name"], 3)
            course_keys[e["course_id"]] = ck
            if skill_keys:
                add_edge(skill_keys[0], ck, "课程承载")
            elif grs:
                for g in grs:
                    add_edge(f"gr:{g['gr_id']}", ck, "课程支撑")
            else:
                add_edge(root, ck, "课程支撑")
        ek = add_node(
            "experiment",
            e["experiment_id"],
            f"{e['code'] or ''} {e['name']}".strip(),
            4,
        )
        add_edge(ck, ek, "含实验")

    # 知识点：与实验同层，服务 4.3.1 / 课程知识链
    kp_count = 0
    for cid, ck in list(course_keys.items())[:8]:
        kps = conn.execute(
            """SELECT kp_id, name, related_clause FROM knowledge_point
               WHERE course_id=? ORDER BY name LIMIT 6""",
            (cid,),
        ).fetchall()
        for kp in kps:
            kk = add_node(
                "knowledge",
                kp["kp_id"],
                kp["name"],
                4,
                {"related_clause": kp["related_clause"]},
            )
            add_edge(ck, kk, "知识点")
            kp_count += 1

    # 教学资源 + 佐证
    res_count = 0
    for cid, ck in list(course_keys.items())[:8]:
        resources = conn.execute(
            """SELECT resource_id, name, resource_type FROM resource
               WHERE course_id=? ORDER BY name LIMIT 4""",
            (cid,),
        ).fetchall()
        for r in resources:
            rk = add_node("resource", r["resource_id"], r["name"], 5, {"rtype": r["resource_type"]})
            add_edge(ck, rk, "教学资源")
            res_count += 1
        arts = conn.execute(
            """SELECT a.storage_path, a.file_name FROM artifact_link al
               JOIN artifact a ON a.artifact_id=al.artifact_id
               WHERE al.entity_type='course' AND al.entity_id=?
               ORDER BY a.file_name LIMIT 3""",
            (cid,),
        ).fetchall()
        for a in arts:
            ak = add_node("artifact", a["storage_path"], a["file_name"], 5)
            add_edge(ck, ak, "佐证")

    layers = [
        {"layer": 0, "title": "工程标准", "hint": "认证根基"},
        {"layer": 1, "title": "毕业要求", "hint": "能力目标"},
        {"layer": 2, "title": "技能", "hint": "题目主线·能力技能"},
        {"layer": 3, "title": "课程", "hint": "教学载体"},
        {"layer": 4, "title": "实验 / 知识点", "hint": "活动 + 知识"},
        {"layer": 5, "title": "资源 / 佐证", "hint": "条件与证据"},
    ]
    for lv in layers:
        lv["nodes"] = [n for n in nodes.values() if n["layer"] == lv["layer"]]

    has_teaching = any(n["type"] in {"course", "experiment"} for n in nodes.values())
    reason = (
        f"从 {clause_id} 展开：毕业要求 {len(grs)}、技能 {len(skills)}、"
        f"课程 {len(course_keys)}、实验 {len(exp_rows)}、知识点 {kp_count}、资源 {res_count}。"
        if has_teaching
        else (
            f"{clause_id} 暂无课程/实验硬映射。"
            "本库实验数据主要落在 4.3.4、4.3.5、4.4.4 等条款；可先选这些条款看完整链路。"
        )
    )

    tips = [
        dict(r)
        for r in conn.execute(
            """SELECT clause_id, title FROM standard_clause
               WHERE level=2 AND focus_lab=1 ORDER BY clause_id LIMIT 12"""
        ).fetchall()
    ]

    return {
        "clause_id": clause_id,
        "title": f"{clause['clause_id']} {clause['title']}",
        "standard_text": clause["text"],
        "root": nodes[root],
        "nodes": list(nodes.values()),
        "edges": edges,
        "layers": layers,
        "chain_legend": "标准 → 毕业要求 → 技能 → 课程 → 实验/知识点 → 资源/佐证",
        "coverage": {
            "has_teaching_links": has_teaching,
            "gr_count": len(grs),
            "skill_count": len(skills),
            "course_count": len(course_keys),
            "experiment_count": len(exp_rows),
            "knowledge_count": kp_count,
            "resource_count": res_count,
            "reason": reason,
        },
        "suggested_clauses": tips,
    }
