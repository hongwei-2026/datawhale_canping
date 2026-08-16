"""课程分析历史快照：补充/重导前后对比，定位「哪个文件可能抬分/拉分」。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .db import ROOT

HISTORY_DIR = ROOT / "storage" / "analyze_history"


def _now_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _course_dir(course_id: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in course_id)
    d = HISTORY_DIR / safe
    d.mkdir(parents=True, exist_ok=True)
    return d


def capture_course_snapshot(
    course_id: str,
    *,
    db_path: Path | str | None = None,
    trigger: str = "manual",
    batch: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """跑一遍课程结构分析（不含深度 AI 正文），生成可对比快照。"""
    from .lab_analyze import analyze_course_lab
    from .lab_import import DEFAULT_DB

    db = Path(db_path) if db_path else DEFAULT_DB
    rep = analyze_course_lab(
        course_id,
        db_path=db,
        content_audit=False,
        content_ai=False,
    )
    inv = rep.get("inventory") or {}
    files = [
        {
            "name": f.get("name") or "",
            "evidence_code": f.get("evidence_code") or "",
        }
        for f in (inv.get("files") or [])
        if f.get("name")
    ]
    indicators = []
    for ind in rep.get("indicators") or []:
        if ind.get("status") == "未纳入":
            continue
        indicators.append(
            {
                "clause_id": ind.get("clause_id"),
                "title": ind.get("title"),
                "score": ind.get("score"),
                "evidence_level": ind.get("evidence_level"),
                "verdict": ind.get("verdict"),
                "headline": ind.get("headline"),
            }
        )
    snap = {
        "snapshot_id": f"{course_id}_{_now_id()}_{trigger}",
        "ts": datetime.now(timezone.utc).isoformat(),
        "trigger": trigger,
        "course_id": course_id,
        "course_name": rep.get("course_name"),
        "attainment_index": (rep.get("stats") or {}).get("attainment_index"),
        "verdict": (rep.get("conclusion") or {}).get("verdict"),
        "headline": (rep.get("conclusion") or {}).get("headline"),
        "counts": (rep.get("conclusion") or {}).get("counts"),
        "indicators": indicators,
        "files": files,
        "experiments": [
            {"id": e.get("id"), "label": e.get("label") or e.get("name")}
            for e in (inv.get("experiments") or [])
        ],
        "batch": batch or {},
    }
    path = _course_dir(course_id) / f"{snap['snapshot_id']}.json"
    path.write_text(json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
    snap["path"] = str(path)
    return snap


def list_snapshots(course_id: str, limit: int = 30) -> list[dict[str, Any]]:
    d = _course_dir(course_id)
    items = sorted(
        (p for p in d.glob("*.json") if p.name != "latest_diff.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    out = []
    for p in items[:limit]:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            out.append(
                {
                    "snapshot_id": data.get("snapshot_id") or p.stem,
                    "ts": data.get("ts"),
                    "trigger": data.get("trigger"),
                    "attainment_index": data.get("attainment_index"),
                    "verdict": data.get("verdict"),
                    "file_count": len(data.get("files") or []),
                    "path": str(p),
                }
            )
        except (json.JSONDecodeError, OSError):
            continue
    return out


def load_snapshot(course_id: str, snapshot_id: str) -> dict[str, Any] | None:
    d = _course_dir(course_id)
    # 允许只传后缀时间戳的一部分匹配
    for p in d.glob("*.json"):
        if p.stem == snapshot_id or snapshot_id in p.stem:
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                return None
    return None


def _score_num(v: Any) -> float | None:
    if v is None:
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    if n < 0:
        return None
    return n


def diff_snapshots(
    before: dict[str, Any] | None,
    after: dict[str, Any],
    *,
    accepted_files: list[dict[str, Any]] | None = None,
    rejected_files: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """对比两次快照：条款分差 + 文件→条款影响矩阵（即使总分持平也给出映射与原因）。"""
    accepted_files = accepted_files or []
    rejected_files = rejected_files or []

    before_files = {f.get("name") for f in (before or {}).get("files") or [] if f.get("name")}
    after_files = {f.get("name") for f in (after.get("files") or []) if f.get("name")}
    added = sorted(after_files - before_files)
    removed = sorted(before_files - after_files)

    batch_items: list[dict[str, Any]] = []
    batch_names: list[str] = []
    for it in accepted_files:
        name = Path(str(it.get("path") or it.get("file_name") or "")).name
        if not name:
            continue
        if name not in batch_names:
            batch_names.append(name)
        batch_items.append({**it, "file_name": name})

    # 若分类列表为空，用文件名差集兜底
    focus_names = batch_names or added

    b_att = _score_num((before or {}).get("attainment_index"))
    a_att = _score_num(after.get("attainment_index"))
    att_delta = None if b_att is None or a_att is None else round(a_att - b_att, 1)

    before_inds = {i["clause_id"]: i for i in (before or {}).get("indicators") or [] if i.get("clause_id")}
    after_inds = {i["clause_id"]: i for i in after.get("indicators") or [] if i.get("clause_id")}
    clause_ids = sorted(set(before_inds) | set(after_inds))

    clause_deltas = []
    for cid in clause_ids:
        bi = before_inds.get(cid) or {}
        ai = after_inds.get(cid) or {}
        bs = _score_num(bi.get("score"))
        as_ = _score_num(ai.get("score"))
        if bs is None and as_ is None:
            continue

        # delta = 对加权达成的贡献方向（不是「分数从无到有就一定抬分」）
        # 条款从「未纳入/负分」首次进入加权：若得分低于原达成指数，会拉低均值 → 记为 down
        entry = None  # "new" | "drop" | None
        delta = 0.0
        direction = "flat"
        if bs is not None and as_ is not None:
            delta = round(as_ - bs, 1)
            if delta > 0.05:
                direction = "up"
            elif delta < -0.05:
                direction = "down"
        elif as_ is not None and bs is None:
            entry = "new"
            if b_att is not None:
                delta = round(as_ - b_att, 1)
                if delta < -0.05:
                    direction = "down"
                elif delta > 0.05:
                    direction = "up"
                else:
                    direction = "flat"
                    delta = 0.0
            else:
                delta = round(as_, 1)
                direction = "up" if delta > 0.05 else "flat"
        elif bs is not None and as_ is None:
            entry = "drop"
            if b_att is not None:
                # 退出加权：高分条款退出会拉低指数，低分退出会抬升
                delta = round(b_att - bs, 1)
                if delta > 0.05:
                    direction = "up"
                elif delta < -0.05:
                    direction = "down"
                else:
                    direction = "flat"
                    delta = 0.0
            else:
                delta = round(-bs, 1)
                direction = "down" if delta < -0.05 else "flat"

        related = _relate_files_to_clause(cid, focus_names, accepted_files)
        why = _explain_clause_change(direction, delta, related, bi, ai, entry=entry, after_score=as_, before_att=b_att)
        attribution = []
        for n in related:
            if direction == "up":
                if entry == "new":
                    effect, note = "up", f"命中 {cid}，新纳入评分 {as_}（高于原指数，抬升加权）"
                else:
                    effect, note = "up", f"命中 {cid}，该条款分 +{delta}"
            elif direction == "down":
                if entry == "new":
                    effect, note = (
                        "down",
                        f"命中 {cid}，新纳入评分 {as_}（低于原指数 {b_att}，拉低加权均值）",
                    )
                else:
                    effect, note = "down", f"命中 {cid}，该条款分 {delta}，需复查内容质量"
            else:
                effect, note = "mapped", f"已关联 {cid}，但对加权达成影响很小（{why}）"
            attribution.append({"file": n, "effect": effect, "note": note})

        clause_deltas.append(
            {
                "clause_id": cid,
                "title": ai.get("title") or bi.get("title") or cid,
                "before": bs,
                "after": as_,
                "delta": delta,
                "direction": direction,
                "entry": entry,
                "before_level": bi.get("evidence_level"),
                "after_level": ai.get("evidence_level"),
                "related_files": related,
                "attribution": attribution,
                "why": why,
            }
        )

    clause_deltas.sort(key=lambda x: (0 if x["direction"] != "flat" else 1, -abs(x.get("delta") or 0)))

    # 文件 × 条款影响矩阵
    file_impacts = []
    matrix_cols = clause_ids
    matrix_cells: dict[str, str] = {}
    for name in focus_names:
        it = next((x for x in batch_items if x.get("file_name") == name), {"file_name": name})
        hit_clauses = _clauses_for_file(name, it, clause_ids)
        impacts = []
        for cid in hit_clauses:
            row = next((r for r in clause_deltas if r["clause_id"] == cid), None)
            dlt = (row or {}).get("delta")
            direction = (row or {}).get("direction") or "flat"
            impacts.append(
                {
                    "clause_id": cid,
                    "delta": dlt,
                    "direction": direction,
                    "before": (row or {}).get("before"),
                    "after": (row or {}).get("after"),
                }
            )
            key = f"{name}||{cid}"
            if direction == "up":
                matrix_cells[key] = "up"
            elif direction == "down":
                matrix_cells[key] = "down"
            else:
                matrix_cells[key] = "hit"

        net = sum((x.get("delta") or 0) for x in impacts)
        # 以净影响定升降：避免「有一条抬分就整文件标抬分」，掩盖总体降分
        if net > 0.05:
            overall = "up"
        elif net < -0.05:
            overall = "down"
        elif impacts:
            overall = "mapped"
        else:
            overall = "none"

        file_impacts.append(
            {
                "file": name,
                "slot": it.get("slot"),
                "clause_id": it.get("clause_id"),
                "hit_clauses": hit_clauses,
                "impacts": impacts,
                "net_delta": round(net, 1),
                "overall": overall,
                "explain": _explain_file_overall(overall, hit_clauses, impacts),
            }
        )

    up_files = [
        {
            "file": f["file"],
            "clause_id": ",".join(f["hit_clauses"][:3]),
            "delta": f["net_delta"],
            "note": f["explain"],
        }
        for f in file_impacts
        if f["overall"] == "up"
    ]
    down_files = [
        {
            "file": f["file"],
            "clause_id": ",".join(f["hit_clauses"][:3]),
            "delta": f["net_delta"],
            "note": f["explain"],
        }
        for f in file_impacts
        if f["overall"] == "down"
    ]
    mapped_flat = [
        {
            "file": f["file"],
            "clause_id": ",".join(f["hit_clauses"][:3]),
            "delta": f["net_delta"],
            "note": f["explain"],
        }
        for f in file_impacts
        if f["overall"] == "mapped"
    ]

    summary_parts = []
    if before is None:
        summary_parts.append("首次快照（无历史对照）。")
    elif att_delta is None:
        summary_parts.append("达成指数无法对比。")
    elif att_delta > 0.05:
        summary_parts.append(
            f"达成指数上升 {att_delta} 分（{(before or {}).get('attainment_index')} → {after.get('attainment_index')}）。"
        )
    elif att_delta < -0.05:
        summary_parts.append(
            f"达成指数下降 {abs(att_delta)} 分（{(before or {}).get('attainment_index')} → {after.get('attainment_index')}）。"
        )
    else:
        summary_parts.append(
            f"加权达成指数持平（{(before or {}).get('attainment_index')} → {after.get('attainment_index')}）。"
            "持平≠没有影响：下方「文件×条款」矩阵显示本批材料命中了哪些工程标准；"
            "若格子为「已关联」而分数未升，通常是同类证据已存在或仍停留在 E1。"
        )
    if up_files:
        summary_parts.append("抬分文件：" + "、".join(x["file"] for x in up_files[:5]) + "。")
    if down_files:
        summary_parts.append("拉分/需复查：" + "、".join(x["file"] for x in down_files[:5]) + "。")
    if mapped_flat and not up_files and not down_files:
        summary_parts.append(
            "本批已关联标准但条款分未变的文件："
            + "、".join(x["file"] for x in mapped_flat[:5])
            + "。"
        )
    if rejected_files:
        summary_parts.append(f"另有 {len(rejected_files)} 个文件被拒绝入库（不计入评分）。")

    changed = [r for r in clause_deltas if r["direction"] != "flat"]
    return {
        "before_id": (before or {}).get("snapshot_id"),
        "after_id": after.get("snapshot_id"),
        "course_id": after.get("course_id"),
        "course_name": after.get("course_name"),
        "attainment": {
            "before": (before or {}).get("attainment_index"),
            "after": after.get("attainment_index"),
            "delta": att_delta if att_delta is not None else 0,
        },
        "verdict": {
            "before": (before or {}).get("verdict"),
            "after": after.get("verdict"),
        },
        "files": {
            "added": added,
            "removed": removed,
            "batch_accepted": focus_names,
            "batch_rejected": [
                Path(str(it.get("path") or it.get("file_name") or "")).name for it in rejected_files
            ],
        },
        "clause_deltas": clause_deltas,
        "file_impacts": file_impacts,
        "impact_matrix": {"cols": matrix_cols, "rows": focus_names, "cells": matrix_cells},
        "likely_score_up_files": up_files,
        "check_score_down_files": down_files,
        "mapped_no_score_change": mapped_flat,
        "changed_clause_count": len(changed),
        "legend": {
            "up": "该文件命中的条款分数上升",
            "down": "该文件命中的条款分数下降（需复查）",
            "hit": "文件已关联该条款，但分数未变",
            "bar": "双条对比：浅色=导入前，深色=导入后；右侧数字为 Δ",
        },
        "summary": "".join(summary_parts),
    }


def _explain_clause_change(
    direction: str,
    delta: float | None,
    related: list[str],
    before_ind: dict,
    after_ind: dict,
    *,
    entry: str | None = None,
    after_score: float | None = None,
    before_att: float | None = None,
) -> str:
    if entry == "new":
        if direction == "down":
            return (
                f"条款新纳入评分（得分 {after_score}），低于原加权达成指数 {before_att}，"
                f"会拉低均值（对指数贡献约 {delta}）"
            )
        if direction == "up":
            return (
                f"条款新纳入评分（得分 {after_score}），高于原加权达成指数 {before_att}，"
                f"抬升均值（对指数贡献约 +{delta}）"
            )
        return f"条款新纳入评分（得分 {after_score}），接近原指数，加权基本持平"
    if entry == "drop":
        if direction == "down":
            return f"条款退出可评集合（原分较高），拉低加权（贡献约 {delta}）"
        if direction == "up":
            return f"条款退出可评集合（原分偏低），抬升加权（贡献约 +{delta}）"
        return "条款退出可评集合，对加权影响很小"
    if direction == "up":
        return f"分数 +{delta}；证据档 {before_ind.get('evidence_level') or '—'}→{after_ind.get('evidence_level') or '—'}"
    if direction == "down":
        return f"分数 {delta}；证据档 {before_ind.get('evidence_level') or '—'}→{after_ind.get('evidence_level') or '—'}，建议检查新增材料实质内容"
    if related:
        bl = before_ind.get("evidence_level")
        al = after_ind.get("evidence_level")
        if bl and al and bl == al:
            return f"已有同类支撑，证据仍为 {al}，新增文件未把等级推高，故分数持平"
        return "新增文件已挂到该条款，但规则得分未超过原有水平"
    return "本批材料未命中该条款"


def _explain_file_overall(overall: str, hit_clauses: list[str], impacts: list[dict]) -> str:
    if overall == "none":
        return "未识别到与焦点条款的明确关联（仍已入库，可在金字塔/佐证中查看）"
    clauses = "、".join(hit_clauses[:4]) or "—"
    net = round(sum((i.get("delta") or 0) for i in impacts), 1)
    if overall == "up":
        ups = [f"{i['clause_id']}(+{i['delta']})" for i in impacts if i.get("direction") == "up"]
        dns = [f"{i['clause_id']}({i['delta']})" for i in impacts if i.get("direction") == "down"]
        extra = f"；另有下降 { '；'.join(dns) }" if dns else ""
        return f"净抬分 Δ{net:+}：{'；'.join(ups) or '综合抬升'}{extra}"
    if overall == "down":
        dns = [f"{i['clause_id']}({i['delta']})" for i in impacts if i.get("direction") == "down"]
        ups = [f"{i['clause_id']}(+{i['delta']})" for i in impacts if i.get("direction") == "up"]
        extra = f"；另有上升 { '；'.join(ups) }" if ups else ""
        return f"净拉分 Δ{net:+}：{'；'.join(dns) or '综合下降'}{extra}（请复查新增材料质量）"
    return f"已关联 {clauses}，净影响约 Δ{net:+}，对应条款分基本未变（常见：原课已有同类证据或仍停在 E1）"


def _clauses_for_file(name: str, item: dict[str, Any], clause_ids: list[str]) -> list[str]:
    hits = []
    for cid in clause_ids:
        if name in _relate_files_to_clause(cid, [name], [item]):
            hits.append(cid)
    # 分类器直接给出的 clause
    c = item.get("clause_id")
    if c in clause_ids and c not in hits:
        hits.insert(0, c)
    return hits


def _relate_files_to_clause(
    clause_id: str, names: list[str], accepted: list[dict[str, Any]]
) -> list[str]:
    """用分类 slot/clause 与文件名关键词，粗关联到条款。"""
    slot_map = {
        "4.3.4": {"04_experiments", "07_assignments"},
        "4.3.5": {"04_experiments", "06_resources"},
        "4.4.4": {"04_experiments"},
        "4.6.1": {"06_resources"},
        "4.7.1": {"03_course", "07_assignments"},
        "4.1.3": {"07_assignments", "03_course"},
    }
    kw_map = {
        "4.3.4": ["实验", "数据", "分析", "测量", "报告", "串口"],
        "4.3.5": ["示波器", "工具", "软件", "仪器", "STM32", "仿真", "串口"],
        "4.4.4": ["实验", "指导", "项目", "补充"],
        "4.6.1": ["设备", "安全", "实验室", "清单", "须知"],
        "4.7.1": ["改进", "评价", "达成", "评分", "持续"],
        "4.1.3": ["形成性", "评价", "评分", "过程", "学生报告", "样例"],
    }
    slots = slot_map.get(clause_id) or set()
    kws = kw_map.get(clause_id) or []
    hit: list[str] = []

    by_name = {
        Path(str(it.get("path") or it.get("file_name") or "")).name: it for it in accepted
    }
    for name in names:
        it = by_name.get(name) or {}
        clause = it.get("clause_id")
        slot = it.get("slot")
        if clause == clause_id or (slot and slot in slots):
            hit.append(name)
            continue
        if any(k in name for k in kws):
            hit.append(name)
    return hit


def snapshot_and_diff_after_import(
    course_id: str,
    *,
    db_path: Path | str | None = None,
    mode: str = "supplement",
    before: dict[str, Any] | None = None,
    accepted: list[dict[str, Any]] | None = None,
    rejected: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """导入成功后：保存 after 快照并与 before 对比。"""
    after = capture_course_snapshot(
        course_id,
        db_path=db_path,
        trigger=f"post_{mode}",
        batch={
            "accepted": [Path(str(x.get("path") or "")).name for x in (accepted or [])],
            "rejected": [Path(str(x.get("path") or "")).name for x in (rejected or [])],
        },
    )
    diff = diff_snapshots(before, after, accepted_files=accepted, rejected_files=rejected)
    # 持久化最近一次 diff，便于分析页直接读取
    diff_path = _course_dir(course_id) / "latest_diff.json"
    diff_path.write_text(json.dumps(diff, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"before": before, "after": after, "diff": diff}


def load_latest_diff(course_id: str) -> dict[str, Any] | None:
    p = _course_dir(course_id) / "latest_diff.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
