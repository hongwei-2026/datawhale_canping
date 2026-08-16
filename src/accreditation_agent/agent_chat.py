"""认证助手：RAG/检索增强对话（规则检索 + 可选 DeepSeek）。"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from .analyze_history import load_latest_diff
from .db import ROOT
from .lab_import import DEFAULT_DB


def _summarize_selection(
    ref_type: str,
    title: str,
    payload: dict[str, Any],
    sel: dict[str, Any],
) -> str:
    """把前端引用块压成可读摘要（指标/图谱/优化等）。"""
    p = payload or {}
    parts = [f"类型={ref_type}", f"标题={title}"]
    if sel.get("clause_id") or p.get("clause_id"):
        parts.append(f"条款={sel.get('clause_id') or p.get('clause_id')}")
    if sel.get("course_id") or p.get("course_id"):
        parts.append(f"课程={sel.get('course_id') or p.get('course_id')}")

    if ref_type == "metric":
        parts.append(
            f"指标 {p.get('name') or p.get('key')} = {p.get('value')}{p.get('unit') or ''}；算法：{p.get('how') or ''}"
        )
    elif ref_type in ("heatmap", "heatmap_cell"):
        parts.append(
            f"热力 {p.get('course') or p.get('course_name') or ''} × {p.get('clause_id') or ''} "
            f"分={p.get('score')} 达成={p.get('attainment')}"
        )
    elif ref_type == "radar":
        inds = p.get("indicators") or []
        short = "；".join(
            f"{i.get('clause_id')}={i.get('avg_score')}({i.get('verdict')})" for i in inds[:8]
        )
        parts.append(f"雷达维度：{short}")
    elif ref_type == "optimize_item":
        acts = p.get("actions") or []
        parts.append(
            f"优化建议 {p.get('clause_id')} {p.get('title') or ''}："
            + ("；".join(str(a) for a in acts[:6]) if acts else "（无动作列表）")
        )
    elif ref_type in ("graph_node", "graph_coverage"):
        parts.append(
            f"图谱 L{p.get('layer')} {p.get('layer_title') or ''} · "
            f"{p.get('node_type') or 'coverage'} {p.get('label') or p.get('reason') or ''}"
        )
    elif ref_type in ("handbook_section", "handbook"):
        parts.append(
            f"使用手册章节「{p.get('title') or title}」原文摘要："
            f"{str(p.get('text') or '')[:900]}"
        )
    elif ref_type == "standard_text":
        parts.append(f"标准原文摘要：{str(p.get('text') or '')[:500]}")
    elif ref_type == "reason_card":
        parts.append(
            f"原因：{p.get('title')}。依据：{p.get('detail') or ''}。"
            f"优化：{p.get('optimize') or ''}。证据：{p.get('evidence') or ''}"
        )
    elif ref_type in ("content_audit",):
        parts.append(
            f"抽检 {p.get('file_name')} 实质={p.get('substance')} 表面={p.get('superficial')} "
            f"结论={p.get('verdict')}；缺口={p.get('gap_note') or ''}；红旗={p.get('red_flags') or []}"
        )
    elif ref_type in ("pyramid_layer", "pyramid_item", "support_matrix"):
        parts.append(json.dumps(p, ensure_ascii=False)[:900])
    elif ref_type in ("verdict", "course_card", "pyramid_course", "course_indicator", "indicator_row"):
        parts.append(json.dumps(p, ensure_ascii=False)[:900])
    else:
        parts.append(json.dumps(p or sel, ensure_ascii=False)[:900])
    return " | ".join(parts)


def _retrieve(
    *,
    course_id: str | None,
    clause_id: str | None,
    message: str,
    selections: list[dict[str, Any]],
    db_path: Path | str | None,
    page: str | None = None,
    role: str | None = None,
) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []

    # 0) 使用手册知识库（操作引导 / 手册页优先；按端过滤）
    try:
        from .handbook_kb import retrieve_handbook_chunks

        chunks.extend(
            retrieve_handbook_chunks(
                message or "",
                page=page,
                role=role,
                limit=4 if page == "handbook" else 3,
            )
        )
    except Exception:
        pass

    # 1) 用户框选/点选的前端块 — 最高优先
    for sel in selections or []:
        payload = sel.get("payload") or {}
        ref_type = sel.get("ref_type") or "block"
        title = sel.get("title") or sel.get("ref_id") or "所选结果块"
        # 按类型压缩成可读摘要，便于规则/LLM 回答
        summary = _summarize_selection(ref_type, title, payload, sel)
        chunks.append(
            {
                "type": "selection",
                "title": f"[{ref_type}] {title}",
                "text": summary[:1400],
                "meta": {
                    "ref_id": sel.get("ref_id"),
                    "ref_type": ref_type,
                    "clause_id": sel.get("clause_id") or payload.get("clause_id"),
                    "course_id": sel.get("course_id") or payload.get("course_id"),
                },
            }
        )

    db = Path(db_path) if db_path else DEFAULT_DB

    # 2) 材料影响 diff
    if course_id:
        diff = load_latest_diff(course_id)
        if diff:
            chunks.append(
                {
                    "type": "history",
                    "title": "最近一次补充材料影响",
                    "text": json.dumps(
                        {
                            "summary": diff.get("summary"),
                            "attainment": diff.get("attainment"),
                            "file_impacts": (diff.get("file_impacts") or [])[:8],
                            "clause_deltas": [
                                {
                                    "clause_id": r.get("clause_id"),
                                    "before": r.get("before"),
                                    "after": r.get("after"),
                                    "delta": r.get("delta"),
                                    "why": r.get("why"),
                                }
                                for r in (diff.get("clause_deltas") or [])[:8]
                            ],
                        },
                        ensure_ascii=False,
                    )[:3500],
                    "meta": {"course_id": course_id},
                }
            )

        # 3) 课程结构分析摘要
        try:
            from .lab_analyze import analyze_course_lab

            rep = analyze_course_lab(
                course_id, db_path=db, content_audit=False, content_ai=False
            )
            inds = []
            for ind in rep.get("indicators") or []:
                if ind.get("status") == "未纳入":
                    continue
                if clause_id and ind.get("clause_id") != clause_id:
                    # 仍保留，但后面排序会加权
                    pass
                inds.append(
                    {
                        "clause_id": ind.get("clause_id"),
                        "title": ind.get("title"),
                        "score": ind.get("score"),
                        "evidence_level": ind.get("evidence_level"),
                        "verdict": ind.get("verdict") or ind.get("status"),
                        "headline": ind.get("headline"),
                        "optimize": (ind.get("optimize") or [])[:3],
                    }
                )
            chunks.append(
                {
                    "type": "course_report",
                    "title": f"课程分析：{rep.get('course_name')}",
                    "text": json.dumps(
                        {
                            "attainment_index": (rep.get("stats") or {}).get("attainment_index"),
                            "verdict": (rep.get("conclusion") or {}).get("verdict"),
                            "headline": (rep.get("conclusion") or {}).get("headline"),
                            "indicators": inds,
                        },
                        ensure_ascii=False,
                    )[:4000],
                    "meta": {"course_id": course_id},
                }
            )
        except Exception as e:
            chunks.append(
                {
                    "type": "error",
                    "title": "课程分析暂不可用",
                    "text": str(e),
                    "meta": {},
                }
            )

    # 4) 标准短摘（本地 JSON）
    focus_clauses = []
    if clause_id:
        focus_clauses.append(clause_id)
    for sel in selections or []:
        c = sel.get("clause_id") or (sel.get("payload") or {}).get("clause_id")
        if c and c not in focus_clauses:
            focus_clauses.append(c)
    m = re.search(r"(4\.\d+(?:\.\d+)*)", message or "")
    if m and m.group(1) not in focus_clauses:
        focus_clauses.append(m.group(1))

    standards_dir = ROOT / "data" / "standards"
    for cid in focus_clauses[:4]:
        # 尝试常见文件名
        candidates = list(standards_dir.glob(f"*{cid.replace('.', '')}*")) + list(
            standards_dir.glob(f"*{cid}*")
        )
        for p in candidates[:1]:
            try:
                raw = p.read_text(encoding="utf-8")[:800]
            except OSError:
                continue
            chunks.append(
                {
                    "type": "standard",
                    "title": f"标准摘录 {cid}",
                    "text": raw,
                    "meta": {"clause_id": cid, "path": str(p.name)},
                }
            )
            break

    return chunks


def _rule_answer(
    message: str,
    chunks: list[dict[str, Any]],
    selections: list[dict[str, Any]],
) -> dict[str, Any]:
    """无 API Key 时的确定性回答：紧扣所选块与检索结果。"""
    lines = []
    used = []

    sels = [c for c in chunks if c["type"] == "selection"]
    hist = next((c for c in chunks if c["type"] == "history"), None)
    report = next((c for c in chunks if c["type"] == "course_report"), None)
    standards = [c for c in chunks if c["type"] == "standard"]
    handbook = [c for c in chunks if c["type"] == "handbook"]

    if handbook and (
        not sels
        or any(k in (message or "") for k in ("怎么", "如何", "步骤", "手册", "操作", "入库", "终审"))
    ):
        lines.append("**操作说明（使用手册）：**")
        for c in handbook[:3]:
            snippet = (c.get("text") or "").replace("\n", " ")[:320]
            lines.append(f"- **{c['title']}**：{snippet}")
            used.append(
                {
                    "type": "handbook",
                    "title": c["title"],
                    "ref": (c.get("meta") or {}).get("handbook_id"),
                }
            )

    if sels:
        lines.append(f"**先看你选中的 {len(sels)} 块结果：**")
        for c in sels:
            lines.append(f"- {c['title']}：`{c['text'][:280]}`")
            used.append({"type": "selection", "title": c["title"], "ref": (c.get("meta") or {}).get("ref_id")})
        # 常见问题：黄条 vs 绿徽章
        blob = " ".join(c["text"] for c in sels) + (message or "")
        if "黄" in blob or "绿" in blob or "条" in message or "颜色" in message:
            lines.append(
                "**关于条颜色：** 进度条的**长度和颜色都按均分**（绿≥75 / 黄55–74 / 更低偏橙红）；"
                "右上角徽章是**证据结论**（如「仅支撑诊断」「局部可支撑」），跟条颜色不是同一套编码，所以可能出现「黄条更长、另一条徽章却更绿」。"
            )

    if hist:
        try:
            data = json.loads(hist["text"])
        except json.JSONDecodeError:
            data = {}
        att = data.get("attainment") or {}
        lines.append(
            f"**材料影响：** {data.get('summary') or '有最近一次补充对比'} "
            f"（达成指数 {att.get('before')}→{att.get('after')}，Δ {att.get('delta')}）。"
        )
        ups = [f for f in (data.get("file_impacts") or []) if f.get("overall") == "up"]
        downs = [f for f in (data.get("file_impacts") or []) if f.get("overall") == "down"]
        mapped = [f for f in (data.get("file_impacts") or []) if f.get("overall") == "mapped"]
        if ups:
            lines.append("抬分文件：" + "、".join(f.get("file", "") for f in ups[:5]))
        if downs:
            lines.append("拉分文件：" + "、".join(f.get("file", "") for f in downs[:5]))
        if mapped and not ups and not downs:
            lines.append(
                "本批多为「已关联条款但分未变」；若你刚导入的是 UP/DOWN 测试包，请确认文件名含抬分/拉分关键词后刷新分析页。"
            )
        used.append({"type": "history", "title": hist["title"], "ref": "latest_diff"})

    if report:
        try:
            data = json.loads(report["text"])
        except json.JSONDecodeError:
            data = {}
        lines.append(
            f"**当前课程诊断：** {data.get('verdict')}；达成指数 {data.get('attainment_index')}。"
            f"{data.get('headline') or ''}"
        )
        # 针对问题中的条款
        m = re.search(r"(4\.\d+(?:\.\d+)*)", message or "")
        cid = m.group(1) if m else None
        if not cid and selections:
            cid = selections[0].get("clause_id") or (selections[0].get("payload") or {}).get("clause_id")
        if cid:
            hit = next((i for i in (data.get("indicators") or []) if i.get("clause_id") == cid), None)
            if hit:
                lines.append(
                    f"**{cid}：** 分 {hit.get('score')} · {hit.get('evidence_level')} · {hit.get('verdict')}。"
                    f"{hit.get('headline') or ''}"
                )
                opts = hit.get("optimize") or []
                if opts:
                    lines.append("**建议下一步：** " + "；".join(opts[:3]))
        used.append({"type": "course_report", "title": report["title"], "ref": "analyze_course"})

    for s in standards[:2]:
        lines.append(f"**标准摘录（{s['title']}）：** {s['text'][:220]}…")
        used.append({"type": "standard", "title": s["title"], "ref": (s.get("meta") or {}).get("path")})

    if not lines:
        lines.append(
            "我还没有足够的课程上下文。你可以：① 打开「使用手册」查看步骤；"
            "② 在分析页打开某课或框选结果块再提问；③ 先补充材料并查看「补充材料影响」。"
        )

    lines.append(
        "\n> 说明：本回答基于使用手册知识库、规则引擎结果与检索块，不是专业认证正式结论。"
        "配置 `DEEPSEEK_API_KEY` 后可启用模型润色。"
    )

    actions = []
    if handbook:
        actions.append("打开顶部「使用手册」对照完整步骤")
    if hist:
        actions.append("打开结果分析 → 补充材料影响")
    if any("拉分" in (l or "") for l in lines) or "DOWN" in (message or "").upper():
        actions.append("用抬分测试包补充优质材料")
    if any("抬分" in (l or "") for l in lines):
        actions.append("对比双条图确认哪些条款上升")

    return {
        "answer_markdown": "\n\n".join(lines),
        "used_selections": [s.get("ref_id") for s in (selections or []) if s.get("ref_id")],
        "citations": used,
        "suggested_actions": actions,
        "mode": "rule_rag",
    }


def _llm_answer(message: str, chunks: list[dict[str, Any]], selections: list[dict[str, Any]]) -> dict[str, Any] | None:
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        return None
    try:
        from .content_audit import _deepseek_chat, _load_env

        _load_env()
    except Exception:
        return None

    corpus = []
    for i, c in enumerate(chunks[:10], 1):
        corpus.append(f"[{i}] ({c['type']}) {c['title']}\n{c['text'][:1500]}")

    system = {
        "role": "system",
        "content": (
            "你是工程教育认证（实验教学）分析助手。只根据给定检索块回答，不要编造库中不存在的文件或分数。"
            "检索块中 type=handbook 的内容来自《使用手册》知识库，回答操作/步骤类问题必须优先依据手册。"
            "若用户选了前端结果块，必须先解释这些块。"
            "输出 JSON：answer_markdown, citations(list of {type,title,ref}), suggested_actions(list of string)。"
            "声明：这是实验室景诊断，不是专业认证正式达标结论。"
        ),
    }
    user = {
        "role": "user",
        "content": (
            f"用户问题：{message}\n\n"
            f"用户选中块数：{len(selections or [])}\n\n"
            f"检索块：\n" + "\n\n".join(corpus)
        ),
    }
    try:
        # content_audit 的 deepseek 强制 json_object，正好
        raw = _deepseek_chat([system, user], timeout=60)
        data = json.loads(raw)
        return {
            "answer_markdown": data.get("answer_markdown") or raw,
            "used_selections": [s.get("ref_id") for s in (selections or []) if s.get("ref_id")],
            "citations": data.get("citations") or [],
            "suggested_actions": data.get("suggested_actions") or [],
            "mode": "llm_rag",
        }
    except Exception as e:
        fallback = _rule_answer(message, chunks, selections)
        fallback["mode"] = "rule_rag_fallback"
        fallback["llm_error"] = str(e)
        return fallback


def chat(
    message: str,
    *,
    context: dict[str, Any] | None = None,
    selections: list[dict[str, Any]] | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    context = context or {}
    selections = selections or []
    course_id = context.get("course_id")
    clause_id = context.get("clause_id")
    page = context.get("page")
    role = context.get("role")
    chunks = _retrieve(
        course_id=course_id,
        clause_id=clause_id,
        message=message or "",
        selections=selections,
        db_path=db_path,
        page=page,
        role=role,
    )
    llm = _llm_answer(message or "", chunks, selections)
    if llm:
        out = llm
    else:
        out = _rule_answer(message or "", chunks, selections)
    out["chunk_count"] = len(chunks)
    out["context"] = {"course_id": course_id, "clause_id": clause_id, "page": context.get("page")}
    return out
