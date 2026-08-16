# -*- coding: utf-8 -*-
"""学生实验报告系统预检：对齐通用模板 + 温和初审；教师仍终审。

设计原则（刻意偏宽）：
- 只拦「一看就不合格」：空模板、无关文档、缺大半必填章节、几乎无正文。
- 数据不全、分析偏短、思考题未写、封面个别空栏 → 警告，默认仍可通过。
- 可选 DeepSeek 润色结论与改写建议；无 Key 时纯规则也可工作。
"""

from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path
from typing import Any

# 与《通用实验报告模板》大体一致；课程可微调标题，用关键词宽松匹配
REQUIRED_SECTIONS: list[tuple[str, list[str]]] = [
    ("一、实验目的", ["实验目的", "目的"]),
    ("二、实验环境与器材", ["实验环境", "器材", "软硬件", "仪器"]),
    ("三、实验原理", ["实验原理", "原理"]),
    ("四、实验内容与步骤", ["实验内容", "实验步骤", "操作步骤", "步骤"]),
    ("五、实验数据与实验现象", ["实验数据", "实验现象", "数据记录", "现象"]),
    ("六、实验数据处理与结果分析", ["数据处理", "结果分析", "误差分析", "分析"]),
    ("七、实验问题与解决方案", ["实验问题", "解决方案", "问题与"]),
    ("八、实验总结与心得体会", ["实验总结", "心得", "体会", "总结与"]),
    ("九、思考题", ["思考题"]),
]

# 至少命中多少个大节才算「大体是报告模板」（9 节里 5 节即可）
MIN_SECTIONS_PASS = 5
# 硬拒绝：命中少于此数
MIN_SECTIONS_HARD = 3
# 去掉空白后正文下限（过短视为未写）
MIN_CHARS_PASS = 280
MIN_CHARS_HARD = 80

# 仍大量残留模板说明句 → 视为未填写
TEMPLATE_MARKERS = [
    "可根据具体实验内容补充个性化实验目的",
    "根据实际实验填写",
    "简要阐述本次实验依托的核心理论",
    "结合本次实验要求，按操作先后顺序详细",
    "不得随意篡改、删减",
    "全面总结本次实验的收获与成果",
    "部分内容可能由 AI 生成",
    "实验所需试剂、元器件、纸张、配件等",
]

STANDARDS_FOR_STUDENT: list[dict[str, str]] = [
    {
        "title": "【强制】文件类型",
        "detail": "必须按布置允许的后缀上传（实验报告一般为 .docx / .pdf）。类型不符不能进入评审。",
    },
    {
        "title": "【强制】文件命名",
        "detail": "须为「姓名_学号_课程名.扩展名」（预习则为 …_预习.扩展名）。学号须与账号绑定学号一致；若课程名与本布置不一致，系统只会警告（不阻断上传），并同步给老师终审。",
    },
    {
        "title": "【建议】模板与正文",
        "detail": "建议按《通用实验报告模板》撰写。系统/AI 只给初步意见，是否修改由你决定；确认提交后意见同步给老师终审。",
    },
    {
        "title": "提交与终审",
        "detail": "次数不限。除文件类型与命名外，内容意见均不强制。老师做最终判断。",
    },
]

MISMATCH_CODES = {"cross_course", "content_mismatch", "cover_course_wrong"}


def _norm_course(s: str) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", (s or "").strip(), flags=re.UNICODE).lower()


def _course_token_from_filename(filename: str) -> str:
    """从强制命名「姓名_学号_课程名」中取出课程名分段。"""
    stem = Path(filename or "").stem
    for suffix in ("_实验报告", "_预习"):
        if stem.endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    parts = [p for p in stem.split("_") if p]
    if len(parts) >= 3:
        return parts[-1]
    return ""


def _course_tokens_match(expected: str, got: str) -> bool:
    e, g = _norm_course(expected), _norm_course(got)
    if not e or not g:
        return True  # 缺一侧时不判错
    return e == g or e in g or g in e


def _prioritize_mismatch_warnings(warnings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pri: list[dict[str, Any]] = []
    rest: list[dict[str, Any]] = []
    seen: set[str] = set()
    for w in warnings or []:
        if not isinstance(w, dict) or not w.get("problem"):
            continue
        code = str(w.get("code") or "")
        key = code or str(w.get("problem"))[:40]
        if key in seen:
            continue
        seen.add(key)
        if code in MISMATCH_CODES:
            pri.append(w)
        else:
            rest.append(w)
    return pri + rest


def extract_submission_text(path: Path | None = None, data: bytes | None = None, filename: str = "") -> dict[str, Any]:
    """从已落盘文件或内存字节抽取正文（支持 docx/pdf/txt/md）。"""
    suffix = Path(filename or (path.name if path else "")).suffix.lower()
    tmp: Path | None = None
    try:
        if path is None:
            if not data:
                return {"text": "", "chars": 0, "method": "none", "error": "no_data"}
            tmp = Path(tempfile.mkdtemp()) / (filename or f"upload{suffix or '.bin'}")
            tmp.write_bytes(data)
            path = tmp

        if suffix == ".docx":
            try:
                from docx import Document

                doc = Document(str(path))
                parts: list[str] = []
                for p in doc.paragraphs:
                    if p.text and p.text.strip():
                        parts.append(p.text.strip())
                for table in doc.tables:
                    for row in table.rows:
                        cells = [c.text.strip() for c in row.cells]
                        parts.append(" | ".join(cells))
                text = "\n".join(parts)
                return {
                    "text": text,
                    "chars": len(text),
                    "method": "docx",
                    "error": None,
                }
            except Exception as e:
                return {"text": "", "chars": 0, "method": "docx_failed", "error": str(e)}

        from .content_audit import extract_text

        return extract_text(path, max_chars=20000)
    finally:
        if tmp and tmp.exists():
            try:
                tmp.unlink()
                tmp.parent.rmdir()
            except Exception:
                pass


def _normalize(s: str) -> str:
    s = s or ""
    s = s.replace("　", " ").replace(" ", "")
    s = re.sub(r"[#＊*·•、．.：:（）()【】\[\]0-9一二三四五六七八九十]+", "", s)
    return s.lower()


def _section_hits(text: str) -> list[dict[str, Any]]:
    norm = _normalize(text)
    raw_lower = (text or "").lower()
    hits = []
    for title, keys in REQUIRED_SECTIONS:
        found = False
        matched = ""
        for k in keys:
            kn = _normalize(k)
            if kn and kn in norm:
                found = True
                matched = k
                break
            if k.lower() in raw_lower:
                found = True
                matched = k
                break
        hits.append({"section": title, "found": found, "matched": matched})
    return hits


def _blank_ratio(text: str) -> float:
    """下划线/空白占比较高 → 可能仍是未填模板。"""
    if not text:
        return 1.0
    underscores = text.count("_") + text.count("＿")
    return underscores / max(1, len(text))


def _looks_irrelevant(text: str, filename: str) -> str | None:
    name = (filename or "").lower()
    t = text or ""
    junk_names = ["美食", "旅游", "攻略", "游戏", "小说", "歌词", "购物"]
    for j in junk_names:
        if j in name or (j in t[:200] and "实验" not in t[:400]):
            return f"文件内容或文件名更像「{j}」类无关材料，不像实验报告。"
    # 全文几乎没有「实验」且没有模板关键词
    if "实验" not in t and "experiment" not in t.lower():
        lab_keys = sum(1 for _, keys in REQUIRED_SECTIONS for k in keys[:1] if k in t)
        if lab_keys < 2:
            return "正文几乎未出现实验报告用语，请确认上传的是本课实验报告。"
    return None


def _rule_precheck(
    text: str,
    *,
    filename: str,
    course_name: str = "",
    assignment_title: str = "",
) -> dict[str, Any]:
    chars = len(re.sub(r"\s+", "", text or ""))
    hits = _section_hits(text)
    found_n = sum(1 for h in hits if h["found"])
    missing = [h["section"] for h in hits if not h["found"]]
    blank = _blank_ratio(text)
    issues: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    irr = _looks_irrelevant(text, filename)
    if irr:
        issues.append({"code": "irrelevant", "where": "整体", "problem": irr, "fix": "请下载 Word 模板，按章节撰写本课实验后重新提交。"})

    if chars < MIN_CHARS_HARD:
        issues.append(
            {
                "code": "too_short",
                "where": "全文",
                "problem": f"正文过短（约 {chars} 字），像空文件或未填写。",
                "fix": "请按模板各章节补充内容后再交；不必一次写到完美，但需有基本正文。",
            }
        )
    elif chars < MIN_CHARS_PASS:
        warnings.append(
            {
                "code": "shortish",
                "where": "全文",
                "problem": f"正文偏短（约 {chars} 字）。",
                "fix": "建议补充步骤与数据；本次仍可能通过预检，教师终审时会看充实度。",
            }
        )

    if blank > 0.18 and chars < 800:
        issues.append(
            {
                "code": "blank_template",
                "where": "封面/填空",
                "problem": "下划线/空白占比很高，像未填写的空模板。",
                "fix": "请把封面信息与各节正文写上；留下少量横线作答区可以。",
            }
        )
    elif blank > 0.08:
        warnings.append(
            {
                "code": "many_blanks",
                "where": "填空",
                "problem": "仍有较多空白横线。",
                "fix": "有空可继续补；不因此单独退回。",
            }
        )

    marker_hits = sum(1 for m in TEMPLATE_MARKERS if m in (text or ""))
    if marker_hits >= 3:
        issues.append(
            {
                "code": "unfilled_template",
                "where": "全文",
                "problem": f"仍保留大量模板说明原文（命中 {marker_hits} 处提示句），像直接交了空白模板。",
                "fix": "请删掉模板里的填写说明，换成你自己的实验目的、步骤、数据与分析后再交。",
            }
        )
    elif marker_hits == 2:
        warnings.append(
            {
                "code": "template_residue",
                "where": "全文",
                "problem": "还残留部分模板说明句。",
                "fix": "建议改成自己的表述；本次不单独因此退回。",
            }
        )

    if found_n < MIN_SECTIONS_HARD:
        issues.append(
            {
                "code": "structure_mismatch",
                "where": "章节结构",
                "problem": f"只识别到 {found_n}/9 个报告大节，与《通用实验报告模板》相差过大。",
                "fix": "请保留模板主要标题（可微调措辞），至少包含目的、原理、步骤、数据、分析、总结等。",
            }
        )
    elif found_n < MIN_SECTIONS_PASS:
        warnings.append(
            {
                "code": "structure_partial",
                "where": "章节结构",
                "problem": f"识别到 {found_n}/9 个大节，结构偏弱。",
                "fix": f"建议补全：{'、'.join(missing[:4])}等。本次按宽松标准仍可通过预检。",
            }
        )
    elif missing:
        # 缺思考题等不拦
        soft_ok = {"九、思考题", "七、实验问题与解决方案"}
        hard_missing = [m for m in missing if m not in soft_ok]
        if hard_missing and found_n >= MIN_SECTIONS_PASS:
            warnings.append(
                {
                    "code": "section_gap",
                    "where": "部分章节",
                    "problem": f"未明确识别：{'、'.join(missing[:3])}等。",
                    "fix": "若已换标题表述，可忽略；否则建议按模板补上对应小节。",
                }
            )

    # 文件名课程 vs 本布置课程（疑似交错；不阻断）
    fn_course = _course_token_from_filename(filename)
    if course_name and fn_course and not _course_tokens_match(course_name, fn_course):
        warnings.append(
            {
                "code": "cross_course",
                "where": "交错/乱交检测",
                "problem": (
                    f"文件名中的课程名为「{fn_course}」，与本布置所属课程「{course_name}」不一致"
                    "（疑似交错作业）。系统会把此警告同步给老师终审。"
                ),
                "fix": "建议确认是否选对布置；仍可确认提交，由老师判断。",
            }
        )

    # 封面：课程名称 — 空栏或填错课（仅警告）
    if course_name and "课程名称" in (text or ""):
        after = re.search(r"课程名称[：:]\s*([^\n]{0,60})", text or "")
        if after:
            got = (after.group(1) or "").strip()
            if re.fullmatch(r"[\s_＿\-—]*", got or ""):
                warnings.append(
                    {
                        "code": "cover_course",
                        "where": "封面·课程名称",
                        "problem": "课程名称似乎未填写。",
                        "fix": f"建议填「{course_name}」。不单独因此退回。",
                    }
                )
            elif not _course_tokens_match(course_name, got):
                warnings.append(
                    {
                        "code": "cover_course_wrong",
                        "where": "封面·课程名称",
                        "problem": (
                            f"封面课程名称填写为「{got}」，与本布置课程「{course_name}」不一致"
                            "（疑似乱交/内容不匹配）。"
                        ),
                        "fix": "即使确认提交，老师也会看到该警告。",
                    }
                )

    # 封面：实验名称 vs 布置标题（仅警告）
    if assignment_title and "实验名称" in (text or ""):
        after = re.search(r"实验名称[：:]\s*([^\n]{0,80})", text or "")
        if after:
            got = (after.group(1) or "").strip()
            if got and not re.fullmatch(r"[\s_＿\-—]*", got) and not _course_tokens_match(
                assignment_title, got
            ):
                warnings.append(
                    {
                        "code": "content_mismatch",
                        "where": "封面·实验名称",
                        "problem": (
                            f"封面“实验名称”为「{got}」，与本布置「{assignment_title}」不一致"
                            "（疑似内容不匹配/乱交作业）。"
                        ),
                        "fix": "即使确认提交，老师也会看到该警告；可核对后改正或在正文说明。",
                    }
                )

    warnings = _prioritize_mismatch_warnings(warnings)
    mismatch = any(w.get("code") in MISMATCH_CODES for w in warnings)

    hard_fail = len(issues) > 0
    # 仅作初步意见，不强制学生修改
    if hard_fail:
        level = "concern"
        verdict = "concern"
        summary = (
            "初步评审：稿件与规范报告差距较大（仅建议）。"
            "你可以先改再交；若仍确认提交，本意见会同步给老师，由老师判断。"
        )
    elif warnings:
        level = "caution"
        verdict = "caution"
        if mismatch:
            summary = (
                "初步评审：疑似交错布置或内容不匹配（警告，不强制改）。"
                "确认提交后，本意见会明确同步给老师终审。"
            )
        else:
            summary = (
                "初步评审：大体可用，仍有一些可改进点（不强制）。"
                "想改就改；不想改也可直接确认提交给老师。"
            )
    else:
        level = "ok"
        verdict = "ok"
        summary = (
            "初步评审：结构大体符合报告模板。"
            "确认提交后进入教师终审；系统意见会一并给老师参考。"
        )

    return {
        "verdict": verdict,
        "level": level,
        "passed": level == "ok",  # 展示用：是否「看起来较好」
        "blocking": False,
        "advisory": True,
        "mismatch": mismatch,
        "summary": summary,
        "issues": issues,
        "warnings": warnings,
        "section_hits": hits,
        "sections_found": found_n,
        "sections_total": len(REQUIRED_SECTIONS),
        "chars": chars,
        "blank_ratio": round(blank, 3),
        "ai_used": False,
        "standards": STANDARDS_FOR_STUDENT,
    }


def _ai_refine(rule: dict[str, Any], text: str, *, course_name: str, assignment_title: str) -> dict[str, Any]:
    """可选 AI：润色初步意见；不得要求强制退回；学生可自行决定是否仍提交。"""
    try:
        from .content_audit import _deepseek_chat
    except Exception:
        return rule

    try:
        payload = {
            "role": "user",
            "content": (
                "你是实验课助教，给出「初步评审意见」（不强制学生修改）。\n"
                "原则：温和、具体、可操作；学生可改完再交，也可不改直接提交给老师。"
                "老师会看到同一份意见再终审。不要说「必须退回」「禁止提交」。\n"
                "【必须检查】封面/正文中的课程名、实验名是否与给定「课程」「布置」一致；"
                "若明显像其他课程的报告（交错/乱交），必须在 warnings 里写一条，"
                "where 用「交错/乱交检测」，problem 写清楚不一致点，"
                "teacher_hint 必须以「【疑似乱交作业】」开头，level 不得为 ok。\n"
                f"课程：{course_name or '（未指定）'}\n"
                f"布置：{assignment_title or '实验报告'}\n"
                f"规则引擎：level={rule.get('level')} sections={rule.get('sections_found')}/9 chars={rule.get('chars')}\n"
                f"问题：{json.dumps(rule.get('issues') or [], ensure_ascii=False)}\n"
                f"提示：{json.dumps(rule.get('warnings') or [], ensure_ascii=False)}\n"
                f"正文摘录：\n{(text or '')[:6000]}\n\n"
                "输出 JSON："
                '{"level":"ok|caution|concern","summary":"给学生看的总评（2句内，强调可不强制改）",'
                '"issues":[{"where":"位置","problem":"问题","fix":"建议怎么改"}],'
                '"warnings":[{"where":"位置","problem":"问题","fix":"建议"}],'
                '"encouragement":"一句鼓励","teacher_hint":"给老师看的一句话摘要"}'
            ),
        }
        system = {
            "role": "system",
            "content": "只输出合法 JSON。对学生友好；明确这是初步建议而非强制门槛。",
        }
        raw = _deepseek_chat([system, payload], timeout=45)
        ai = json.loads(raw) if raw.strip().startswith("{") else json.loads(
            re.search(r"\{[\s\S]*\}", raw).group(0)  # type: ignore
        )
    except Exception as e:
        rule = dict(rule)
        rule["ai_used"] = False
        rule["ai_error"] = str(e)[:160]
        return rule

    out = dict(rule)
    out["ai_used"] = True
    out["blocking"] = False
    out["advisory"] = True
    rule_mismatch = [
        w
        for w in (rule.get("warnings") or [])
        if isinstance(w, dict) and w.get("code") in MISMATCH_CODES
    ]
    # AI 可调语气与条目，但 level 不得比规则更严到「禁止提交」——我们本来就不禁止
    ai_level = str(ai.get("level") or rule.get("level") or "caution")
    if ai_level not in {"ok", "caution", "concern"}:
        ai_level = rule.get("level") or "caution"
    # 规则已是 concern 时，AI 不要粉饰成 ok
    if rule.get("level") == "concern" and ai_level == "ok":
        ai_level = "caution"
    # 规则已发现交错/乱交时，AI 不得粉饰成 ok
    if rule_mismatch and ai_level == "ok":
        ai_level = "caution"
    out["level"] = ai_level
    out["verdict"] = ai_level
    out["passed"] = ai_level == "ok"
    if ai.get("summary"):
        out["summary"] = str(ai["summary"])
    if ai.get("issues") is not None:
        merged = []
        for it in ai.get("issues") or []:
            if isinstance(it, dict) and it.get("problem"):
                merged.append(
                    {
                        "code": "ai",
                        "where": str(it.get("where") or "正文"),
                        "problem": str(it.get("problem")),
                        "fix": str(it.get("fix") or "可按建议修改，也可不改直接提交。"),
                    }
                )
        if merged:
            base_issues = out.get("issues") or []
            out["issues"] = (base_issues + merged)[:8]
    if ai.get("warnings") is not None:
        w = []
        for it in ai.get("warnings") or []:
            if isinstance(it, dict) and it.get("problem"):
                code = "ai"
                where = str(it.get("where") or "正文")
                problem = str(it.get("problem"))
                if "乱交" in problem or "交错" in where or "交错" in problem or "不匹配" in problem:
                    code = "content_mismatch"
                w.append(
                    {
                        "code": code,
                        "where": where,
                        "problem": problem,
                        "fix": str(it.get("fix") or ""),
                    }
                )
        base_warnings = list(out.get("warnings") or [])
        out["warnings"] = _prioritize_mismatch_warnings(base_warnings + w)[:10]
    else:
        out["warnings"] = _prioritize_mismatch_warnings(out.get("warnings") or [])

    # 再次钉死：规则侧交错警告必须保留
    if rule_mismatch:
        out["warnings"] = _prioritize_mismatch_warnings(rule_mismatch + list(out.get("warnings") or []))[:10]
        out["mismatch"] = True
        if out.get("level") == "ok":
            out["level"] = "caution"
            out["verdict"] = "caution"
            out["passed"] = False
        if "乱交" not in str(out.get("summary") or "") and "交错" not in str(out.get("summary") or ""):
            out["summary"] = (
                f"{out.get('summary') or ''}（系统警告：疑似交错/乱交作业，已同步给老师。）"
            ).strip()
        th = str(out.get("teacher_hint") or ai.get("teacher_hint") or "")
        if "疑似乱交" not in th:
            out["teacher_hint"] = f"【疑似乱交作业】{th}".strip()

    if ai.get("encouragement"):
        out["encouragement"] = str(ai["encouragement"])
    if ai.get("teacher_hint") and not out.get("teacher_hint"):
        out["teacher_hint"] = str(ai["teacher_hint"])
    out["mismatch"] = bool(out.get("mismatch")) or any(
        isinstance(w, dict) and w.get("code") in MISMATCH_CODES for w in (out.get("warnings") or [])
    )
    return out


def run_report_precheck(
    *,
    path: Path | None = None,
    data: bytes | None = None,
    filename: str,
    course_name: str = "",
    assignment_title: str = "",
    use_ai: bool = True,
) -> dict[str, Any]:
    extracted = extract_submission_text(path=path, data=data, filename=filename)
    text = extracted.get("text") or ""
    if extracted.get("error") and not text:
        return {
            "passed": False,
            "level": "concern",
            "verdict": "concern",
            "blocking": False,
            "advisory": True,
            "summary": "初步评审：无法读取正文。建议换可读的 Word（.docx）或 PDF；若仍确认提交，老师会看到本提示。",
            "issues": [
                {
                    "code": "unreadable",
                    "where": "文件",
                    "problem": f"抽取失败：{extracted.get('error')}",
                    "fix": "建议另存为 .docx 再交；也可不改直接提交，由老师判断。",
                }
            ],
            "warnings": [],
            "section_hits": [],
            "sections_found": 0,
            "sections_total": len(REQUIRED_SECTIONS),
            "chars": 0,
            "ai_used": False,
            "extract": extracted,
            "standards": STANDARDS_FOR_STUDENT,
            "note_text": "初步评审：无法读取正文（不强制）。",
        }

    rule = _rule_precheck(
        text,
        filename=filename,
        course_name=course_name,
        assignment_title=assignment_title,
    )
    rule["extract"] = {
        "method": extracted.get("method"),
        "chars": extracted.get("chars"),
        "error": extracted.get("error"),
    }

    if use_ai:
        rule = _ai_refine(
            rule,
            text,
            course_name=course_name,
            assignment_title=assignment_title,
        )

    # 可读摘要（写入 precheck_note，学生与老师同看）
    level = rule.get("level") or "caution"
    level_cn = {"ok": "较规范", "caution": "可改进", "concern": "问题较多"}.get(level, level)
    lines = [rule.get("summary") or "", f"【初步评审 · {level_cn}】不强制修改；确认提交后意见同步给老师"]
    for it in rule.get("issues") or []:
        lines.append(f"！ [{it.get('where')}] {it.get('problem')} → 建议：{it.get('fix')}")
    for it in rule.get("warnings") or []:
        lines.append(f"· [{it.get('where')}] {it.get('problem')} → {it.get('fix')}")
    if rule.get("encouragement"):
        lines.append(str(rule["encouragement"]))
    if rule.get("teacher_hint"):
        lines.append(f"（给老师）{rule['teacher_hint']}")
    rule["note_text"] = "\n".join(lines)
    rule["template_name"] = "通用实验报告模板"
    rule["blocking"] = False
    rule["advisory"] = True
    rule["mismatch"] = bool(rule.get("mismatch")) or any(
        isinstance(w, dict) and w.get("code") in MISMATCH_CODES for w in (rule.get("warnings") or [])
    )
    if rule["mismatch"] and rule.get("level") == "ok":
        rule["level"] = "caution"
        rule["verdict"] = "caution"
        rule["passed"] = False
    return rule


def format_precheck_for_storage(result: dict[str, Any]) -> str:
    """存库用：JSON，前端可解析；同时人类可读字段在 note_text。"""
    slim = {
        "passed": result.get("passed"),
        "level": result.get("level"),
        "verdict": result.get("verdict"),
        "blocking": False,
        "advisory": True,
        "summary": result.get("summary"),
        "issues": result.get("issues") or [],
        "warnings": result.get("warnings") or [],
        "sections_found": result.get("sections_found"),
        "sections_total": result.get("sections_total"),
        "chars": result.get("chars"),
        "ai_used": result.get("ai_used"),
        "encouragement": result.get("encouragement"),
        "teacher_hint": result.get("teacher_hint"),
        "note_text": result.get("note_text"),
    }
    return json.dumps(slim, ensure_ascii=False)
