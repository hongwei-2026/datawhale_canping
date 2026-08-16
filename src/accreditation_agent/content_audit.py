"""对具体文件正文做抽检：启发式 + DeepSeek 语义质检。

目标：识别「看起来丰富、经不起推敲」的材料（空话多、无可观测产出、与条款假对齐）。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .lab_import import DEFAULT_DB, find_lab_root
from .db import ROOT, connect

CACHE_DIR = ROOT / "storage" / "content_audits"


def _load_env() -> None:
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(env_path)
    except Exception:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def resolve_artifact_path(storage_path: str, course_source_dir: str | None = None) -> Path | None:
    """把库里的相对 storage_path 还原为本地绝对路径。"""
    p = Path(storage_path)
    if p.is_file():
        return p
    try:
        root = find_lab_root()
        cand = root / storage_path
        if cand.is_file():
            return cand
    except Exception:
        pass
    if course_source_dir:
        base = Path(course_source_dir)
        cand = base / Path(storage_path).name
        if cand.is_file():
            return cand
        # try join relative tail
        for parent in [base, base.parent]:
            cand = parent / storage_path
            if cand.is_file():
                return cand
    return None


def extract_text(path: Path, max_chars: int = 12000) -> dict[str, Any]:
    """抽取正文。PDF 用 pypdf；md/txt 直接读。"""
    suffix = path.suffix.lower()
    text = ""
    pages = 0
    method = "none"
    error = None
    try:
        if suffix in {".md", ".txt", ".csv", ".json"}:
            text = path.read_text(encoding="utf-8", errors="ignore")
            method = "plain"
            pages = 1
        elif suffix == ".pdf":
            try:
                from pypdf import PdfReader

                reader = PdfReader(str(path))
                pages = len(reader.pages)
                chunks = []
                for page in reader.pages[:40]:
                    chunks.append(page.extract_text() or "")
                text = "\n".join(chunks)
                method = "pypdf"
            except Exception as e:
                error = f"pdf_extract_failed:{e}"
                method = "pdf_failed"
        else:
            error = f"unsupported_suffix:{suffix}"
    except Exception as e:
        error = str(e)

    text = re.sub(r"\s+", " ", text or "").strip()
    truncated = len(text) > max_chars
    return {
        "path": str(path),
        "file_name": path.name,
        "chars": len(text),
        "pages": pages,
        "method": method,
        "truncated": truncated,
        "error": error,
        "text": text[:max_chars],
    }


def heuristic_substance(text: str, file_name: str = "") -> dict[str, Any]:
    """不调用模型的廉价质检：字数、空话密度、可观测动词、重复度。"""
    t = text or ""
    n = max(1, len(t))
    fluff = ["全面提升", "综合素质", "高度重视", "不断加强", "有效落实", "培养人才", "一流", "创新精神"]
    concrete = ["实验步骤", "测量", "数据", "记录", "评分", "Rubric", "指标点", "达成", "Testbench", "波形", "采样", "报告要求", "考核"]
    fluff_hits = sum(t.count(w) for w in fluff)
    concrete_hits = sum(t.count(w) for w in concrete)
    # 简单重复：取前 80 字窗口重复次数
    window = t[:80]
    rep = t.count(window) if len(window) > 20 else 1
    flags = []
    if n < 400:
        flags.append("正文过短，信息量不足以支撑「材料完备」观感")
    if fluff_hits >= 3 and concrete_hits <= 1:
        flags.append("空话/套话较多，可观测教学活动描述偏少（疑似虚胖）")
    if concrete_hits == 0 and n > 800:
        flags.append("篇幅不短但缺少步骤/数据/考核等可核对要素")
    if rep >= 3:
        flags.append("存在明显重复段落，疑似复制拼贴")

    # 0-100：字数贡献 + 具体词 - 空话惩罚
    score = min(40, n / 50) + min(40, concrete_hits * 8) - min(30, fluff_hits * 6)
    score = int(max(0, min(100, score)))
    return {
        "substance_score_heuristic": score,
        "fluff_hits": fluff_hits,
        "concrete_hits": concrete_hits,
        "flags": flags,
        "file_name": file_name,
    }


def _deepseek_chat(messages: list[dict], timeout: int = 60) -> str:
    _load_env()
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("未配置 DEEPSEEK_API_KEY")
    base = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
    model = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")
    url = f"{base}/chat/completions"
    body = json.dumps(
        {"model": model, "messages": messages, "temperature": 0.2, "response_format": {"type": "json_object"}},
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"]


def ai_substance_audit(
    text: str,
    file_name: str,
    clause_ids: list[str],
    clause_texts: dict[str, str] | None = None,
) -> dict[str, Any]:
    """让模型判断：是否虚胖、是否经得起推敲、与条款是否实质对齐。"""
    clause_blob = []
    for cid in clause_ids[:4]:
        ct = (clause_texts or {}).get(cid, "")
        clause_blob.append(f"{cid}: {ct[:180]}")
    prompt = {
        "role": "user",
        "content": (
            "你是工程教育专业认证材料质检员。不要被篇幅和排版迷惑。"
            "判断材料是否「看起来丰富但经不起推敲」。\n"
            f"文件名: {file_name}\n"
            f"关注条款:\n" + "\n".join(clause_blob) + "\n\n"
            "材料正文摘录:\n"
            f"{text[:8000]}\n\n"
            "请严格输出 JSON，字段：\n"
            "substance_score: 0-100 实质含量（可观测教学活动/评价/数据/步骤）\n"
            "superficial_richness: 0-100 表面丰富度（篇幅、标题、套话）\n"
            "gap: superficial_richness - substance_score 的差值含义一句话\n"
            "verdict: 经得起推敲|部分经得起|经不起推敲|信息不足\n"
            "red_flags: 字符串数组（空话、无考核、无数据、与条款假对齐等）\n"
            "strengths: 字符串数组\n"
            "clause_fit: {条款号: {fit:强|中|弱|无, note:一句话}}\n"
            "evidence_quotes: 从正文摘 1-3 句可核对原句（短）\n"
            "optimize: 针对该文件的改进建议数组\n"
        ),
    }
    system = {
        "role": "system",
        "content": "你只输出合法 JSON。你是裁判助手，不能仅因文件很长就给高分。",
    }
    raw = _deepseek_chat([system, prompt])
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", raw)
        if m:
            return json.loads(m.group(0))
        return {"verdict": "信息不足", "substance_score": 0, "red_flags": ["模型返回无法解析"], "raw": raw[:500]}


def audit_file(
    path: Path,
    clause_ids: list[str] | None = None,
    clause_texts: dict[str, str] | None = None,
    use_ai: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(f"{path.resolve()}|{','.join(clause_ids or [])}|ai={use_ai}".encode()).hexdigest()[:16]
    cache_path = CACHE_DIR / f"{key}.json"
    if cache_path.exists() and not force:
        return json.loads(cache_path.read_text(encoding="utf-8"))

    extracted = extract_text(path)
    heur = heuristic_substance(extracted.get("text") or "", path.name)
    result: dict[str, Any] = {
        "file_name": path.name,
        "path": str(path),
        "extract": {k: v for k, v in extracted.items() if k != "text"},
        "heuristic": heur,
        "ai": None,
        "final_substance_score": heur["substance_score_heuristic"],
        "verdict": "仅启发式",
        "red_flags": list(heur.get("flags") or []),
        "optimize": [],
        "evidence_quotes": [],
        "clause_fit": {},
    }

    if use_ai and extracted.get("text") and len(extracted["text"]) > 80:
        try:
            ai = ai_substance_audit(
                extracted["text"],
                path.name,
                clause_ids or ["4.4.4", "4.3.4", "4.7.1"],
                clause_texts,
            )
            result["ai"] = ai
            result["final_substance_score"] = int(ai.get("substance_score") or heur["substance_score_heuristic"])
            result["verdict"] = ai.get("verdict") or result["verdict"]
            result["red_flags"] = list(dict.fromkeys((heur.get("flags") or []) + (ai.get("red_flags") or [])))
            result["optimize"] = ai.get("optimize") or []
            result["evidence_quotes"] = ai.get("evidence_quotes") or []
            result["clause_fit"] = ai.get("clause_fit") or {}
            result["superficial_richness"] = ai.get("superficial_richness")
            result["gap_note"] = ai.get("gap")
        except Exception as e:
            result["ai_error"] = str(e)
            result["red_flags"].append(f"AI质检未成功：{e}")
    elif not extracted.get("text"):
        result["red_flags"].append("未能抽取正文，无法做内容质检（可能是扫描件，需 OCR）")
        result["verdict"] = "信息不足"

    cache_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def audit_course_key_files(
    conn,
    course_id: str,
    max_files: int = 2,
    use_ai: bool = True,
) -> list[dict]:
    """优先抽检教学大纲与实验指导书。"""
    course = conn.execute("SELECT * FROM course WHERE course_id=?", (course_id,)).fetchone()
    if not course:
        return []
    arts = conn.execute(
        """SELECT a.* FROM artifact a
           JOIN artifact_link al ON al.artifact_id=a.artifact_id
           WHERE al.entity_type='course' AND al.entity_id=?
           ORDER BY CASE a.evidence_code
             WHEN 'E-4.1' THEN 0
             WHEN 'E-LAB-GUIDE' THEN 1
             WHEN 'E-ASSIGN' THEN 2
             ELSE 9 END, a.file_name
           LIMIT 12""",
        (course_id,),
    ).fetchall()
    # also experiment-linked guides
    if len(arts) < max_files:
        more = conn.execute(
            """SELECT a.* FROM artifact a
               JOIN artifact_link al ON al.artifact_id=a.artifact_id
               JOIN experiment e ON e.experiment_id=al.entity_id
               WHERE al.entity_type='experiment' AND e.course_id=?
               ORDER BY a.file_name LIMIT 8""",
            (course_id,),
        ).fetchall()
        seen = {a["artifact_id"] for a in arts}
        for a in more:
            if a["artifact_id"] not in seen:
                arts.append(a)
                seen.add(a["artifact_id"])

    clause_rows = conn.execute(
        "SELECT clause_id, text FROM standard_clause WHERE clause_id IN ('4.3.4','4.3.5','4.4.4','4.7.1','4.1.3','4.6.1')"
    ).fetchall()
    clause_texts = {r["clause_id"]: r["text"] for r in clause_rows}

    out = []
    for a in arts:
        if len(out) >= max_files:
            break
        path = resolve_artifact_path(a["storage_path"], course["source_dir"])
        if not path:
            out.append(
                {
                    "artifact_id": a["artifact_id"],
                    "file_name": a["file_name"],
                    "verdict": "信息不足",
                    "red_flags": [f"找不到本地文件：{a['storage_path']}"],
                    "final_substance_score": 0,
                }
            )
            continue
        report = audit_file(
            path,
            clause_ids=["4.3.4", "4.4.4", "4.7.1"],
            clause_texts=clause_texts,
            use_ai=use_ai,
        )
        report["artifact_id"] = a["artifact_id"]
        report["evidence_code"] = a["evidence_code"]
        # 抽不出正文的扫描件：继续找下一份可抽检文件，避免整课「信息不足」
        chars = (report.get("extract") or {}).get("chars") or 0
        if chars < 80 and len(out) == 0:
            out.append(report)  # 先记一条说明
            continue
        if chars < 80:
            continue
        # 若第一份是空抽检，用可抽检结果替换
        if out and (out[0].get("extract") or {}).get("chars", 0) < 80:
            out[0] = report
        else:
            out.append(report)
    return out[:max_files]
