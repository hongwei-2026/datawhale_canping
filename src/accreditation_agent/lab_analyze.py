"""实验图谱库上的标准驱动分析（E0/E1/E2 + 结论先行结构）。"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .db import ROOT, connect
from .lab_import import DEFAULT_DB

# 实验室景默认可评条款：覆盖权重画像 lab-support 中的叶子条款。
# 说明：不是「专业认证全 7 章一次打完」，而是实验教学相关条款一起评、一起加权；
# 某课未声称支撑的毕业要求子项可为「未纳入」（不进加权），一旦补材料并建立映射则入分重算。
FOCUS_CLAUSES = [
    # 毕业要求（实验最常支撑 + 其余子项可映射后入分）
    "4.3.1",
    "4.3.2",
    "4.3.3",
    "4.3.4",
    "4.3.5",
    "4.3.6",
    "4.3.7",
    "4.3.8",
    "4.3.9",
    "4.3.10",
    "4.3.11",
    # 课程体系 / 实践
    "4.4.1",
    "4.4.3",
    "4.4.4",
    # 支持条件
    "4.6.1",
    "4.6.2",
    # 持续改进 / 过程
    "4.7.1",
    "4.1.3",
]

EVIDENCE_LABEL = {
    "E0": "无法判定",
    "E1": "可做支撑诊断",
    "E2": "可谈达成证据",
}

# 每门课稳定专属色（热力图格底色 / 金字塔 / 卡片左边条）
COURSE_COLOR_PALETTE = [
    "#2E6B6B",
    "#4A7C59",
    "#5B6B7D",
    "#B8734A",
    "#C4A35A",
    "#6B5B4F",
    "#3D5A80",
    "#7A6B5C",
]


def _course_color(index: int) -> str:
    return COURSE_COLOR_PALETTE[index % len(COURSE_COLOR_PALETTE)]


def score_to_color(score: float | None) -> str:
    """按总评分/达成指数配色：绿高、琥珀中、红低、灰无法判定。"""
    if score is None or score < 0:
        return "#8A9690"
    if score >= 75:
        return "#2F6F4E"  # 高
    if score >= 55:
        return "#B7791F"  # 中
    if score >= 35:
        return "#C05621"  # 偏低
    return "#9B2C2C"  # 低


def _concrete_inventory(ctx: dict) -> dict:
    """精确到实验编号/文件名的材料清单。"""
    exps = [
        {
            "id": e["experiment_id"],
            "code": e.get("code") or "",
            "name": e["name"],
            "label": f"{e.get('code') or ''} {e['name']}".strip(),
        }
        for e in ctx["experiments"][:20]
    ]
    files = [
        {
            "name": a.get("file_name") or "",
            "evidence_code": a.get("evidence_code") or "",
            "entity_type": a.get("entity_type") or "",
            "entity_id": a.get("entity_id") or "",
        }
        for a in ctx["artifacts"][:40]
    ]
    resources = [
        {"name": r["name"], "type": r.get("resource_type") or ""} for r in ctx["resources"][:15]
    ]
    return {
        "experiments": exps,
        "files": files,
        "resources": resources,
        "student_works": len(ctx["works"]),
        "assessments": [a.get("name") or a.get("method") or "scheme" for a in ctx["assessments"][:8]],
    }


def _file_names_for_exps(ctx: dict, exp_ids: list[str], limit: int = 8) -> list[str]:
    names: list[str] = []
    idset = set(exp_ids)
    for a in ctx["artifacts"]:
        if a.get("entity_type") == "experiment" and a.get("entity_id") in idset:
            fn = a.get("file_name") or ""
            if fn and fn not in names:
                names.append(fn)
        if len(names) >= limit:
            return names
    for a in ctx["artifacts"]:
        fn = a.get("file_name") or ""
        if fn and fn not in names:
            names.append(fn)
        if len(names) >= limit:
            break
    return names


def _exp_labels(ctx: dict, exp_ids: list[str], limit: int = 6) -> list[str]:
    out = []
    idset = set(exp_ids)
    for e in ctx["experiments"]:
        if e["experiment_id"] in idset:
            out.append(f"{e.get('code') or ''} {e['name']}".strip())
        if len(out) >= limit:
            break
    return out


@dataclass
class Reason:
    reason_id: str
    title: str
    detail: str
    evidence: list[str] = field(default_factory=list)
    optimize: str = ""
    viz: dict[str, Any] = field(default_factory=dict)
    content_hits: list[dict] = field(default_factory=list)
    method: str = "structure_rule"  # structure_rule | content_signal | mapping


# 从文件名/实验名/资源名抽取的内容信号（当前阶段：结构化+文本线索；全文 AI 解析后续接入）
CLAUSE_CONTENT_KEYWORDS = {
    "4.3.4": ["实验", "数据", "分析", "测量", "采样", "采集", "仿真", "测试", "结果", "ADC", "捕获"],
    "4.3.5": ["软件", "仿真", "Verilog", "工具", "仪器", "Multisim", "Keil", "FPGA", "STM32", "Arduino", "Icarus"],
    "4.4.4": ["实验", "实践", "实训", "项目", "指导书"],
    "4.6.1": ["实验室", "设备", "安全", "仪器", "基地", "清单"],
    "4.7.1": ["评价", "考核", "达成", "评分", "目标", "大纲"],
    "4.1.3": ["报告", "作业", "过程", "平时", "形成性", "学生"],
}


@dataclass
class IndicatorResult:
    clause_id: str
    title: str
    chapter: str
    text: str
    evidence_level: str  # E0 E1 E2
    status: str  # 无法判定 / 弱支撑 / 材料缺口 / 支撑充分 / 未纳入
    score: float  # 0-100 展示分；E0 为 None 用 -1
    weight: float
    weighted_score: float
    headline: str
    reasons: list[Reason] = field(default_factory=list)
    optimize: list[str] = field(default_factory=list)
    viz: dict[str, Any] = field(default_factory=dict)
    in_scope: bool = True


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_profile(conn: sqlite3.Connection, profile_id: str) -> dict:
    row = conn.execute(
        "SELECT * FROM weight_profile WHERE profile_id=?", (profile_id,)
    ).fetchone()
    if not row:
        raise ValueError(f"权重方案不存在: {profile_id}")
    return {
        "profile_id": row["profile_id"],
        "scene": row["scene"],
        "version": row["version"],
        "weights": json.loads(row["weights_json"]),
        "clause_group_map": json.loads(row["clause_group_map_json"]),
    }


def _clause_weight(profile: dict, clause_id: str) -> float:
    weights = profile["weights"]
    group_map = profile["clause_group_map"]
    for group, members in group_map.items():
        if clause_id in members or any(clause_id.startswith(m + ".") for m in members if m.count(".") < 2):
            if clause_id in members:
                return float(weights.get(group, 0.0))
        if group == "4.3" and clause_id.startswith("4.3."):
            return float(weights.get("4.3", 0.0))
    # chapter fallbacks in full-program profile
    for group, members in group_map.items():
        if clause_id in members:
            return float(weights.get(group, 0.0))
    return float(weights.get("other", 0.03))


def _course_context(conn: sqlite3.Connection, course_id: str) -> dict:
    course = conn.execute("SELECT * FROM course WHERE course_id=?", (course_id,)).fetchone()
    if not course:
        raise ValueError(f"课程不存在: {course_id}")

    exps = conn.execute(
        "SELECT * FROM experiment WHERE course_id=? ORDER BY seq, code", (course_id,)
    ).fetchall()
    resources = conn.execute(
        "SELECT * FROM resource WHERE course_id=?", (course_id,)
    ).fetchall()
    works = conn.execute(
        "SELECT * FROM student_work WHERE course_id=?", (course_id,)
    ).fetchall()
    assesses = conn.execute(
        "SELECT * FROM assessment_scheme WHERE course_id=?", (course_id,)
    ).fetchall()
    objectives = conn.execute(
        "SELECT * FROM course_objective WHERE course_id=?", (course_id,)
    ).fetchall()

    rels = conn.execute(
        """SELECT sr.* FROM support_relation sr
           JOIN experiment e ON e.experiment_id = sr.from_id
           WHERE e.course_id=? AND sr.relation_type='EXP_SUPPORTS_INDICATOR'""",
        (course_id,),
    ).fetchall()

    bind_clauses: dict[str, list[str]] = {}
    for r in rels:
        cid = r["bind_clause"] or ""
        if not cid:
            continue
        bind_clauses.setdefault(cid, []).append(r["from_id"])

    arts = conn.execute(
        """SELECT a.*, al.entity_type, al.entity_id, al.role
           FROM artifact_link al
           JOIN artifact a ON a.artifact_id = al.artifact_id
           WHERE (al.entity_type='course' AND al.entity_id=?)
              OR (al.entity_type='experiment' AND al.entity_id IN
                  (SELECT experiment_id FROM experiment WHERE course_id=?))""",
        (course_id, course_id),
    ).fetchall()

    evidence_codes = {a["evidence_code"] for a in arts if a["evidence_code"]}
    guide_n = sum(1 for a in arts if (a["evidence_code"] or "") in {"E-LAB-GUIDE", "E-LAB"} or "指导" in (a["file_name"] or ""))
    data_n = sum(1 for a in arts if "数据" in (a["file_name"] or "") or "分析" in (a["file_name"] or ""))

    # 内容线索池：实验名、资源名、文件名
    content_corpus = []
    for e in exps:
        content_corpus.append({"source": "experiment", "name": e["name"], "id": e["experiment_id"], "extra": e["code"] or ""})
    for r in resources:
        content_corpus.append({"source": "resource", "name": r["name"], "id": r["resource_id"], "extra": r["resource_type"] or ""})
    for a in arts:
        content_corpus.append(
            {
                "source": "artifact",
                "name": a["file_name"],
                "id": a["artifact_id"],
                "extra": a["evidence_code"] or "",
            }
        )
    for w in works:
        content_corpus.append(
            {
                "source": "student_work",
                "name": w["title"] or w["work_type"] or "work",
                "id": w["work_id"],
                "extra": "",
            }
        )

    return {
        "course": dict(course),
        "experiments": [dict(e) for e in exps],
        "resources": [dict(r) for r in resources],
        "works": [dict(w) for w in works],
        "assessments": [dict(a) for a in assesses],
        "objectives": [dict(o) for o in objectives],
        "relations": [dict(r) for r in rels],
        "bind_clauses": bind_clauses,
        "artifacts": [dict(a) for a in arts],
        "evidence_codes": evidence_codes,
        "guide_n": guide_n,
        "data_n": data_n,
        "content_corpus": content_corpus,
    }


def _content_hits_for_clause(ctx: dict, clause_id: str, limit: int = 8) -> list[dict]:
    keys = CLAUSE_CONTENT_KEYWORDS.get(clause_id, [])
    hits = []
    for item in ctx.get("content_corpus") or []:
        text = f"{item.get('name','')} {item.get('extra','')}"
        matched = [k for k in keys if k.lower() in text.lower() or k in text]
        if matched:
            hits.append(
                {
                    "source": item["source"],
                    "name": item["name"],
                    "signals": matched[:4],
                    "id": item.get("id"),
                }
            )
        if len(hits) >= limit:
            break
    return hits


def _describe_hits(hits: list[dict]) -> str:
    if not hits:
        return "未在实验名/资源名/文件名中检索到与本条款关键词匹配的内容线索（当前为结构化+文件名解析，尚未做全文 PDF 语义解析）。"
    parts = []
    for h in hits[:5]:
        parts.append(f"「{h['name']}」({h['source']})←信号[{'、'.join(h['signals'])}]")
    more = f"；另有 {len(hits)-5} 条" if len(hits) > 5 else ""
    return "内容解析命中：" + "；".join(parts) + more + "。判定仍以认证规则+库表事实为主，内容信号用于增强可解释性。"


def _eval_clause(conn: sqlite3.Connection, ctx: dict, clause_id: str, weight: float) -> IndicatorResult:
    row = conn.execute(
        "SELECT clause_id, title, chapter, text FROM standard_clause WHERE clause_id=?",
        (clause_id,),
    ).fetchone()
    title = row["title"] if row else clause_id
    chapter = row["chapter"] if row else ""
    text = row["text"] if row else ""

    mapped_exps = ctx["bind_clauses"].get(clause_id, [])
    exp_n = len(ctx["experiments"])
    res_n = len(ctx["resources"])
    work_n = len(ctx["works"])
    assess_n = len(ctx["assessments"])
    guide_n = ctx["guide_n"]

    reasons: list[Reason] = []
    optimize: list[str] = []
    evidence_level = "E0"
    status = "无法判定"
    score = -1.0
    headline = ""

    def add_reason(rid, title_, detail, evidence=None, optimize_hint="", viz=None, content_hits=None, method="structure_rule"):
        reasons.append(
            Reason(
                reason_id=rid,
                title=title_,
                detail=detail,
                evidence=evidence or [],
                optimize=optimize_hint,
                viz=viz or {},
                content_hits=content_hits or [],
                method=method,
            )
        )

    content_hits = _content_hits_for_clause(ctx, clause_id)
    content_note = _describe_hits(content_hits)

    # --- clause-specific logic ---
    if clause_id == "4.4.4":
        # 工程实践：实验课应有实验项目
        if exp_n == 0:
            evidence_level, status, score = "E0", "无法判定", -1
            headline = "本课无实验项目，无法按 4.4.4 评价实践环节支撑。"
            add_reason(
                "r1",
                "缺少实验项目实体",
                "对照 CEEAA 4.4.4：工程实践需可观察的实践环节。数据库 experiment=0，无项目则无法证明实践落实。"
                + content_note,
                evidence=["experiment.count=0", f"content_hits={len(content_hits)}"],
                optimize_hint="在课程材料中补充实验项目目录与指导书并重新导入。",
                viz={"type": "count", "label": "实验项目数", "value": 0, "threshold": 1},
                content_hits=content_hits,
            )
            optimize.append("请补交：至少一份《实验指导书》（含目的、步骤、数据记录表）。")
        else:
            evidence_level = "E1" if work_n == 0 and assess_n == 0 else "E2"
            status = "支撑充分" if evidence_level == "E2" else "弱支撑"
            score = 85.0 if evidence_level == "E2" else 62.0
            # 内容信号加分（封顶）
            if content_hits and score >= 0:
                score = min(92.0, score + min(8.0, len(content_hits) * 1.5))
            exp_names = [e["name"] for e in ctx["experiments"][:6]]
            exp_labels = [f"{e.get('code') or ''} {e['name']}".strip() for e in ctx["experiments"][:8]]
            file_samples = [a.get("file_name") for a in ctx["artifacts"][:6] if a.get("file_name")]
            headline = (
                f"本课有 {exp_n} 个实验项目，对 4.4.4 具备教学载体；"
                + ("过程/评价证据仍不足，仅能做支撑诊断。" if evidence_level == "E1" else "已有过程或评价证据，可进一步谈达成。")
            )
            add_reason(
                "r1",
                "实验项目已入库（结构化事实）",
                f"对照 CEEAA-2024 条款 4.4.4：本课入库实验 {exp_n} 个，具体包括："
                f"{'；'.join(exp_labels)}。"
                f"配套文件示例：{'；'.join(file_samples) if file_samples else '（暂无 artifact 文件）'}。"
                f"规则：实践类课程须有实验实体 → 通过。{content_note}",
                evidence=[f"experiment.count={exp_n}"] + exp_labels[:4] + file_samples[:3],
                viz={"type": "count", "label": "实验项目数", "value": exp_n, "threshold": 1},
                content_hits=content_hits,
                method="structure_rule",
            )
            if work_n == 0:
                add_reason(
                    "r2",
                    "缺少学生过程产出（达成证据链断裂）",
                    "4.4.4 不仅要有实践安排，还需要学生完成证据。当前 student_work=0，"
                    "因此达成度只能停在「有教学安排」，不能升到「学生已达成」。"
                    + content_note,
                    evidence=["student_work.count=0"],
                    optimize_hint="上传实验报告/过程性作业样本。",
                    viz={"type": "count", "label": "学生产出", "value": 0, "threshold": 1},
                    content_hits=_content_hits_for_clause(ctx, "4.1.3"),
                    method="structure_rule",
                )
                optimize.append("请补交：学生《实验报告》样本或过程考核记录（用于证明学习过程被跟踪）。")
                score = min(score, 55)

    elif clause_id == "4.3.4":
        if not mapped_exps:
            evidence_level, status, score = "E0", "未纳入", -1
            headline = "本课实验未映射到 4.3.4（研究），不纳入本课对该指标的达成判断。"
            add_reason(
                "r1",
                "无硬映射关系",
                "support_relation 中没有 bind_clause=4.3.4 的实验支撑记录。",
                evidence=["mapped_experiments=0"],
                optimize_hint="若本课确实训练「设计实验/分析数据」，请建立实验→4.3.4 映射。",
                viz={"type": "count", "label": "映射实验数", "value": 0, "threshold": 1},
            )
            optimize.append("仅在教学内容确实对应「研究」时补充映射；否则保持未纳入。")
        else:
            has_method = guide_n > 0 or ctx["data_n"] > 0
            mapped_names = _exp_labels(ctx, mapped_exps, 8)
            mapped_files = _file_names_for_exps(ctx, mapped_exps, 6)
            if not has_method:
                evidence_level, status, score = "E1", "弱支撑", 48.0
                if content_hits:
                    score = min(58.0, score + len(content_hits))
                headline = f"有 {len(mapped_exps)} 个实验映射到「研究」，但缺少方法/数据分析类材料，不能判定达成。"
                add_reason(
                    "r1",
                    "已建立研究映射（关系层）",
                    f"对照条款 4.3.4：映射实验 {len(mapped_exps)} 个，具体为：{'；'.join(mapped_names) or '（仅有 ID）'}。"
                    f"关联文件：{'；'.join(mapped_files) if mapped_files else '未挂到具体指导书文件'}。"
                    "规则：声明支撑 4.3.4 → 关系层通过。",
                    evidence=[f"mapped={len(mapped_exps)}"] + mapped_names[:4] + mapped_files[:3],
                    viz={"type": "count", "label": "映射实验", "value": len(mapped_exps), "threshold": 1},
                    content_hits=content_hits,
                    method="mapping",
                )
                add_reason(
                    "r2",
                    "方法/数据分析材料不足（内容层）",
                    f"指导书类约 {guide_n} 份，数据分析线索约 {ctx['data_n']}。"
                    f"已检查文件：{'；'.join(mapped_files[:5]) if mapped_files else '无'}。"
                    "4.3.4 要求「设计实验、分析与解释数据」，仅有映射不够。"
                    f"{content_note}",
                    evidence=[f"lab_guides={guide_n}", f"data_docs={ctx['data_n']}"] + mapped_files[:4],
                    optimize_hint="为上述映射实验补充《数据采集与分析说明》或在指导书增加数据分析章节。",
                    viz={"type": "bars", "items": [{"k": "指导书", "v": guide_n}, {"k": "数据分析", "v": ctx["data_n"]}, {"k": "内容命中", "v": len(content_hits)}]},
                    content_hits=content_hits,
                    method="content_signal",
                )
                optimize.append("补实验方法与数据分析材料后再评估达成。")
            else:
                evidence_level = "E2" if work_n > 0 else "E1"
                status = "支撑充分" if evidence_level == "E2" else "弱支撑"
                score = 82.0 if evidence_level == "E2" else 68.0
                if content_hits:
                    score = min(90.0, score + min(6.0, len(content_hits)))
                headline = (
                    f"映射实验 {len(mapped_exps)} 个且具备方法类材料；"
                    + ("已有学生产出，可作达成证据讨论。" if evidence_level == "E2" else "仍缺学生产出，暂作支撑诊断。")
                )
                add_reason(
                    "r1",
                    "研究映射 + 方法材料 + 内容信号",
                    f"映射实验：{'；'.join(mapped_names[:5])}。"
                    f"方法类文件：{'；'.join(mapped_files[:5]) if mapped_files else f'指导书线索={guide_n}'}。"
                    f"学生产出={work_n}。{content_note}",
                    evidence=[f"mapped={len(mapped_exps)}", f"guides={guide_n}"] + mapped_names[:3] + mapped_files[:3],
                    viz={"type": "bars", "items": [
                        {"k": "映射实验", "v": len(mapped_exps)},
                        {"k": "指导书", "v": guide_n},
                        {"k": "内容命中", "v": len(content_hits)},
                        {"k": "学生产出", "v": work_n},
                    ]},
                    content_hits=content_hits,
                    method="content_signal",
                )
                if work_n == 0:
                    optimize.append("补充学生报告以提升到可谈达成（E2）。")

    elif clause_id == "4.3.5":
        res_names = [f"{r['name']}[{r.get('resource_type') or ''}]" for r in ctx["resources"][:8]]
        tool_exps = _exp_labels(ctx, mapped_exps, 6) if mapped_exps else []
        if not mapped_exps and res_n == 0:
            evidence_level, status, score = "E0", "未纳入", -1
            headline = "无现代工具映射且无工具类资源登记，本课不纳入 4.3.5 判定。"
            add_reason(
                "r1",
                "无工具支撑事实",
                f"对照 4.3.5：既无 bind_clause=4.3.5 的实验映射，也无 resource 记录。{content_note}",
                optimize_hint="登记仪器/软件/仿真工具，或建立实验→4.3.5 映射。",
                viz={"type": "count", "label": "工具资源", "value": 0, "threshold": 1},
                content_hits=content_hits,
                method="structure_rule",
            )
        else:
            tool_ok = res_n > 0 or bool(mapped_exps)
            evidence_level = "E1" if tool_ok else "E0"
            if tool_ok and work_n > 0:
                evidence_level = "E2"
            status = "支撑充分" if evidence_level == "E2" else ("弱支撑" if evidence_level == "E1" else "无法判定")
            score = {"E0": -1, "E1": 65.0, "E2": 80.0}[evidence_level]
            if content_hits and score >= 0:
                score = min(88.0, score + min(6.0, len(content_hits)))
            headline = f"工具资源 {res_n}、映射实验 {len(mapped_exps)}；证据等级 {evidence_level}（{EVIDENCE_LABEL[evidence_level]}）。"
            add_reason(
                "r1",
                "现代工具相关事实（精确到资源名）",
                f"对照 4.3.5：已登记资源 {res_n} 项：{'；'.join(res_names) if res_names else '无'}。"
                f"映射实验：{'；'.join(tool_exps) if tool_exps else '无直接 4.3.5 映射'}。"
                f"{content_note}",
                evidence=[f"resources={res_n}", f"mapped={len(mapped_exps)}"] + res_names[:4] + tool_exps[:3],
                optimize_hint="明确工具清单与使用场景说明。" if res_n == 0 else "可补充学生使用工具的产出样本。",
                viz={"type": "bars", "items": [{"k": "资源", "v": res_n}, {"k": "映射实验", "v": len(mapped_exps)}, {"k": "内容命中", "v": len(content_hits)}]},
                content_hits=content_hits,
                method="content_signal",
            )
            if evidence_level != "E2":
                optimize.append("补充工具使用过程证据（报告/截图/数据）。")

    elif clause_id == "4.6.1":
        if exp_n == 0:
            evidence_level, status, score = "E0", "未纳入", -1
            headline = "无实验则不强制检查实验室条件（本课未纳入 4.6.1）。"
            add_reason("r1", "无实验项目", "跳过实验室条件检查。", viz={"type": "count", "label": "实验", "value": 0})
        else:
            has_labish = res_n > 0 or any(
                (a.get("evidence_code") or "").startswith("E-6") for a in ctx["artifacts"]
            )
            # 启发式：有仪器资源也算部分支撑
            if not has_labish:
                evidence_level, status, score = "E1", "材料缺口", 40.0
                headline = "有实验但缺少实验室/设备/安全类证据，存在材料缺口。"
                add_reason(
                    "r1",
                    "实验存在 vs 条件证据缺失",
                    f"实验={exp_n}，资源={res_n}，未见明确实验室制度/设备清单证据。",
                    optimize_hint="补充实验室介绍、设备清单或安全管理制度。",
                    viz={"type": "bars", "items": [{"k": "实验", "v": exp_n}, {"k": "资源", "v": res_n}]},
                )
                optimize.append("请补交：《实验室设备清单》或《安全管理制度/安全教育记录》。")
            else:
                evidence_level, status, score = "E1", "弱支撑", 70.0
                headline = f"有实验且登记了 {res_n} 项资源，可作实验室条件支撑诊断（未到完整制度证据仍为 E1）。"
                add_reason(
                    "r1",
                    "资源/条件线索存在",
                    f"resource={res_n}，可部分支撑实验条件，但建议补正式实验室材料。",
                    viz={"type": "count", "label": "教学资源", "value": res_n, "threshold": 1},
                )
                optimize.append("补充正式实验室与安全文档以增强可信度。")

    elif clause_id == "4.7.1":
        has_goal = len(ctx["objectives"]) > 0 or bool(ctx["course"].get("has_syllabus"))
        if not has_goal and assess_n == 0:
            evidence_level, status, score = "E0", "无法判定", -1
            headline = "无课程目标/大纲与评价方案，无法判断持续改进中的达成评价机制。"
            add_reason(
                "r1",
                "评价机制材料缺失",
                "course_objective 与 assessment_scheme 均为空，且无大纲标记。",
                optimize_hint="补充课程目标与达成评价方法。",
                viz={"type": "bars", "items": [{"k": "目标", "v": 0}, {"k": "评价方案", "v": 0}]},
            )
            optimize.append("上传课程目标达成评价方法与数据。")
        elif assess_n == 0:
            evidence_level, status, score = "E1", "机制不完整", 45.0
            headline = "有大纲/目标线索，但缺少达成评价方案，机制不完整。"
            add_reason(
                "r1",
                "有目标线索、无评价方案",
                f"has_syllabus={ctx['course'].get('has_syllabus')}；assessment={assess_n}。",
                optimize_hint="增加 assessment_scheme 与评价数据。",
                viz={"type": "count", "label": "评价方案", "value": 0, "threshold": 1},
            )
            optimize.append("建立课程目标达成评价并保留数据。")
        else:
            evidence_level = "E2" if work_n > 0 else "E1"
            status = "支撑充分" if evidence_level == "E2" else "弱支撑"
            score = 78.0 if evidence_level == "E2" else 60.0
            headline = f"已有评价方案 {assess_n} 份；证据等级 {evidence_level}。"
            add_reason(
                "r1",
                "达成评价方案存在",
                f"assessment_scheme={assess_n}；student_work={work_n}。",
                viz={"type": "bars", "items": [{"k": "评价方案", "v": assess_n}, {"k": "学生产出", "v": work_n}]},
            )

    elif clause_id == "4.1.3":
        if work_n == 0 and assess_n == 0:
            evidence_level, status, score = "E0", "无法判定", -1
            headline = "无过程性学习证据与形成性评价材料，无法判定 4.1.3。"
            add_reason(
                "r1",
                "过程证据空缺",
                "student_work=0 且 assessment_scheme=0。",
                optimize_hint="收集实验报告、平时成绩或形成性评价记录。",
                viz={"type": "count", "label": "学生产出", "value": 0, "threshold": 1},
            )
            optimize.append("补充过程性评价与学生样本。")
        else:
            evidence_level = "E2" if work_n > 0 and assess_n > 0 else "E1"
            status = "支撑充分" if evidence_level == "E2" else "弱支撑"
            score = 75.0 if evidence_level == "E2" else 58.0
            headline = f"过程证据：学生产出 {work_n}，评价方案 {assess_n}；等级 {evidence_level}。"
            add_reason(
                "r1",
                "形成性/过程材料检查",
                f"student_work={work_n}；assessment={assess_n}。",
                viz={"type": "bars", "items": [{"k": "学生产出", "v": work_n}, {"k": "评价", "v": assess_n}]},
            )
            if evidence_level == "E1":
                optimize.append("同时具备「过程样本 + 评价方案」才能更稳妥地谈达成。")

    else:
        # 扩展条款的通用规则：有映射/材料则入分；毕业要求子项无映射则「未纳入」（不拖累加权）
        mapped_n = len(mapped_exps)
        art_for_clause = 0
        for a in ctx.get("artifacts") or []:
            # standards/条款目录或文件名含条款号
            sp = str(a.get("storage_path") or "")
            fn = str(a.get("file_name") or "")
            if clause_id in sp.replace("\\", "/") or clause_id in fn:
                art_for_clause += 1
        has_signal = mapped_n > 0 or art_for_clause > 0 or len(content_hits) > 0

        if clause_id.startswith("4.3.") and not has_signal:
            evidence_level, status, score = "E0", "未纳入", -1
            headline = f"本课未建立对 {clause_id} 的实验/材料映射，不纳入该课对该指标的加权达成计算。"
            add_reason(
                "r1",
                "无支撑声明",
                f"库中无 bind_clause={clause_id} 的实验映射，也无对应条款佐证文件。"
                "一门课不必声称支撑全部 11 条毕业要求；未声称则不参与本课加权分。",
                optimize_hint=f"若本课确实培养该能力，请补充 standards/{clause_id}/ 材料或实验映射后重新分析。",
                viz={"type": "count", "label": "映射实验", "value": 0, "threshold": 1},
            )
            optimize.append(f"按需补齐 {clause_id} 证据；不相关则保持未纳入。")
        elif not has_signal and clause_id in {"4.4.1", "4.4.3", "4.6.2"}:
            evidence_level, status, score = "E0", "材料缺口", 28.0
            headline = f"{clause_id} 尚无直接映射或佐证，按材料缺口计入可评项（低分）。"
            add_reason(
                "r1",
                "证据空缺",
                f"未找到指向 {clause_id} 的实验映射或条款目录材料。",
                optimize_hint="补充课程目标/知识支撑说明，或 standards 下对应条款佐证。",
                viz={"type": "count", "label": "佐证", "value": 0, "threshold": 1},
                content_hits=content_hits,
            )
            optimize.append(f"补充 {clause_id} 相关材料后重算。")
        else:
            # 有映射或佐证：按证据强度给分
            evidence_level = "E2" if (mapped_n > 0 and work_n > 0) else ("E1" if has_signal else "E0")
            if evidence_level == "E2":
                status, score = "支撑充分", 78.0
            elif evidence_level == "E1":
                status, score = "弱支撑", 58.0
            else:
                status, score = "无法判定", 35.0
            if content_hits:
                score = min(88.0, score + min(6.0, len(content_hits)))
            headline = (
                f"{clause_id}：映射实验 {mapped_n}、条款佐证 {art_for_clause}、"
                f"内容命中 {len(content_hits)} → {evidence_level}。"
            )
            add_reason(
                "r1",
                "通用条款证据检查",
                f"映射实验 {_exp_labels(ctx, mapped_exps, 5) or mapped_n}；"
                f"佐证文件约 {art_for_clause}。{content_note}",
                evidence=[f"mapped={mapped_n}", f"clause_arts={art_for_clause}"] + _exp_labels(ctx, mapped_exps, 3),
                viz={
                    "type": "bars",
                    "items": [
                        {"k": "映射实验", "v": mapped_n},
                        {"k": "条款佐证", "v": art_for_clause},
                        {"k": "内容命中", "v": len(content_hits)},
                    ],
                },
                content_hits=content_hits,
                method="mapping",
            )
            if evidence_level != "E2":
                optimize.append("补齐学生产出或更完整的条款佐证可抬到 E2。")

    # score display for E0
    display_score = 0.0 if score < 0 else score
    weighted = round(display_score / 100.0 * weight, 4) if score >= 0 else 0.0

    return IndicatorResult(
        clause_id=clause_id,
        title=title,
        chapter=chapter,
        text=text,
        evidence_level=evidence_level,
        status=status,
        score=score,
        weight=weight,
        weighted_score=weighted,
        headline=headline,
        reasons=reasons,
        optimize=optimize,
        viz={
            "type": "gauge",
            "score": score,
            "evidence_level": evidence_level,
            "weight": weight,
        },
        in_scope=status != "未纳入",
    )


def _course_headline(indicators: list[IndicatorResult], course_name: str) -> str:
    e0 = [i for i in indicators if i.evidence_level == "E0" and i.status != "未纳入"]
    e1 = [i for i in indicators if i.evidence_level == "E1"]
    e2 = [i for i in indicators if i.evidence_level == "E2"]
    scoped = [i for i in indicators if i.status != "未纳入"]
    failish = [i for i in scoped if i.status in {"弱支撑", "材料缺口", "机制不完整", "无法判定"}]

    if not scoped:
        return f"《{course_name}》当前材料未进入默认可评条款，无法给出达标判断，仅可浏览未纳入项。"
    if e0 and not e1 and not e2:
        return f"《{course_name}》对已关注条款证据不足（多为无法判定），不能得出「指标达成」结论，需先补齐最小证据包。"
    if failish and not e2:
        return f"《{course_name}》可做实验支撑诊断：{len(e1)} 项弱支撑/缺口，0 项达到可谈达成（E2）；请按优化方向补材料后重算。"
    if e2 and failish:
        return f"《{course_name}》部分条款具备达成证据（E2×{len(e2)}），同时仍有 {len(failish)} 项不足；整体属「局部可支撑、尚未全面可判定达成」。"
    if e2 and not failish:
        return f"《{course_name}》在默认可评的实验相关条款上证据较充分（E2×{len(e2)}），可作为支撑样例，仍非专业全要素达标证明。"
    return f"《{course_name}》完成实验室景切片分析：可评 {len(scoped)} 项。"


def analyze_course_lab(
    course_id: str,
    profile_id: str = "lab-support-v1",
    db_path: Path | str | None = None,
    clauses: list[str] | None = None,
    content_audit: bool = True,
    content_ai: bool | None = None,
) -> dict:
    db = Path(db_path) if db_path else DEFAULT_DB
    conn = connect(db)
    try:
        profile = _load_profile(conn, profile_id)
        ctx = _course_context(conn, course_id)
        clause_ids = clauses or FOCUS_CLAUSES
        indicators: list[IndicatorResult] = []
        for cid in clause_ids:
            w = _clause_weight(profile, cid)
            indicators.append(_eval_clause(conn, ctx, cid, w))

        # 正文抽检：启发式必跑；AI 由 content_ai 控制（有缓存）
        audits: list[dict] = []
        if content_audit:
            import os

            from .content_audit import _load_env, audit_course_key_files

            _load_env()
            use_ai = content_ai if content_ai is not None else bool(os.environ.get("DEEPSEEK_API_KEY"))
            try:
                audits = audit_course_key_files(conn, course_id, max_files=2, use_ai=use_ai)
            except Exception as e:
                audits = [
                    {
                        "file_name": "(audit_error)",
                        "verdict": "信息不足",
                        "red_flags": [str(e)],
                        "final_substance_score": 0,
                    }
                ]

            # 将正文质检写入相关条款原因（精确到文件与摘录）
            for a in audits[:2]:
                quotes = a.get("evidence_quotes") or []
                flags = a.get("red_flags") or []
                qtxt = "；".join([f"「{q}」" for q in quotes[:2]]) if quotes else "（未抽出可引用原句）"
                detail = (
                    f"正文抽检文件《{a.get('file_name')}》"
                    f"（抽取={(a.get('extract') or {}).get('method')}，字符≈{(a.get('extract') or {}).get('chars', 0)}）。"
                    f"实质分={a.get('final_substance_score')}，表面丰富度={a.get('superficial_richness', '—')}，判定「{a.get('verdict')}」。"
                )
                if a.get("gap_note"):
                    detail += f"差值说明：{a['gap_note']}。"
                detail += f"摘录核对：{qtxt}。"
                if flags:
                    detail += "风险点：" + "；".join(flags[:4]) + "。"
                opt = "；".join((a.get("optimize") or [])[:2]) or "将虚胖表述改为可观测步骤/数据/考核要求。"
                reason = Reason(
                    reason_id=f"content-{a.get('artifact_id') or a.get('file_name')}",
                    title=f"正文质检 · {a.get('file_name')}",
                    detail=detail,
                    evidence=[
                        f"substance={a.get('final_substance_score')}",
                        f"verdict={a.get('verdict')}",
                        f"file={a.get('file_name')}",
                    ],
                    optimize=opt,
                    viz={
                        "type": "bars",
                        "items": [
                            {"k": "实质分", "v": a.get("final_substance_score") or 0},
                            {"k": "表面丰富", "v": a.get("superficial_richness") or 0},
                        ],
                    },
                    content_hits=[
                        {
                            "source": "file_body",
                            "name": a.get("file_name"),
                            "signals": (flags or ["正文抽检"])[:3],
                        }
                    ],
                    method="content_body_audit",
                )
                attached = False
                for ind in indicators:
                    if ind.clause_id not in {"4.4.4", "4.7.1", "4.3.4", "4.1.3"}:
                        continue
                    if ind.status == "未纳入":
                        continue
                    ind.reasons.append(reason)
                    if (a.get("final_substance_score") or 100) < 50 and ind.score >= 0:
                        ind.score = min(ind.score, 52.0)
                        if ind.status == "支撑充分":
                            ind.status = "弱支撑"
                            ind.evidence_level = "E1"
                        tip = f"《{a.get('file_name')}》正文经不起推敲，需改写为可核对内容。"
                        if tip not in ind.optimize:
                            ind.optimize.append(tip)
                    attached = True
                    break
                if not attached and indicators:
                    indicators[0].reasons.append(reason)

        name = ctx["course"]["name"]
        scoped = [i for i in indicators if i.status != "未纳入"]
        # 文件名级质量调分：优质材料抬分、形式主义/空表拉分（补充 ZIP 可演示升降）
        _apply_filename_quality_deltas(indicators, ctx)
        scored = [i for i in scoped if i.score >= 0]
        avg = round(sum(i.score for i in scored) / len(scored), 1) if scored else None
        risk = round(sum(i.weight for i in scoped if i.status in {"弱支撑", "材料缺口", "机制不完整", "无法判定"}), 4)

        # 达成度指数：可评条款上 (score/100)*weight 再归一
        w_sum = sum(i.weight for i in scored) or 1.0
        attainment = round(100 * sum(max(i.score, 0) / 100.0 * i.weight for i in scored) / w_sum, 1) if scored else 0.0
        support_cov = round(100 * len([i for i in indicators if i.evidence_level in {"E1", "E2"}]) / max(1, len(indicators)), 1)
        e2_rate = round(100 * len([i for i in scoped if i.evidence_level == "E2"]) / max(1, len(scoped)), 1) if scoped else 0.0
        content_hit_n = sum(len(r.content_hits) for i in indicators for r in i.reasons)
        corpus_n = max(1, len(ctx.get("content_corpus") or []))
        content_signal_rate = round(100 * min(1.0, content_hit_n / corpus_n), 1)

        stats = {
            "attainment_index": attainment,
            "support_coverage": support_cov,
            "e2_attainment_rate": e2_rate,
            "risk_weight": risk,
            "avg_score": avg,
            "content_signal_rate": content_signal_rate,
            "material_counts": {
                "experiments": len(ctx["experiments"]),
                "resources": len(ctx["resources"]),
                "artifacts": len(ctx["artifacts"]),
                "student_works": len(ctx["works"]),
                "assessments": len(ctx["assessments"]),
            },
            "metric_explain": [
                {"key": "attainment_index", "name": "加权达成指数", "how": "对可评分条款按权重加权平均（分/100×权重），反映实验室景下综合支撑强度，不是专业认证最终达标分。"},
                {"key": "support_coverage", "name": "支撑覆盖率", "how": "E1+E2 条款数 / 默认评估条款数。表示有多少条款至少能做支撑诊断。"},
                {"key": "e2_attainment_rate", "name": "可谈达成占比", "how": "E2 条款 / 已纳入条款。只有证据链较完整时才计入。"},
                {"key": "content_signal_rate", "name": "内容信号率", "how": "从实验名/资源名/文件名匹配条款关键词的命中强度，用于证明「看过课程材料线索」；全文 PDF 语义解析尚未默认开启。"},
                {"key": "risk_weight", "name": "风险权重和", "how": "处于弱支撑/缺口/无法判定的条款权重之和，越高越需要优先补材料。"},
            ],
        }

        # drill tree (保留结构供导出，UI 不再叫金字塔)
        drill = {
            "level": "course",
            "id": course_id,
            "label": name,
            "children": [
                {
                    "level": "indicator",
                    "id": i.clause_id,
                    "label": f"{i.clause_id} {i.title}",
                    "status": i.status,
                    "evidence_level": i.evidence_level,
                    "score": i.score,
                    "children": [
                        {
                            "level": "reason",
                            "id": r.reason_id,
                            "label": r.title,
                            "detail": r.detail,
                            "optimize": r.optimize,
                            "viz": r.viz,
                            "evidence": r.evidence,
                            "content_hits": r.content_hits,
                            "method": r.method,
                        }
                        for r in i.reasons
                    ],
                }
                for i in indicators
            ],
        }

        result = {
            "scope": "course",
            "course_id": course_id,
            "course_name": name,
            "created_at": _now(),
            "profile": {
                "profile_id": profile["profile_id"],
                "scene": profile["scene"],
                "version": profile["version"],
            },
            "standard_version": "CEEAA-2024",
            "conclusion": {
                "headline": _course_headline(indicators, name),
                "verdict": (
                    "局部可支撑"
                    if any(i.evidence_level == "E2" for i in indicators)
                    else (
                        "仅支撑诊断"
                        if any(i.evidence_level == "E1" for i in indicators)
                        else "证据不足无法判定"
                    )
                ),
                "avg_score": avg,
                "risk_weight": risk,
                "attainment_index": attainment,
                "counts": {
                    "E0": sum(1 for i in indicators if i.evidence_level == "E0"),
                    "E1": sum(1 for i in indicators if i.evidence_level == "E1"),
                    "E2": sum(1 for i in indicators if i.evidence_level == "E2"),
                    "in_scope": len(scoped),
                    "out_of_scope": sum(1 for i in indicators if i.status == "未纳入"),
                },
            },
            "stats": stats,
            "indicators": [asdict(i) for i in indicators],
            "optimize_priority": _priority_optimize(indicators),
            "pyramid": drill,
            "drill": drill,
            "viz_overview": {
                "type": "indicator_weights",
                "items": [
                    {
                        "clause_id": i.clause_id,
                        "title": i.title,
                        "weight": i.weight,
                        "score": i.score,
                        "evidence_level": i.evidence_level,
                        "status": i.status,
                    }
                    for i in indicators
                ],
            },
            "content_analysis": {
                "mode": "structure_plus_filename_keywords",
                "corpus_size": len(ctx.get("content_corpus") or []),
                "note": "已解析课程结构实体，并对实验名/资源名/文件名做条款关键词匹配；PDF 全文与图片 OCR 需启用 DeepSeek/MiniMax 后写入 insight。",
            },
            "inventory": _concrete_inventory(ctx),
            "content_audits": audits,
            "disclaimer": (
                "本报告为实验教学相关条款的课程级诊断，不是专业认证「已达标」结论。"
                "E0=无法判定，E1=可做支撑诊断，E2=可谈达成证据。"
                "正文质检用于识别「看起来丰富但经不起推敲」的材料。"
            ),
        }
        result["mgmt_plan"] = build_mgmt_plan(
            result["optimize_priority"],
            course_name=name,
            scope="course",
        )
        try:
            from .artifact_insight import (
                ensure_insight_table,
                list_insights_for_course,
                refresh_course_insights,
            )

            ensure_insight_table(conn)
            # 轻量启发式洞察（不强制 LLM）；deep 时可再扫
            refresh_course_insights(
                course_id, db_path=db, limit=16, use_ai=bool(content_ai)
            )
            result["artifact_insights"] = list_insights_for_course(course_id, db_path=db)
        except Exception as e:
            result["artifact_insights"] = []
            result["artifact_insights_error"] = str(e)
        return result
    finally:
        conn.close()


def _apply_filename_quality_deltas(indicators: list[IndicatorResult], ctx: dict) -> None:
    """根据已入库文件名做可解释的抬分/拉分（不依赖 PDF 全文）。

    - 优质：含原始数据/误差分析/量表/安全检查记录等 → 相关条款 +8～12
    - 虚胖：含形式主义/空表/无实测/表观繁荣等 → 相关条款 −12～18
    用于补充材料演示「放入某文件后分升/降」。
    """
    arts = ctx.get("artifacts") or []
    if not arts or not indicators:
        return

    strong = [
        ("原始数据", 12, ["4.3.4", "4.4.4", "4.1.3"]),
        ("误差分析", 10, ["4.3.4", "4.4.4"]),
        ("标定记录", 10, ["4.3.4", "4.3.5"]),
        ("形成性评价量表", 12, ["4.1.3", "4.7.1"]),
        ("安全检查记录", 10, ["4.6.1", "4.7.1"]),
        ("持续改进闭环", 10, ["4.7.1"]),
        ("设备核查表", 8, ["4.6.1", "4.3.5"]),
    ]
    hollow = [
        ("形式主义", 16, ["4.3.4", "4.4.4", "4.1.3", "4.7.1"]),
        ("表观繁荣", 14, ["4.3.4", "4.7.1", "4.1.3"]),
        ("空表无实测", 18, ["4.3.4", "4.4.4", "4.1.3"]),
        ("只有结论无过程", 15, ["4.3.4", "4.1.3"]),
        ("虚高总结", 12, ["4.7.1", "4.1.3"]),
    ]

    by_clause = {i.clause_id: i for i in indicators if i.status != "未纳入" and i.score >= 0}
    events: list[str] = []

    for a in arts:
        name = a.get("file_name") or ""
        if not name:
            continue
        for kw, delta, clauses in strong:
            if kw not in name:
                continue
            for cid in clauses:
                ind = by_clause.get(cid)
                if not ind:
                    continue
                before = ind.score
                ind.score = round(min(96.0, ind.score + delta), 1)
                tip = f"优质材料《{name}》抬升 {cid}：{before}→{ind.score}"
                if tip not in ind.optimize:
                    ind.optimize.append(f"保持并推广此类材料（{kw}）。")
                events.append(tip)
                if ind.score >= 75 and ind.evidence_level == "E1":
                    ind.evidence_level = "E2"
                    ind.status = "支撑充分"
            break
        for kw, delta, clauses in hollow:
            if kw not in name:
                continue
            for cid in clauses:
                ind = by_clause.get(cid)
                if not ind:
                    continue
                before = ind.score
                ind.score = round(max(28.0, ind.score - delta), 1)
                tip = f"低实质材料《{name}》拉低 {cid}：{before}→{ind.score}"
                events.append(tip)
                if tip not in [x for x in ind.optimize]:
                    ind.optimize.append(f"删除或重写《{name}》（含「{kw}」），补充可核对数据与过程。")
                if ind.score < 60 and ind.evidence_level == "E2":
                    ind.evidence_level = "E1"
                    ind.status = "弱支撑"
                ind.reasons.append(
                    Reason(
                        reason_id=f"qpen-{cid}-{abs(hash(name)) % 10000}",
                        title="低实质文件拉分",
                        detail=tip,
                        evidence=[name],
                        optimize=f"用含原始数据/步骤/评价的材料替换《{name}》",
                        method="filename_quality",
                    )
                )
            break

    if events and indicators:
        # 挂到第一条可评条款的 headline 旁注（分析页可见）
        for ind in indicators:
            if ind.status == "未纳入" or ind.score < 0:
                continue
            related = [e for e in events if ind.clause_id in e]
            if related:
                note = related[0]
                if note not in (ind.headline or ""):
                    ind.headline = (ind.headline or "") + f" 【质量调分】{note}"
            break


def _priority_optimize(indicators: list[IndicatorResult]) -> list[dict]:
    items = []
    for i in indicators:
        if not i.optimize:
            continue
        if i.status in {"未纳入"} and i.evidence_level == "E0":
            continue
        items.append(
            {
                "clause_id": i.clause_id,
                "title": i.title,
                "weight": i.weight,
                "evidence_level": i.evidence_level,
                "status": i.status,
                "actions": i.optimize,
            }
        )
    items.sort(key=lambda x: -x["weight"])
    return items


def _owner_for_clause(clause_id: str) -> tuple[str, str]:
    """返回 (责任人, 验收人)。"""
    if clause_id.startswith("4.6"):
        return "实验中心 / 实验室管理员", "课程负责人确认条件清单"
    if clause_id.startswith("4.5"):
        return "专业负责人 / 人事与师资建设", "学院教学督导抽查"
    if clause_id in {"4.7.1", "4.1.3"}:
        return "课程负责人 + 教务秘书", "专业负责人审阅达成评价材料"
    if clause_id.startswith("4.4"):
        return "课程负责人 + 实验指导教师", "教研室同行评议"
    if clause_id.startswith("4.3"):
        return "课程负责人", "专业负责人核对支撑矩阵"
    return "课程负责人", "专业教研室验收"


def _deliverable_for_actions(clause_id: str, actions: list[str]) -> str:
    blob = " ".join(actions or [])
    if "报告" in blob or "学生" in blob:
        return f"学生实验报告样本（至少 2–3 份）+ 过程考核记录，归档至条款 {clause_id} 相关目录"
    if "指导" in blob or "方法" in blob or "数据" in blob:
        return f"修订后的《实验指导书》或《数据采集与分析说明》，放入 standards/{clause_id}/ 或对应实验目录"
    if "映射" in blob or "支撑" in blob:
        return f"更新实验→{clause_id} 支撑关系（links / standards 映射）并重新入库"
    if "评价" in blob or "达成" in blob:
        return "课程目标达成评价表 / 评分标准，写入 03_course 或评价方案"
    if "安全" in blob or "设备" in blob or "实验室" in blob:
        return "实验室设备/安全管理制度或设备清单（06_resources）"
    if actions:
        return f"按优化动作落实的材料包，并挂到条款 {clause_id}"
    return f"与 {clause_id} 对应的可核查佐证材料"


def build_mgmt_plan(
    optimize_items: list[dict],
    *,
    course_name: str | None = None,
    scope: str = "course",
) -> dict[str, Any]:
    """把优化建议落成可执行的教学管理叙事：谁改、改什么、交什么、如何验收。"""
    steps = []
    for i, o in enumerate((optimize_items or [])[:8], 1):
        cid = o.get("clause_id") or ""
        actions = list(o.get("actions") or [])
        owner, reviewer = _owner_for_clause(cid)
        courses = o.get("courses") or []
        if scope == "program" and courses:
            owner = f"{owner}（涉及：{'、'.join(courses[:4])}{'…' if len(courses) > 4 else ''}）"
        w = float(o.get("weight") or 0)
        steps.append(
            {
                "seq": i,
                "clause_id": cid,
                "title": o.get("title") or cid,
                "priority": "高" if w >= 0.12 else ("中" if w >= 0.05 else "低"),
                "owner": owner,
                "change_what": "；".join(actions) if actions else "按条款缺口补齐证据材料",
                "deliverable": _deliverable_for_actions(cid, actions),
                "acceptance": (
                    f"补充入库后重新分析：条款 {cid} 至少达到 E1（可做支撑诊断），"
                    f"且该条款得分较本次有提升或不低于 60；"
                    f"在「补充材料影响」中能指出对应抬分/关联文件。"
                ),
                "reviewer": reviewer,
                "weight": w,
            }
        )

    who = f"《{course_name}》" if course_name else "相关实验课程"
    headline = (
        f"针对 {who} 的优化建议，形成「责任人 → 改什么 → 交付物 → 验收标准」管理闭环。"
        if steps
        else f"{who} 暂无优先优化项，维持现有材料与定期抽检即可。"
    )
    return {
        "headline": headline,
        "steps": steps,
        "close_loop": (
            "执行顺序：① 按优先级落实交付物 → ② 课程入库「补充材料」写入 → "
            "③ 结果分析查看「补充材料影响」→ ④ 未达验收标准则回到本方案对应步骤整改。"
        ),
        "out_of_scope_note": (
            "师资（4.5）、经费等默认可评集合外条款不计入本系统的实验教学达成指数，"
            "但仍可能影响专业层面工程认证。建议学院另设旁路台账跟踪；"
            "本方案步骤聚焦实验教学可改进项，避免与专业全要素认证报告混为一谈。"
        ),
    }


def evaluate_program_credit_constraints(conn: sqlite3.Connection) -> dict[str, Any]:
    """专业层学分硬约束（EXP-08/09）：有数据才判定，否则标记数据不足。"""
    rows = conn.execute(
        """SELECT program_id, name, total_credits, practice_credits, math_science_credits
           FROM program ORDER BY name"""
    ).fetchall()
    checks = []
    for p in rows:
        total = p["total_credits"]
        practice = p["practice_credits"]
        math_sci = p["math_science_credits"]
        # 4.4.4 ≥ 20%
        if total and practice is not None and float(total) > 0:
            ratio = float(practice) / float(total)
            ok = ratio >= 0.20 - 1e-9
            checks.append(
                {
                    "rule_id": "EXP-08",
                    "clause_id": "4.4.4",
                    "program_id": p["program_id"],
                    "program_name": p["name"],
                    "title": "实践教学学分占比≥20%",
                    "status": "pass" if ok else "fail",
                    "ratio": round(ratio * 100, 2),
                    "threshold": 20.0,
                    "detail": f"实践学分 {practice} / 总学分 {total} = {ratio*100:.2f}%",
                }
            )
        else:
            checks.append(
                {
                    "rule_id": "EXP-08",
                    "clause_id": "4.4.4",
                    "program_id": p["program_id"],
                    "program_name": p["name"],
                    "title": "实践教学学分占比≥20%",
                    "status": "insufficient_data",
                    "ratio": None,
                    "threshold": 20.0,
                    "detail": "program.total_credits / practice_credits 未填齐，专业层不硬判",
                }
            )
        # 4.4.2 ≥ 15%
        if total and math_sci is not None and float(total) > 0:
            ratio = float(math_sci) / float(total)
            ok = ratio >= 0.15 - 1e-9
            checks.append(
                {
                    "rule_id": "EXP-09",
                    "clause_id": "4.4.2",
                    "program_id": p["program_id"],
                    "program_name": p["name"],
                    "title": "数理类学分占比≥15%",
                    "status": "pass" if ok else "fail",
                    "ratio": round(ratio * 100, 2),
                    "threshold": 15.0,
                    "detail": f"数理学分 {math_sci} / 总学分 {total} = {ratio*100:.2f}%",
                }
            )
        else:
            checks.append(
                {
                    "rule_id": "EXP-09",
                    "clause_id": "4.4.2",
                    "program_id": p["program_id"],
                    "program_name": p["name"],
                    "title": "数理类学分占比≥15%",
                    "status": "insufficient_data",
                    "ratio": None,
                    "threshold": 15.0,
                    "detail": "program.total_credits / math_science_credits 未填齐，专业层不硬判",
                }
            )
    summary = {
        "pass": sum(1 for c in checks if c["status"] == "pass"),
        "fail": sum(1 for c in checks if c["status"] == "fail"),
        "insufficient_data": sum(1 for c in checks if c["status"] == "insufficient_data"),
    }
    return {"scope": "program", "checks": checks, "summary": summary}


def analyze_program_lab(
    profile_id: str = "lab-support-v1",
    db_path: Path | str | None = None,
    content_ai: bool = False,
) -> dict:
    db = Path(db_path) if db_path else DEFAULT_DB
    conn = connect(db)
    try:
        courses = conn.execute("SELECT course_id, name FROM course ORDER BY name").fetchall()
    finally:
        conn.close()

    course_reports = []
    for idx, c in enumerate(courses):
        # 批量总览默认只跑启发式正文抽检，避免首屏等待多路 LLM；单课下钻再深度 AI
        rep = analyze_course_lab(
            c["course_id"],
            profile_id=profile_id,
            db_path=db,
            content_audit=True,
            content_ai=content_ai,
        )
        rep["color"] = score_to_color(rep["stats"]["attainment_index"])
        rep["color_index"] = idx
        course_reports.append(rep)

    # aggregate by clause
    by_clause: dict[str, list] = {}
    for rep in course_reports:
        for ind in rep["indicators"]:
            by_clause.setdefault(ind["clause_id"], []).append(
                {
                    "course_id": rep["course_id"],
                    "course_name": rep["course_name"],
                    "score": ind["score"],
                    "status": ind["status"],
                    "evidence_level": ind["evidence_level"],
                    "headline": ind["headline"],
                }
            )

    indicator_rollups = []
    for cid, rows in by_clause.items():
        usable = [r for r in rows if r["score"] is not None and r["score"] >= 0]
        e2 = sum(1 for r in rows if r["evidence_level"] == "E2")
        e1 = sum(1 for r in rows if r["evidence_level"] == "E1")
        e0 = sum(1 for r in rows if r["evidence_level"] == "E0")
        avg = round(sum(r["score"] for r in usable) / len(usable), 1) if usable else None
        title = next(
            (i["title"] for rep in course_reports for i in rep["indicators"] if i["clause_id"] == cid),
            cid,
        )
        weight = next(
            (i["weight"] for rep in course_reports for i in rep["indicators"] if i["clause_id"] == cid),
            0.0,
        )
        if e2 == 0 and e1 == 0:
            headline = f"{cid} {title}：全部课程均无法形成有效判定（E0），不能下达标结论。"
            verdict = "无法判定"
        elif e2 == 0:
            headline = f"{cid} {title}：{e1} 门课可做支撑诊断，尚无课程达到 E2，不宜宣称该指标已达成。"
            verdict = "仅支撑诊断"
        else:
            headline = f"{cid} {title}：{e2} 门课具备达成证据线索，{e1} 门弱支撑，{e0} 门无法判定；属样本内局部结论。"
            verdict = "局部可支撑"
        indicator_rollups.append(
            {
                "clause_id": cid,
                "title": title,
                "weight": weight,
                "avg_score": avg,
                "verdict": verdict,
                "headline": headline,
                "counts": {"E0": e0, "E1": e1, "E2": e2, "courses": len(rows)},
                "courses": rows,
                "viz": {
                    "type": "course_scores",
                    "items": [
                        {"course": r["course_name"], "score": r["score"], "level": r["evidence_level"]}
                        for r in rows
                    ],
                },
            }
        )
    indicator_rollups.sort(key=lambda x: -x["weight"])

    e2_courses = sum(1 for r in course_reports if r["conclusion"]["counts"]["E2"] > 0)
    e1_only = sum(
        1
        for r in course_reports
        if r["conclusion"]["counts"]["E2"] == 0 and r["conclusion"]["counts"]["E1"] > 0
    )
    weak = sum(1 for r in course_reports if r["conclusion"]["verdict"] == "证据不足无法判定")

    attainments = [r["stats"]["attainment_index"] for r in course_reports if r.get("stats")]
    prog_attainment = round(sum(attainments) / len(attainments), 1) if attainments else 0.0
    prog_support = round(
        sum(r["stats"]["support_coverage"] for r in course_reports) / max(1, len(course_reports)), 1
    )
    prog_content = round(
        sum(r["stats"]["content_signal_rate"] for r in course_reports) / max(1, len(course_reports)), 1
    )

    if e2_courses == 0:
        prog_headline = (
            f"全部 {len(course_reports)} 门已入库课程中，尚无课程在默认可评条款上达到「可谈达成（E2）」。"
            "当前只能做材料/支撑诊断，不能得出工程认证指标已达标的判断。"
        )
        prog_verdict = "证据不足无法判定"
    else:
        prog_headline = (
            f"在 {len(course_reports)} 门课中，{e2_courses} 门具备局部达成证据，"
            f"{e1_only} 门仅支撑诊断，{weak} 门证据不足。"
            "这是实验相关条款的样本内诊断，不是专业全要素达标认定。"
        )
        prog_verdict = "局部可支撑"

    # heatmap: courses × clauses
    heat = {
        "rows": [
            {
                "id": r["course_id"],
                "label": r["course_name"],
                "attainment": r["stats"]["attainment_index"],
                "verdict": r["conclusion"]["verdict"],
                "color": score_to_color(r["stats"]["attainment_index"]),
            }
            for r in course_reports
        ],
        "cols": [i["clause_id"] for i in indicator_rollups],
        "cells": {},
    }
    for r in course_reports:
        for ind in r["indicators"]:
            heat["cells"][f"{r['course_id']}||{ind['clause_id']}"] = {
                "score": ind["score"],
                "level": ind["evidence_level"],
                "status": ind["status"],
            }

    drill = {
        "level": "program",
        "id": "all",
        "label": "全部已入库课程",
        "children": [
            {
                "level": "course",
                "id": r["course_id"],
                "label": r["course_name"],
                "verdict": r["conclusion"]["verdict"],
                "headline": r["conclusion"]["headline"],
                "avg_score": r["conclusion"]["avg_score"],
                "attainment_index": r["stats"]["attainment_index"],
                "children": r.get("drill", r.get("pyramid", {})).get("children", []),
            }
            for r in course_reports
        ],
    }

    return {
        "scope": "program",
        "created_at": _now(),
        "profile_id": profile_id,
        "standard_version": "CEEAA-2024",
        "conclusion": {
            "headline": prog_headline,
            "verdict": prog_verdict,
            "course_count": len(course_reports),
            "attainment_index": prog_attainment,
            "counts": {"courses_E2": e2_courses, "courses_E1_only": e1_only, "courses_E0": weak},
        },
        "stats": {
            "attainment_index": prog_attainment,
            "support_coverage": prog_support,
            "content_signal_rate": prog_content,
            "e2_course_rate": round(100 * e2_courses / max(1, len(course_reports)), 1),
            "metric_explain": [
                {"key": "attainment_index", "name": "样本加权达成指数", "how": "各课加权达成指数的平均，刻画当前入库样本整体强度。"},
                {"key": "support_coverage", "name": "平均支撑覆盖率", "how": "各课 E1+E2 覆盖率均值。"},
                {"key": "content_signal_rate", "name": "平均内容信号率", "how": "各课文件名/实体名关键词命中强度均值。"},
                {"key": "e2_course_rate", "name": "可谈达成课程占比", "how": "至少一项 E2 的课程比例。"},
            ],
        },
        "heatmap": heat,
        "indicators": indicator_rollups,
        "courses": [
            {
                "course_id": r["course_id"],
                "course_name": r["course_name"],
                "verdict": r["conclusion"]["verdict"],
                "headline": r["conclusion"]["headline"],
                "avg_score": r["conclusion"]["avg_score"],
                "attainment_index": r["stats"]["attainment_index"],
                "counts": r["conclusion"]["counts"],
                "optimize_priority": r["optimize_priority"][:3],
                "stats": r["stats"],
                "color": score_to_color(r["stats"]["attainment_index"]),
                "inventory_summary": {
                    "experiments": len((r.get("inventory") or {}).get("experiments") or []),
                    "files": len((r.get("inventory") or {}).get("files") or []),
                    "resources": len((r.get("inventory") or {}).get("resources") or []),
                },
                "content_audit_summary": {
                    "files": len(r.get("content_audits") or []),
                    "avg_substance": round(
                        sum((a.get("final_substance_score") or 0) for a in (r.get("content_audits") or []))
                        / max(1, len(r.get("content_audits") or [])),
                        1,
                    )
                    if r.get("content_audits")
                    else None,
                    "verdicts": [a.get("verdict") for a in (r.get("content_audits") or [])],
                },
            }
            for r in course_reports
        ],
        "course_palette": [
            {
                "course_id": r["course_id"],
                "name": r["course_name"],
                "color": score_to_color(r["stats"]["attainment_index"]),
                "attainment_index": r["stats"]["attainment_index"],
            }
            for r in course_reports
        ],
        "score_legend": [
            {"label": "高 ≥75", "color": "#2F6F4E"},
            {"label": "中 55–74", "color": "#B7791F"},
            {"label": "偏低 35–54", "color": "#C05621"},
            {"label": "低 <35", "color": "#9B2C2C"},
            {"label": "无法判定", "color": "#8A9690"},
        ],
        "block_guides": [
            {"id": "pyramid", "title": "支撑关系金字塔", "purpose": "从全部课程钻到单课、条款、原因，只展开一条分支。"},
            {"id": "metrics", "title": "合规指标与权重", "purpose": "展示算法统计量含义：达成指数、覆盖率、内容信号等。"},
            {"id": "heatmap", "title": "课程×条款热力图", "purpose": "格底色=课程专属色，深浅=该课在该条款上的得分。"},
            {"id": "radar", "title": "指标维度雷达", "purpose": "跨条款对比样本均分形状，看短板集中在哪几条标准。"},
            {"id": "courses", "title": "分课程证据卡片", "purpose": "每课达成指数与材料数量；点进看具体实验与文件。"},
            {"id": "reasons", "title": "逐条原因与文件溯源", "purpose": "一条原因对应规则+具体实验编号/文件名+优化动作。"},
        ],
        "course_reports": course_reports,
        "pyramid": drill,
        "drill": drill,
        "optimize_priority": (prog_opts := _program_optimize(course_reports)),
        "mgmt_plan": build_mgmt_plan(prog_opts, course_name=None, scope="program"),
        "credit_constraints": _program_credits(db),
        "disclaimer": (
            "分层下钻：全部课程 → 单课 → 条款 → 单条原因。未纳入/E0 不计入达标。"
            "学分硬约束属专业层，见 credit_constraints。"
        ),
    }


def _program_credits(db: Path | str) -> dict:
    conn = connect(db)
    try:
        return evaluate_program_credit_constraints(conn)
    finally:
        conn.close()


def _program_optimize(course_reports: list[dict]) -> list[dict]:
    bag: dict[str, dict] = {}
    for r in course_reports:
        for o in r.get("optimize_priority") or []:
            key = o["clause_id"]
            if key not in bag:
                bag[key] = {
                    "clause_id": key,
                    "title": o["title"],
                    "weight": o["weight"],
                    "actions": list(o["actions"]),
                    "courses": [r["course_name"]],
                }
            else:
                bag[key]["courses"].append(r["course_name"])
                for a in o["actions"]:
                    if a not in bag[key]["actions"]:
                        bag[key]["actions"].append(a)
    items = list(bag.values())
    items.sort(key=lambda x: -x["weight"])
    return items
