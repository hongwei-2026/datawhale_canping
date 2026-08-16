"""ZIP 文件自动分类 Agent：规范仅作参考，任意 ZIP 可入库。

策略：
1. 规则启发（路径/文件名关键词）——始终可用
2. 可选 DeepSeek 对未识别项做补充分类
3. 无法归类 / 充数 → 拒绝入库（宁可缺材料，不作假）
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from .zip_package import CHAIN_DIRS, load_level2_clauses

# 目标槽位
SLOT_CHAIN = set(CHAIN_DIRS)
CLAUSE_IDS = [c["clause_id"] for c in load_level2_clauses()]

# 文件名/路径关键词 → 链目录
KEYWORD_MAP: list[tuple[list[str], str]] = [
    (["大纲", "syllabus", "课程目标", "教学大纲", "考核方案", "评价方法", "课程设计"], "03_course"),
    (["实验室", "设备", "仪器", "工具", "软件", "安全须知", "resource", "清单"], "06_resources"),
    (["实验指导", "指导书", "lab_guide", "实验项目", "实验讲义", "操作步骤", "实验0", "实验1", "实验2", "实验一", "实验二", "补充_"], "04_experiments"),
    (["实验"], "04_experiments"),  # 泛匹配放后面；「实验室」已优先进资源
    (["实验报告", "学生报告", "作业", "assignment", "作品", "评分表", "形成性"], "07_assignments"),
    (["知识点", "knowledge", "理论要点"], "05_knowledge"),
    (["技能", "skill", "能力点"], "02_skills"),
    (["毕业要求", "outcome", "指标点", "达成"], "01_outcomes"),
    (["旅游", "攻略", "美食", "空话", "套话"], "uncategorized"),
]

ROLE_EVIDENCE = {
    "03_course": ("E-4.1", "syllabus"),
    "04_experiments": ("E-LAB-GUIDE", "lab_guide"),
    "07_assignments": ("E-ASSIGN", "report"),
    "06_resources": ("E-LAB-GUIDE", "resource_doc"),
    "05_knowledge": ("E-4.1", "knowledge_doc"),
    "02_skills": ("E-4.1", "skill_doc"),
    "01_outcomes": ("E-4.1", "outcome_doc"),
    "uncategorized": ("E-LAB-GUIDE", "other"),
}

SLOT_PLAIN = {
    "01_outcomes": "毕业要求/指标点说明（证明本课支撑哪些毕业要求）",
    "02_skills": "技能训练说明（本课训练哪些可观察技能）",
    "03_course": "课程大纲/目标/考核（证明教学设计与评价方式）",
    "04_experiments": "实验指导书/项目材料（证明有真实实验教学活动）",
    "05_knowledge": "知识点讲义/预习材料（支撑工程知识传授）",
    "06_resources": "实验室设备/软件/安全材料（证明实验条件与安全）",
    "07_assignments": "学生报告/评分表/过程评价（证明学习成果与形成性评价）",
    "standards": "工程标准条款佐证（直接挂到具体 CEEAA 条款）",
    "uncategorized": "未能归入能力链或标准条款",
}

CONTENT_SIGNALS = [
    ("实验目的", "含实验目的"),
    ("实验步骤", "含操作步骤"),
    ("注意事项", "含安全/注意事项"),
    ("示波器", "提及实验仪器（示波器）"),
    ("Multisim", "提及仿真工具"),
    ("评分", "含评分/评价要素"),
    ("数据", "含数据/测量相关描述"),
    ("波形", "含波形/结果观察"),
    ("课程目标", "含课程目标"),
    ("考核", "含考核方式"),
    ("学时", "含学时安排"),
    ("设备", "含设备清单要素"),
    ("安全", "含安全相关内容"),
]


def slot_plain(slot: str | None) -> str:
    return SLOT_PLAIN.get(slot or "", slot or "未知类别")


def _content_signal_hits(text: str) -> list[str]:
    t = text or ""
    hits = []
    for kw, label in CONTENT_SIGNALS:
        if kw in t:
            hits.append(label)
    return hits[:6]


def _path_reason(root_parts: list[str], slot: str, name: str, clause_id: str | None) -> str:
    """把「在某某目录」写成可核对的人话。"""
    folder = root_parts[0] if root_parts else ""
    parent = "/".join(root_parts[:-1]) if len(root_parts) > 1 else folder
    if slot == "04_experiments":
        exp = root_parts[1] if len(root_parts) >= 2 else ""
        base = (
            f"文件位于实验目录「{parent}/」，文件名「{name}」。"
            f"按课程包规范，该位置对应「{slot_plain('04_experiments')}」。"
        )
        if exp and not exp.lower().endswith((".pdf", ".docx", ".doc", ".txt", ".md")):
            base += f"所属实验单元：{exp}。"
        if clause_id:
            base += f"路径/文件名还指向条款 {clause_id}（实验教学相关佐证）。"
        return base
    if slot == "standards":
        base = (
            f"文件位于标准佐证目录「{parent}/」，文件名「{name}」。"
            f"该位置用于挂接具体工程认证条款。"
        )
        if clause_id:
            base += f"已识别条款编号 {clause_id}。"
        else:
            base += "但未能识别具体条款编号，因此不能作为有效佐证入库。"
        return base
    if slot in SLOT_PLAIN and slot != "uncategorized":
        return (
            f"文件位于能力链目录「{folder}/」（完整相对路径前缀「{parent}/」），"
            f"文件名「{name}」。按规范，该目录专门存放「{slot_plain(slot)}」，"
            f"因此系统将其归入此类，而不是当成无关附件。"
        )
    return f"文件「{name}」路径为「{'/'.join(root_parts)}」，未能可靠对应能力链目录。"


def _skip(name: str) -> bool:
    low = name.lower()
    return low in {".gitkeep", "thumbs.db", ".ds_store"} or low.startswith("readme")


def list_package_files(root: Path) -> list[Path]:
    files = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or _skip(p.name):
            continue
        if p.name.lower() in {"meta.json", "links.json"}:
            continue
        # 跳过规范模板占位
        rel = str(p.relative_to(root)).replace("\\", "/")
        if "/years/" in f"/{rel}/" and p.name.upper().startswith("README"):
            continue
        files.append(p)
    return files


def _guess_clause(rel: str, name: str) -> str | None:
    m = re.search(r"(4\.\d+(?:\.\d+)*)", rel.replace("\\", "/") + " " + name)
    if m and m.group(1) in CLAUSE_IDS:
        return m.group(1)
    # 标题关键词粗映射
    text = name + rel
    hints = [
        ("研究", "4.3.4"),
        ("现代工具", "4.3.5"),
        ("实验", "4.4.4"),
        ("形成性", "4.1.3"),
        ("持续改进", "4.7.1"),
        ("实验室", "4.6.1"),
        ("安全", "4.6.1"),
        ("工程知识", "4.3.1"),
    ]
    for kw, cid in hints:
        if kw in text:
            return cid
    return None


def _snippet(path: Path, n: int = 1200) -> str:
    """抽取正文片段，供规则与 AI 看内容（不只看路径）。"""
    try:
        suf = path.suffix.lower()
        if suf in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}:
            try:
                from .vision_caption import caption_image

                cap = caption_image(path, max_chars=n)
                return (cap.get("text") or "")[:n]
            except Exception as e:
                return f"[图片材料] {path.name}；识图失败：{e}"[:n]
        if suf in {".txt", ".md", ".json", ".csv", ".log"}:
            return path.read_text(encoding="utf-8", errors="ignore")[:n]
        if suf == ".docx":
            try:
                from docx import Document

                doc = Document(str(path))
                parts = [p.text for p in doc.paragraphs if p.text and p.text.strip()]
                return "\n".join(parts)[:n]
            except Exception:
                return ""
        if suf == ".pdf":
            try:
                from pypdf import PdfReader

                reader = PdfReader(str(path))
                texts = []
                for page in reader.pages[:3]:
                    texts.append(page.extract_text() or "")
                return "\n".join(texts)[:n]
            except Exception:
                return ""
        # 其它：尽量走通用抽取
        try:
            from .content_audit import extract_text

            ex = extract_text(path, max_chars=n)
            return (ex.get("text") or "")[:n]
        except Exception:
            return ""
    except Exception:
        return ""


def _is_assignment_design_doc(name: str, rel: str = "", text: str = "") -> bool:
    """教师端自动生成的「布置作业对照」：审包对照清单，非充数，默认不必入库。"""
    low = (name or "").strip().lower()
    rel_l = (rel or "").replace("\\", "/").lower()
    if "布置作业对照说明" in (name or "") or "布置作业对照说明" in rel_l:
        return True
    if low in {"assignment_design.txt", "assignment_对照.txt"}:
        return True
    t = text or ""
    if "教师布置作业对照说明" in t and ("关联实验" in t or "提交统计" in t or "布置说明" in t):
        return True
    return False


def _looks_like_package_meta_content(name: str, text: str) -> bool:
    """正文像交接/索引元数据，而非教学证据。"""
    # 布置对照说明不当元数据/充数排除
    if _is_assignment_design_doc(name, text=text):
        return False
    low_name = (name or "").lower()
    t = (text or "").strip()
    if low_name in {
        "meta.json",
        "links.json",
        "pack_info.json",
        "pack_manifest.json",
        "assignment_design.json",
        "experiments_index.json",
        "accred_handoff.txt",
    }:
        return True
    if not t:
        return False
    meta_markers = (
        '"links"',
        '"packaged_by"',
        '"accepted_submission_count"',
        '"source": "teacher_end"',
        "ACCRED_HANDOFF",
        "教师端打包",
        "checklist_for_accred",
    )
    hits = sum(1 for m in meta_markers if m in t)
    if hits >= 1 and len(t) < 2500:
        return True
    if '"links": []' in t.replace(" ", "") or '"links":[]' in t.replace(" ", ""):
        return True
    return False


def _mark_assignment_design(it: dict[str, Any]) -> dict[str, Any]:
    """布置对照：供人工核对，默认不入库；若终审勾选则归入 03_course。"""
    it["slot"] = "03_course"
    it["method"] = "content+checklist"
    it["confidence"] = max(float(it.get("confidence") or 0), 0.82)
    it["matched_by"] = "布置作业对照清单（审包用）"
    it["quality_hint"] = "checklist"
    it["is_meta_content"] = False
    it["note"] = (
        "这是教师端生成的「布置作业对照说明」：列出作业标题、关联实验、截止与采信统计，"
        "用于认证端人工核对实验/作业设计是否与学生证据一致。"
        "属于审包对照清单，不是充数材料；库内通常已有布置记录，默认不必再入库。"
        "若需留档，可在终审中改选「采纳入库」并归入课程材料。"
    )[:500]
    return it


def _apply_content_review(it: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    """在路径/文件名启发后再看正文，必要时降置信或改判。"""
    snip = it.get("snippet") or ""
    if not snip and path is not None and path.is_file():
        snip = _snippet(path)
        it["snippet"] = snip
    name = Path(str(it.get("path") or "")).name
    rel = str(it.get("path") or "")
    if _is_assignment_design_doc(name, rel, snip):
        return _mark_assignment_design(it)

    signals = _content_signal_hits(snip)
    if signals:
        it["content_signals"] = signals
        # 补一句内容依据，便于前端展示
        base = it.get("note") or ""
        extra = "正文抽检命中：" + "、".join(signals) + "。"
        if extra not in base:
            it["note"] = (base + " " + extra).strip()[:500]

    if _looks_like_package_meta_content(name, snip):
        it["slot"] = "uncategorized"
        it["method"] = "content"
        it["confidence"] = 0.15
        it["quality_hint"] = "irrelevant"
        it["matched_by"] = "正文判定：交接/索引元数据"
        it["note"] = (
            f"已阅读文件正文：内容像认证包交接/索引元数据（如 links、pack_info），"
            f"不是毕业要求或实验教学证据，不应写入「{slot_plain(it.get('path_slot') or '01_outcomes')}」类材料。"
            f"建议排除合入。"
        )
        it["is_meta_content"] = True
        return it

    # 路径给了高置信，但正文几乎空 / 无任何教学信号 → 降置信，逼 AI 复核
    if float(it.get("confidence") or 0) >= 0.85 and len((snip or "").strip()) < 40:
        it["confidence"] = min(float(it.get("confidence") or 0), 0.45)
        it["matched_by"] = (it.get("matched_by") or "") + " · 正文过短需复核"
        it["note"] = (
            (it.get("note") or "")
            + " 系统已抽读正文，但可核对教学要素很少，不能仅凭目录入库。"
        ).strip()[:500]
        it["method"] = f"{it.get('method') or 'path'}+content_weak"
    elif float(it.get("confidence") or 0) >= 0.85 and not signals:
        # 有正文但无教学信号：降一点，让 AI 按内容复核能否支撑该目录
        it["confidence"] = min(float(it.get("confidence") or 0), 0.5)
        it["matched_by"] = (it.get("matched_by") or "") + " · 正文未命中教学要素"
        it["method"] = f"{it.get('method') or 'path'}+content_check"
        it["note"] = (
            (it.get("note") or "")
            + " 虽在规范目录下，但正文抽检未见实验目的/步骤/考核等要素，需按内容复核。"
        ).strip()[:500]
    return it


def heuristic_classify(root: Path, file_path: Path) -> dict[str, Any]:
    rel = str(file_path.relative_to(root)).replace("\\", "/")
    name = file_path.name
    parts = rel.split("/")
    snippet = _snippet(file_path)

    # 已在规范目录中
    if parts and parts[0] in SLOT_CHAIN:
        slot = parts[0]
        clause = _guess_clause(rel, name)
        if slot == "04_experiments" and len(parts) >= 2:
            exp_key = (
                parts[1]
                if not parts[1].lower().endswith((".pdf", ".docx", ".doc", ".txt", ".md"))
                else Path(parts[1]).stem
            )
            it = {
                "path": rel,
                "slot": slot,
                "path_slot": slot,
                "exp_key": exp_key,
                "clause_id": clause,
                "method": "path",
                "confidence": 0.95,
                "matched_by": f"目录定位：{parts[0]}/" + (f"{parts[1]}/" if len(parts) > 1 else ""),
                "note": _path_reason(parts, slot, name, clause),
                "snippet": snippet,
            }
            return _apply_content_review(it, file_path)
        it = {
            "path": rel,
            "slot": slot,
            "path_slot": slot,
            "clause_id": clause,
            "method": "path",
            "confidence": 0.95,
            "matched_by": f"目录定位：{parts[0]}/",
            "note": _path_reason(parts, slot, name, clause),
            "snippet": snippet,
        }
        return _apply_content_review(it, file_path)
    if parts and parts[0] == "standards":
        cid = _guess_clause(rel, name) or (parts[1] if len(parts) > 1 else None)
        if cid and re.match(r"^4\.\d+", str(cid)):
            cid = re.match(r"^(4\.\d+(?:\.\d+)*)", str(cid)).group(1)  # type: ignore
        clause = cid if cid in CLAUSE_IDS else _guess_clause(rel, name)
        it = {
            "path": rel,
            "slot": "standards",
            "path_slot": "standards",
            "clause_id": clause,
            "method": "path",
            "confidence": 0.9,
            "matched_by": f"目录定位：standards/{parts[1] if len(parts) > 1 else ''}",
            "note": _path_reason(parts, "standards", name, clause),
            "snippet": snippet,
        }
        return _apply_content_review(it, file_path)

    # 正文关键词优先于「仅文件名」时的模糊命中
    blob = f"{rel}\n{name}\n{snippet}".lower()
    for kws, slot in KEYWORD_MAP:
        hit = next((k for k in kws if k.lower() in blob), None)
        if hit:
            clause = _guess_clause(rel, name + " " + snippet[:200])
            in_body = hit.lower() in (snippet or "").lower()
            note = (
                f"系统已抽读正文。"
                + (
                    f"正文命中关键词「{hit}」，"
                    if in_body
                    else f"路径/文件名命中关键词「{hit}」，"
                )
                + f"因此归入「{slot_plain(slot)}」。相对路径：{rel}。"
            )
            if clause:
                note += f"同时识别到条款 {clause}。"
            if slot == "uncategorized":
                note = (
                    f"正文/文件名命中敏感词「{hit}」，与实验教学/工程认证支撑无关，"
                    f"建议拒绝入库。路径：{rel}。"
                )
            it = {
                "path": rel,
                "slot": slot,
                "clause_id": clause,
                "method": "content+keyword" if in_body else "keyword",
                "confidence": 0.78 if in_body else (0.7 if slot != "uncategorized" else 0.4),
                "matched_by": f"{'正文' if in_body else '文件名'}关键词：{hit}",
                "note": note,
                "snippet": snippet,
            }
            return _apply_content_review(it, file_path)

    it = {
        "path": rel,
        "slot": "uncategorized",
        "clause_id": _guess_clause(rel, name),
        "method": "fallback",
        "confidence": 0.2,
        "matched_by": "无目录/关键词/正文命中",
        "note": (
            f"系统已抽读文件「{name}」正文片段（约 {len(snippet)} 字），"
            f"既不在 01–07 能力链目录，正文也未命中教学材料关键词，"
            f"无法证明与课程目标、实验或评价相关。相对路径：{rel}。"
            f"按「宁可缺材料、不收充数文件」原则，建议拒绝入库。"
        ),
        "snippet": snippet,
    }
    return _apply_content_review(it, file_path)


def ai_classify_batch(
    items: list[dict[str, Any]],
    *,
    force_content_review: bool = False,
) -> list[dict[str, Any]]:
    """对文件调用模型按正文复核分类。

    force_content_review=True：教师材料核对场景，凡有正文的文件都按内容重判，
    避免「只看 ZIP 目录就进毕业要求」。
    """
    for it in items:
        if not it.get("snippet"):
            # 尽力补片段（无本地路径时只能空）
            it.setdefault("snippet", "")

    if force_content_review:
        pending = [it for it in items if not it.get("is_meta_content")]
        explain_only: list[dict[str, Any]] = []
    else:
        pending = [it for it in items if it.get("confidence", 1) < 0.55]
        # 高置信度文件也请 AI 写一句复核意见（不改分类，只补理由）
        explain_only = [it for it in items if it.get("confidence", 1) >= 0.55][:30]
    if not pending and not explain_only:
        return items
    try:
        from .content_audit import _deepseek_chat
    except Exception as e:
        for it in items:
            it.setdefault("ai", {"skipped": True, "reason": str(e)})
            it.setdefault("ai_note", f"未能调用大模型：{e}")
        return items

    def _pack(it: dict[str, Any]) -> dict[str, Any]:
        conf = float(it.get("confidence") or 0)
        mode = (
            "reclassify"
            if force_content_review or conf < 0.55
            else "explain_only"
        )
        return {
            "path": it["path"],
            "snippet": (it.get("snippet") or "")[:900],
            "heuristic_slot": it.get("slot"),
            "heuristic_note": it.get("note") or "",
            "content_signals": it.get("content_signals") or [],
            "mode": mode,
        }

    payload = [_pack(it) for it in (pending + explain_only)[:40]]
    system = {
        "role": "system",
        "content": (
            "你是工程教育认证（CEEAA）课程材料审核助手。必须依据 snippet 正文判断，不能只看路径。"
            "只输出 JSON。"
            "对 mode=reclassify 的文件：重新判定 slot（"
            + ",".join(CHAIN_DIRS)
            + ",standards,uncategorized），并写详细 reason（40-120字，说明看见了什么内容、为何归此类、对认证有何用；"
            "交接说明/索引 JSON/空 links/README/元数据必须 slot=uncategorized 且 quality_hint=irrelevant；"
            "但「布置作业对照说明」是审包对照清单：quality_hint=checklist、slot=03_course，"
            "不是充数/irrelevant，也不是必须入库的大纲证据；"
            "无关/旅游/美食/空话同样 uncategorized+irrelevant）。"
            "对 mode=explain_only 的文件：不要改 slot，只根据 snippet 写 detailed_reason（40-120字），"
            "说明内容是否支撑该分类、有哪些可核对要素（目的/步骤/数据/考核等），以及可信度。"
            "若属 standards，尽量给 clause_id（如 4.3.4）。"
            "宁可漏分，不可把无关文件硬塞进能力链。"
        ),
    }
    user = {
        "role": "user",
        "content": (
            "请阅读每条 snippet 正文后审核，输出 {\"items\":[{\"path\",\"slot\",\"clause_id\",\"reason\",\"detailed_reason\","
            "\"quality_hint\":\"good|weak|irrelevant|checklist|unknown\"}]}\n"
            + json.dumps(payload, ensure_ascii=False)
        ),
    }
    try:
        raw = _deepseek_chat([system, user], timeout=120)
        data = json.loads(raw)
        by_path = {x["path"]: x for x in data.get("items") or [] if isinstance(x, dict)}
        for it in items:
            ai = by_path.get(it["path"])
            if not ai:
                continue
            conf = float(it.get("confidence") or 0)
            mode = (
                "reclassify"
                if force_content_review or conf < 0.55
                else "explain_only"
            )
            detailed = (
                ai.get("detailed_reason") or ai.get("reason") or ""
            ).strip()
            if mode == "reclassify":
                slot = ai.get("slot") or it["slot"]
                if slot not in SLOT_CHAIN and slot not in {"standards", "uncategorized"}:
                    slot = "uncategorized"
                it["slot"] = slot
                if ai.get("clause_id") in CLAUSE_IDS:
                    it["clause_id"] = ai["clause_id"]
                it["method"] = "ai+content"
                it["confidence"] = max(float(it.get("confidence") or 0), 0.75)
                if ai.get("reason"):
                    it["note"] = ai.get("reason")
                it["matched_by"] = "AI 按正文复核"
            elif detailed:
                # explain_only：把正文复核意见并入 note
                prev = it.get("note") or ""
                it["note"] = (prev + " AI正文复核：" + detailed).strip()[:500]
            it["quality_hint"] = ai.get("quality_hint") or it.get("quality_hint") or "unknown"
            it["ai_reason"] = detailed or ai.get("reason") or ""
            it["ai_note"] = it["ai_reason"]
            it["ai"] = {"mode": mode, "quality_hint": it["quality_hint"]}
            # 布置对照说明：禁止 AI 误判为无关/充数；保持 checklist
            if _is_assignment_design_doc(
                Path(str(it.get("path") or "")).name,
                str(it.get("path") or ""),
                it.get("snippet") or "",
            ):
                _mark_assignment_design(it)
                if detailed:
                    it["ai_note"] = detailed
                    it["ai_reason"] = detailed
            elif it.get("quality_hint") == "irrelevant":
                it["slot"] = "uncategorized"
                it["is_meta_content"] = True
                it["confidence"] = min(float(it.get("confidence") or 0), 0.3)
        return items
    except Exception as e:
        for it in items:
            it.setdefault("ai_error", str(e))
            it.setdefault("ai_note", f"大模型调用失败：{e}")
        return items


def _is_importable(it: dict[str, Any]) -> tuple[bool, str]:
    """能否入库：必须归入能力链或 standards；无关/充数直接拒绝。"""
    name = Path(str(it.get("path") or "")).name
    rel = str(it.get("path") or "")
    if _is_assignment_design_doc(name, rel, it.get("snippet") or "") or it.get(
        "quality_hint"
    ) == "checklist":
        _mark_assignment_design(it)
        return False, (
            f"「{name}」为布置作业对照清单，供人工核对实验/作业设计与采信情况；"
            f"非充数材料。库内通常已有布置记录，默认不必入库；"
            f"若需留档，请在终审勾选采纳入库并归入「{slot_plain('03_course')}」。"
        )
    slot = it.get("slot") or "uncategorized"
    hint = str(it.get("quality_hint") or "").lower()
    if hint in {"irrelevant", "padding", "fake", "充数"}:
        return (
            False,
            f"「{name}」被判定为无关/充数内容（quality={hint}），"
            f"不能证明课程目标、实验活动或学习评价，拒绝入库（宁可材料不完整，不作假）。",
        )
    if slot == "uncategorized":
        return (
            False,
            f"「{name}」无法归入 01–07 能力链或 standards 任一类别，"
            f"缺少可核对的教学/认证用途，视为充数材料，拒绝入库。",
        )
    if slot == "standards" and not it.get("clause_id"):
        return (
            False,
            f"「{name}」虽落在 standards 目录，但无法对应具体条款编号（如 4.4.4），"
            f"无法挂到工程标准节点，拒绝入库。",
        )
    if slot not in SLOT_CHAIN and slot != "standards":
        return False, f"「{name}」落在未知分类槽位「{slot}」，拒绝入库"
    return True, f"「{name}」可归入「{slot_plain(slot)}」，建议作为认证支撑材料入库"


def build_verdict_texts(it: dict[str, Any], preview_text: str = "") -> dict[str, str]:
    """生成一眼能懂、足够具体的系统/AI 分析文案。"""
    name = Path(str(it.get("path") or "")).name
    rel = str(it.get("path") or "")
    slot = it.get("slot") or "uncategorized"
    method = it.get("method") or "heuristic"
    importable = bool(it.get("importable", True))
    clause = it.get("clause_id")
    conf = it.get("confidence")
    matched = it.get("matched_by") or ""
    note = (it.get("note") or "").strip()
    reject = (it.get("reject_reason") or "").strip()
    snippet = preview_text or it.get("snippet") or ""
    signals = _content_signal_hits(snippet)
    is_checklist = (
        it.get("quality_hint") == "checklist"
        or _is_assignment_design_doc(name, rel, snippet)
    )

    # —— 系统分析（详细）——
    sys_parts: list[str] = []
    if note:
        sys_parts.append(note)
    else:
        sys_parts.append(f"按规则将「{name}」归入「{slot_plain(slot)}」。")
    if matched:
        sys_parts.append(f"判定依据：{matched}。")
    if conf is not None:
        try:
            sys_parts.append(f"规则置信度约 {float(conf):.0%}。")
        except Exception:
            pass
    if clause:
        sys_parts.append(f"关联工程标准条款 {clause}：可作为该条款的过程/条件/成果佐证之一。")
    if signals:
        sys_parts.append("正文抽查可见：" + "、".join(signals) + "。这些要素有助于人工核对材料是否真实可用。")
    elif snippet.strip():
        sys_parts.append(
            f"已抽取正文约 {len(snippet)} 字，但未命中常见教学要素关键词（目的/步骤/数据/考核等），"
            "请打开原文确认是否空泛。"
        )
    else:
        sys_parts.append("未能抽出可读正文（可能是办公格式或二进制），请下载原文件人工核对。")

    if is_checklist:
        sys_parts.append(
            reject
            or "结论：建议人工阅读对照清单即可，默认不入库（非充数）；需要留档时再在终审勾选采纳。"
        )
        why = "建议核对 · 默认不入库（布置对照清单）"
        suggest = "skip"
        suggest_label = "建议核对·默认不入库"
    elif importable:
        sys_parts.append(
            f"结论：建议入库到「{slot_plain(slot)}」，用于证明该课程具备相应教学环节/评价/条件证据。"
        )
        why = f"建议入库 · {slot_plain(slot)}"
        if clause:
            why += f" · 条款 {clause}"
        if signals:
            why += " · 正文含：" + "、".join(signals[:3])
        suggest = "accept"
        suggest_label = "建议入库"
    else:
        sys_parts.append(reject or "结论：建议拒绝入库，避免无关材料污染能力链。")
        why = reject or f"建议拒绝 · {name} 无法作为认证支撑"
        suggest = "reject"
        suggest_label = "建议拒绝"

    # —— AI 分析（详细）——
    ai_text = (it.get("ai_reason") or it.get("ai_note") or "").strip()
    ai_error = it.get("ai_error")
    if is_checklist:
        if ai_text and "无关" not in ai_text and "充数" not in ai_text and "irrelevant" not in ai_text.lower():
            ai_analysis = ai_text if ai_text.endswith("。") else ai_text + "。"
            ai_analysis += (
                "系统结论：此为审包对照清单，不是大纲/评价方案本体，也不是充数文件；默认不入库。"
            )
        else:
            ai_analysis = (
                "文件列出各次布置的标题、关联实验与采信统计，用于核对教学设计与学生证据是否一致。"
                "对认证有辅助核对价值，但通常不必写入材料库（库内已有布置记录）；"
                "终审需要留档时可勾选采纳入库到课程材料。"
            )
        method_label = "规则 + 对照清单策略" if "ai" not in str(method).lower() else "规则 + AI 复核"
    elif ai_text and "以规则" not in ai_text and "启发式" not in ai_text:
        ai_analysis = ai_text
        if not ai_analysis.endswith("。"):
            ai_analysis += "。"
        method_label = "规则 + AI 复核"
    elif ai_error:
        ai_analysis = (
            f"本轮大模型调用失败（{ai_error}）。以下为规则侧内容扫描："
            + ("命中 " + "、".join(signals) if signals else "未见明显教学要素关键词")
            + "。请以人工阅读原文为准。"
        )
        method_label = "按规则（AI 未成功）"
    elif "ai" in str(method).lower():
        ai_analysis = (
            "AI 已参与分类，但未返回可读说明。请结合系统分析与原文判断。"
        )
        method_label = "规则 + AI"
    else:
        # 未调用 AI 时，给出诚实且有内容的「内容规则扫描」说明
        if float(conf or 0) >= 0.55:
            ai_analysis = (
                f"本文件规则置信度较高（{float(conf or 0):.0%}），本轮未强制调用大模型改判，"
                "避免高成本重复分类。内容规则扫描："
            )
        else:
            ai_analysis = "本轮未获得大模型意见。内容规则扫描："
        if signals:
            ai_analysis += (
                "正文出现「" + "」「".join(signals) + "」，"
                "与该类教学材料常见写法一致，可作为人工采信的旁证；最终仍以你打开原文为准。"
            )
        elif any(k in name for k in ("旅游", "美食", "攻略", "空话", "套话")):
            ai_analysis += (
                f"文件名「{name}」本身强烈暗示与实验教学无关，"
                "即便正文可读，也不应作为认证支撑材料入库。"
            )
        else:
            ai_analysis += (
                f"路径「{rel}」+ 文件名「{name}」已给出分类线索，"
                "但正文抽查未见到足够教学要素关键词；若你确认原文有步骤/数据/考核，可在终审中改类后采纳。"
            )
        method_label = {"path": "按目录规则", "keyword": "按关键词规则", "fallback": "未能可靠分类"}.get(
            str(method), "按规则"
        )

    return {
        "why": why,
        "system_analysis": "".join(sys_parts),
        "ai_analysis": ai_analysis,
        "method_label": method_label,
        "suggest_label": suggest_label,
        "suggest": suggest,
    }


def classify_package(
    root: Path,
    use_ai: bool = True,
    *,
    progress_cb: Any | None = None,
) -> dict[str, Any]:
    def progress(pct: int, step: str, message: str, **extra: Any) -> None:
        if callable(progress_cb):
            try:
                progress_cb(pct, step, message, **extra)
            except Exception:
                pass

    files = list_package_files(root)
    progress(8, "scan", f"已扫描到 {len(files)} 个文件，开始抽取正文/识图…")
    items = []
    for i, f in enumerate(files):
        it = heuristic_classify(root, f)
        it["snippet"] = it.get("snippet") or _snippet(f)
        it["abs"] = str(f)
        items.append(it)
        if i % 4 == 0 or i + 1 == len(files):
            progress(
                10 + int(40 * (i + 1) / max(1, len(files))),
                "content",
                f"系统抽读/识图并规则归类 {i + 1}/{len(files)}…",
            )
    if use_ai:
        progress(
            55,
            "ai",
            f"AI 按正文批量复核（通常数十秒～1～2 分钟，属正常）…",
            ai_count=len(items),
        )
        items = ai_classify_batch(items)
        progress(88, "ai_done", "AI 复核完成，汇总意见…")
    else:
        progress(70, "rules_only", "未启用 AI，仅用规则与正文抽检…")

    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for it in items:
        ok, reason = _is_importable(it)
        it["importable"] = ok
        it["reject_reason"] = None if ok else reason
        (accepted if ok else rejected).append(it)

    by_slot: dict[str, int] = {}
    with_clause = 0
    for it in accepted:
        by_slot[it["slot"]] = by_slot.get(it["slot"], 0) + 1
        if it.get("clause_id"):
            with_clause += 1

    summary = {
        "total_files": len(items),
        "accepted": len(accepted),
        "rejected": len(rejected),
        "by_slot": by_slot,
        "with_clause": with_clause,
    }
    n_img = sum(
        1
        for it in items
        if Path(str(it.get("path") or "")).suffix.lower()
        in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
    )
    msg = (
        f"共 {len(items)} 个文件：建议可入库 {len(accepted)}，建议拒绝 {len(rejected)}。"
        + (f" 其中图片 {n_img} 个已尝试识图/文件名启发。" if n_img else "")
    )
    progress(95, "classify_done", msg)
    return {
        "items": items,
        "accepted": accepted,
        "rejected": rejected,
        "summary": summary,
        "message": msg,
    }


def materialize_classified_tree(root: Path, report: dict[str, Any], dest: Path) -> Path:
    """只物化可入库文件；拒绝项不写入规范化树，因而不会进库。"""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)

    for name in ("meta.json", "links.json"):
        src = root / name
        if src.is_file():
            shutil.copy2(src, dest / name)

    for d in CHAIN_DIRS:
        (dest / d).mkdir(exist_ok=True)
    (dest / "standards").mkdir(exist_ok=True)
    for cid in CLAUSE_IDS:
        (dest / "standards" / cid).mkdir(exist_ok=True)

    exp_buckets: dict[str, list] = {}
    to_place = report.get("accepted") or [
        it for it in (report.get("items") or []) if it.get("importable", True)
    ]

    for it in to_place:
        src = Path(it["abs"])
        if not src.is_file():
            continue
        slot = it.get("slot") or "uncategorized"
        clause = it.get("clause_id")

        if slot == "04_experiments":
            key = it.get("exp_key") or src.stem
            key = re.sub(r"[^\w\u4e00-\u9fff\-]+", "_", key)[:40] or "exp"
            exp_buckets.setdefault(key, []).append((src, clause))
            continue

        if slot == "standards" and clause in CLAUSE_IDS:
            target = dest / "standards" / clause / src.name
        elif slot in SLOT_CHAIN:
            target = dest / slot / src.name
        else:
            continue  # 双保险：不可入库

        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            target = target.with_name(target.stem + "_" + src.stem[:6] + target.suffix)
        shutil.copy2(src, target)

        if clause in CLAUSE_IDS and slot != "standards":
            std = dest / "standards" / clause / src.name
            if not std.exists():
                shutil.copy2(src, std)

    for i, (key, files) in enumerate(sorted(exp_buckets.items()), start=1):
        folder = dest / "04_experiments" / f"exp_{i:02d}_{key}"[:50]
        folder.mkdir(parents=True, exist_ok=True)
        for src, clause in files:
            shutil.copy2(src, folder / src.name)
            # 实验文件若带条款标注，同步进 standards，便于支撑矩阵映射
            if clause in CLAUSE_IDS:
                std = dest / "standards" / clause / src.name
                if not std.exists():
                    std.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, std)

    return dest
