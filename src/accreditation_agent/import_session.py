"""ZIP 入库会话：预览（系统+AI 意见）→ 人工终审 → 再写入数据库。"""

from __future__ import annotations

import json
import shutil
import tempfile
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .db import ROOT
from .lab_import import DEFAULT_DB
from .zip_import import (
    PACKAGE_STORE,
    _safe_extract,
    find_package_root,
    import_course_zip,
    load_meta,
)
from .file_kind import classify_file_kind, summarize_kinds
from .zip_package import CHAIN_DIRS

SESSION_ROOT = ROOT / "storage" / "import_sessions"
PENDING_LOCK = SESSION_ROOT / "pending_lock.json"
SLOT_CHOICES = list(CHAIN_DIRS) + ["standards", "uncategorized"]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_pending_lock() -> dict[str, Any] | None:
    if not PENDING_LOCK.is_file():
        return None
    try:
        data = json.loads(PENDING_LOCK.read_text(encoding="utf-8"))
    except Exception:
        return None
    sid = str(data.get("session_id") or "")
    if not sid:
        return None
    sess = SESSION_ROOT / sid
    if not (sess / "preview.json").is_file():
        _clear_pending_lock()
        return None
    if (sess / "commit_result.json").is_file():
        # 已提交成功则清锁
        try:
            committed = json.loads((sess / "commit_result.json").read_text(encoding="utf-8"))
            if committed.get("ok"):
                _clear_pending_lock()
                return None
        except Exception:
            pass
    return data


def _write_pending_lock(payload: dict[str, Any]) -> None:
    SESSION_ROOT.mkdir(parents=True, exist_ok=True)
    PENDING_LOCK.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _clear_pending_lock() -> None:
    try:
        PENDING_LOCK.unlink(missing_ok=True)
    except Exception:
        pass


def get_pending_import() -> dict[str, Any]:
    """查询未终审完的入库会话；有则必须先审完才能导入新课。"""
    lock = _read_pending_lock()
    if not lock:
        return {"ok": True, "pending": False}
    sid = str(lock.get("session_id") or "")
    preview_path = SESSION_ROOT / sid / "preview.json"
    try:
        preview = json.loads(preview_path.read_text(encoding="utf-8"))
    except Exception:
        _clear_pending_lock()
        return {"ok": True, "pending": False}
    meta = preview.get("meta") or {}
    return {
        "ok": True,
        "pending": True,
        "session_id": sid,
        "course_name": meta.get("name")
        or preview.get("course_name_override")
        or lock.get("course_name")
        or "未命名课程",
        "course_id": meta.get("course_id") or preview.get("course_id_override") or lock.get("course_id"),
        "created_at": lock.get("created_at") or preview.get("created_at"),
        "message": "有一门课程尚未完成人工终审，请先审完再导入新课。",
        "preview": preview,
    }


def abandon_pending_import(session_id: str | None = None) -> dict[str, Any]:
    """放弃当前未提交终审（不入库），以便开始新的导入。"""
    lock = _read_pending_lock()
    if not lock:
        return {"ok": True, "pending": False, "message": "当前没有未完成的终审"}
    sid = str(lock.get("session_id") or "")
    if session_id and session_id != sid:
        return {
            "ok": False,
            "error": f"终审会话不匹配（当前未完成：{sid}）",
            "session_id": sid,
        }
    sess = SESSION_ROOT / sid
    marker = {
        "abandoned_at": _now(),
        "session_id": sid,
        "reason": "user_abandon",
    }
    try:
        (sess / "abandoned.json").write_text(
            json.dumps(marker, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass
    _clear_pending_lock()
    return {
        "ok": True,
        "pending": False,
        "abandoned_session_id": sid,
        "message": "已放弃本次终审（未写入数据库），可以导入新课了。",
    }

def _read_preview(path: Path, limit: int = 3500) -> dict[str, Any]:
    suffix = path.suffix.lower()
    meta = {
        "size": path.stat().st_size if path.is_file() else 0,
        "suffix": suffix,
        "previewable": False,
        "text": "",
        "note": "",
    }
    if not path.is_file():
        meta["note"] = "文件不存在"
        return meta
    if suffix in {".txt", ".md", ".csv", ".json", ".log", ".v", ".sv", ".py", ".c", ".h"}:
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
            meta["previewable"] = True
            meta["text"] = raw[:limit]
            if len(raw) > limit:
                meta["note"] = f"仅预览前 {limit} 字，共 {len(raw)} 字"
            return meta
        except Exception as e:
            meta["note"] = f"文本读取失败：{e}"
            return meta
    if suffix in {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx"}:
        try:
            from .content_audit import extract_text

            text = extract_text(path) or ""
            if text.strip():
                meta["previewable"] = True
                meta["text"] = text[:limit]
                meta["note"] = "已抽取正文预览（非全文）"
            else:
                meta["note"] = "办公/PDF 文件：未能抽出正文，请结合文件名与系统建议判断"
        except Exception:
            meta["note"] = "办公/PDF 文件：请结合文件名与系统建议人工判断"
        return meta
    if suffix in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}:
        try:
            from .vision_caption import caption_image

            cap = caption_image(path, max_chars=limit)
            text = (cap.get("text") or "").strip()
            if text:
                meta["previewable"] = True
                meta["text"] = text
                meta["note"] = (
                    "已识图/文件名启发（非像素级认证结论，终审请打开原图核对）"
                    if cap.get("provider") == "minimax"
                    else "图片：已按文件名启发生成说明；配置 MINIMAX_API_KEY 后可自动识图"
                )
                meta["vision_provider"] = cap.get("provider")
            else:
                meta["note"] = "图片文件：未能生成说明，请人工打开查看"
        except Exception as e:
            meta["note"] = f"图片文件：识图异常（{e}），请人工查看"
        return meta
    meta["note"] = "二进制或不支持预览的类型：请结合文件名与路径人工判断"
    return meta


def preview_course_zip(
    zip_path: Path | str,
    *,
    mode: str = "create",
    use_ai: bool = True,
    course_id_override: str | None = None,
    course_name_override: str | None = None,
    year_term_override: str | None = None,
    teacher_ids: list[str] | None = None,
    progress_cb: Any | None = None,
    session_id: str | None = None,
    skip_pending_gate: bool = False,
) -> dict[str, Any]:
    """解压 + 系统/AI 分类，不写业务库；返回可人工终审的会话。"""
    zip_path = Path(zip_path)
    if not zipfile.is_zipfile(zip_path):
        return {"ok": False, "blocked": True, "error": "文件不是有效 ZIP"}

    size = zip_path.stat().st_size if zip_path.is_file() else 0
    from .import_limits import MAX_ZIP_BYTES, zip_too_large_message

    if size > MAX_ZIP_BYTES:
        return {"ok": False, "blocked": True, "error": zip_too_large_message(size)}

    def progress(pct: int, step: str, message: str, **extra: Any) -> None:
        if callable(progress_cb):
            try:
                progress_cb(pct, step, message, **extra)
            except Exception:
                pass

    if not skip_pending_gate:
        pending = get_pending_import()
        if pending.get("pending"):
            return {
                "ok": False,
                "blocked": True,
                "pending": True,
                "session_id": pending.get("session_id"),
                "course_name": pending.get("course_name"),
                "error": (
                    f"有课程「{pending.get('course_name') or '未命名'}」尚未完成人工终审，"
                    "不能导入新课。请先完成终审入库，或放弃本次终审后再上传。"
                ),
            }

    SESSION_ROOT.mkdir(parents=True, exist_ok=True)
    session_id = session_id or ("IMP-" + uuid.uuid4().hex[:12])
    sess = SESSION_ROOT / session_id
    sess.mkdir(parents=True, exist_ok=True)
    saved_zip = sess / "upload.zip"
    if Path(zip_path).resolve() != saved_zip.resolve():
        shutil.copy2(zip_path, saved_zip)

    progress(5, "upload", "ZIP 已接收，开始解压…")
    extracted = sess / "extracted"
    if extracted.exists():
        shutil.rmtree(extracted)
    extracted.mkdir(parents=True)
    with zipfile.ZipFile(saved_zip, "r") as zf:
        _safe_extract(zf, extracted)
    root = find_package_root(extracted)
    progress(12, "extract", "解压完成，定位课程根目录…")

    meta = load_meta(root)
    if mode in {"replace", "supplement"}:
        if not course_id_override:
            return {
                "ok": False,
                "blocked": True,
                "error": "补充/重新导入请先选择目标课程",
            }
        # 必须以用户选择的课程为准，绝不用 ZIP 里的 demo course_id/课名另开一门
        meta["course_id"] = course_id_override
        try:
            from .db import connect

            conn = connect(DEFAULT_DB)
            row = conn.execute(
                "SELECT name, year_term FROM course WHERE course_id=?",
                (course_id_override,),
            ).fetchone()
            conn.close()
            if row and row["name"]:
                meta["name"] = row["name"]
                meta.pop("_meta_missing", None)
            if row and row["year_term"] and not year_term_override:
                meta["year_term"] = row["year_term"]
        except Exception:
            pass
        # 补充模式不接受 ZIP 课名覆盖，避免「混杂包」之类测试包改名已有课
        course_name_override = None
    else:
        if course_id_override:
            meta["course_id"] = course_id_override
        elif mode == "create" and course_name_override:
            import hashlib

            meta["course_id"] = (
                "CRS-" + hashlib.sha1(course_name_override.encode("utf-8")).hexdigest()[:10]
            )
        if course_name_override:
            meta["name"] = course_name_override
            meta.pop("_meta_missing", None)

    if year_term_override:
        meta["year_term"] = year_term_override

    from .gap_checklist import build_gap_checklist
    from .zip_classify_agent import build_verdict_texts, classify_package, slot_plain

    classify_report = classify_package(root, use_ai=use_ai, progress_cb=progress_cb)
    gap = build_gap_checklist(classify_report)

    files_out: list[dict[str, Any]] = []
    for it in classify_report.get("items") or []:
        rel = str(it.get("path") or "")
        abs_path = Path(it.get("abs") or (root / rel))
        preview = _read_preview(abs_path)
        kind = classify_file_kind(rel, preview.get("suffix"))
        system_slot = it.get("slot") or "uncategorized"
        method = it.get("method") or "heuristic"
        importable = bool(it.get("importable", True))
        preview_text = (preview.get("text") or "")[:2000] or (it.get("snippet") or "")
        verdict = build_verdict_texts(it, preview_text)
        files_out.append(
            {
                "path": rel,
                "name": Path(rel).name,
                "system_slot": system_slot,
                "system_label": slot_plain(system_slot),
                "clause_id": it.get("clause_id"),
                "confidence": it.get("confidence"),
                "method": method,
                "method_label": verdict["method_label"],
                "matched_by": it.get("matched_by") or "",
                "system_reason": verdict["system_analysis"],
                "system_analysis": verdict["system_analysis"],
                "ai_note": verdict["ai_analysis"],
                "ai_analysis": verdict["ai_analysis"],
                "suggest": verdict["suggest"],
                "suggest_label": verdict["suggest_label"],
                "why": verdict["why"],
                "snippet": it.get("snippet") or preview_text[:400],
                "preview": preview,
                "importable": importable,
                "reject_reason": it.get("reject_reason"),
                "decision": "accept" if importable else "reject",
                "human_slot": system_slot,
                **kind,
            }
        )

    kind_summary = summarize_kinds(files_out)
    steps = [
        {"id": "upload", "title": "① 接收 ZIP", "status": "done", "detail": f"已保存会话 {session_id}"},
        {
            "id": "extract",
            "title": "② 解压并定位课程根目录",
            "status": "done",
            "detail": str(root.relative_to(sess)) if str(root).startswith(str(sess)) else root.name,
        },
        {
            "id": "type_read",
            "title": "③ 按文件类型抽正文 / 识图（PDF·Word·Excel·图片各走各的）",
            "status": "done",
            "detail": kind_summary["headline"],
        },
        {
            "id": "classify",
            "title": "④ 系统规则分类 +（可选）AI 意见",
            "status": "done",
            "detail": classify_report.get("message") or "",
        },
        {
            "id": "human",
            "title": "⑤ 人工终审（看材料 → 采纳/拒绝/改类；覆盖建议须写理由）",
            "status": "pending",
            "detail": "系统与 AI 只给意见；请点开材料后确认是否入库",
        },
        {
            "id": "commit",
            "title": "⑥ 确认后写入 SQLite 数据库",
            "status": "idle",
            "detail": f"目标库：{DEFAULT_DB}",
        },
        {
            "id": "score_loop",
            "title": "⑦ 达成分析回写教师端，教师改进后再交",
            "status": "idle",
            "detail": "入库后认证端出分；教师端按缺口补材料，再传送，再审",
        },
    ]

    payload = {
        "ok": True,
        "phase": "preview",
        "session_id": session_id,
        "created_at": _now(),
        "mode": mode,
        "use_ai": use_ai,
        "meta": {
            "course_id": meta.get("course_id"),
            "name": meta.get("name"),
            "year_term": meta.get("year_term") or "",
            "program_id": meta.get("program_id"),
        },
        "course_name_override": course_name_override,
        "course_id_override": course_id_override or meta.get("course_id"),
        "year_term_override": year_term_override,
        "steps": steps,
        "summary": classify_report.get("summary"),
        "classification_message": classify_report.get("message"),
        "gap_checklist": gap,
        "missing_policy": gap.get("missing_policy") or {},
        "type_pipeline": kind_summary,
        "files": files_out,
        "slot_choices": SLOT_CHOICES,
        "db_path": str(DEFAULT_DB),
        "teacher_ids": [str(x) for x in (teacher_ids or []) if str(x).strip()],
        "hint": "尚未写入业务数据库；确认入库后才会落库",
        "pipeline": [
            "接收 ZIP",
            "解压并定位课程根目录",
            "按类型抽正文或识图（PDF/Word/Excel/图片不是同一套）",
            "规则归类 + 可选大模型意见",
            "人工终审（覆盖建议须写理由）",
            "写入 SQLite",
            "达成分析回写教师端，教师改进后再交",
        ],
    }
    (sess / "preview.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (sess / "meta_overrides.json").write_text(
        json.dumps(
            {
                "mode": mode,
                "use_ai": use_ai,
                # 补充/覆盖：只锁定用户选的 course_id；课名留空以保留库内原名
                "course_id_override": meta.get("course_id"),
                "course_name_override": course_name_override if mode == "create" else None,
                "year_term_override": year_term_override or meta.get("year_term"),
                "teacher_ids": [str(x) for x in (teacher_ids or []) if str(x).strip()],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    _write_pending_lock(
        {
            "session_id": session_id,
            "created_at": payload["created_at"],
            "course_id": payload["meta"].get("course_id"),
            "course_name": payload["meta"].get("name") or course_name_override or "",
            "mode": mode,
        }
    )
    progress(100, "done", "分析完成，可进入系统/AI 意见页")
    return payload


def count_running_ai_jobs() -> int:
    """统计认证入库 + 教师材料正在跑的分析任务。"""
    n = 0
    if SESSION_ROOT.is_dir():
        for p in SESSION_ROOT.glob("*/job.json"):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if data.get("status") == "running":
                    n += 1
            except Exception:
                continue
    drafts = ROOT / "storage" / "teacher_material_drafts"
    if drafts.is_dir():
        for p in drafts.glob("*/job.json"):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if data.get("status") == "running":
                    n += 1
            except Exception:
                continue
    return n


def _write_import_job(sess: Path, payload: dict[str, Any]) -> None:
    (sess / "job.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def start_import_preview_job(
    zip_bytes: bytes,
    *,
    filename: str = "upload.zip",
    mode: str = "create",
    use_ai: bool = True,
    course_id_override: str | None = None,
    course_name_override: str | None = None,
    year_term_override: str | None = None,
    teacher_ids: list[str] | None = None,
) -> dict[str, Any]:
    """异步启动认证端 ZIP 预览：立刻返回 job_id，前端轮询。"""
    import threading

    from .import_limits import (
        MAX_RUNNING_AI_JOBS,
        MAX_ZIP_BYTES,
        busy_message,
        zip_too_large_message,
    )

    if not zip_bytes:
        return {"ok": False, "error": "请上传 ZIP 文件"}
    if len(zip_bytes) > MAX_ZIP_BYTES:
        return {"ok": False, "blocked": True, "error": zip_too_large_message(len(zip_bytes))}

    pending = get_pending_import()
    if pending.get("pending"):
        return {
            "ok": False,
            "blocked": True,
            "pending": True,
            "session_id": pending.get("session_id"),
            "course_name": pending.get("course_name"),
            "error": (
                f"有课程「{pending.get('course_name') or '未命名'}」尚未完成人工终审，"
                "不能导入新课。请先完成终审入库，或放弃本次终审后再上传。"
            ),
        }

    running = count_running_ai_jobs()
    if running >= MAX_RUNNING_AI_JOBS:
        return {"ok": False, "blocked": True, "busy": True, "error": busy_message(running)}

    SESSION_ROOT.mkdir(parents=True, exist_ok=True)
    session_id = "IMP-" + uuid.uuid4().hex[:12]
    sess = SESSION_ROOT / session_id
    sess.mkdir(parents=True, exist_ok=True)
    (sess / "upload.zip").write_bytes(zip_bytes)

    expect = (
        "启用 AI 时通常需要数十秒到 1～2 分钟（文件多或含图片识图时可能更久），属正常；请看进度，勿重复点击。"
        if use_ai
        else "仅规则+正文/图片启发，通常数秒到半分钟。"
    )
    _write_import_job(
        sess,
        {
            "ok": True,
            "job_id": session_id,
            "session_id": session_id,
            "status": "running",
            "pct": 2,
            "step": "queued",
            "message": "任务已排队，准备解压与扫描…",
            "use_ai": use_ai,
            "expect": expect,
            "filename": filename,
        },
    )

    def _run() -> None:
        def progress(pct: int, step: str, message: str, **extra: Any) -> None:
            state = {
                "ok": True,
                "job_id": session_id,
                "session_id": session_id,
                "status": "running",
                "pct": max(0, min(99, int(pct))),
                "step": step,
                "message": message,
                "use_ai": use_ai,
                "expect": expect,
            }
            state.update({k: v for k, v in extra.items() if k in {"ai_count", "done", "total"}})
            _write_import_job(sess, state)

        try:
            result = preview_course_zip(
                sess / "upload.zip",
                mode=mode,
                use_ai=use_ai,
                course_id_override=course_id_override,
                course_name_override=course_name_override,
                year_term_override=year_term_override,
                teacher_ids=teacher_ids,
                progress_cb=progress,
                session_id=session_id,
                skip_pending_gate=True,
            )
            if not result.get("ok"):
                _write_import_job(
                    sess,
                    {
                        "ok": False,
                        "job_id": session_id,
                        "session_id": session_id,
                        "status": "error",
                        "pct": 100,
                        "step": "error",
                        "message": result.get("error") or "分析失败",
                        "error": result.get("error") or "分析失败",
                        "pending": result.get("pending"),
                        "expect": expect,
                    },
                )
                return
            _write_import_job(
                sess,
                {
                    "ok": True,
                    "job_id": session_id,
                    "session_id": session_id,
                    "status": "done",
                    "pct": 100,
                    "step": "done",
                    "message": "分析完成",
                    "use_ai": use_ai,
                    "expect": expect,
                    "result": result,
                },
            )
        except Exception as e:
            _write_import_job(
                sess,
                {
                    "ok": False,
                    "job_id": session_id,
                    "session_id": session_id,
                    "status": "error",
                    "pct": 100,
                    "step": "error",
                    "message": f"分析异常：{e}",
                    "error": str(e),
                    "expect": expect,
                },
            )

    threading.Thread(target=_run, daemon=True).start()
    return {
        "ok": True,
        "async": True,
        "job_id": session_id,
        "session_id": session_id,
        "status": "running",
        "expect": expect,
        "message": "已开始分析。" + expect,
        "pipeline": [
            "解压 ZIP",
            "扫描文件类型",
            "抽正文 / 识图",
            "规则归类 + 可选 AI",
            "人工终审",
        ],
    }


def get_import_preview_job(job_id: str) -> dict[str, Any]:
    job_id = (job_id or "").strip()
    path = SESSION_ROOT / job_id / "job.json"
    if not path.is_file():
        return {"ok": False, "error": "任务不存在或已过期"}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"ok": False, "error": "任务状态损坏"}
    data["ok"] = data.get("ok", True)
    # 完成后若 result 过大，仍可从 preview.json 读取
    if data.get("status") == "done" and not data.get("result"):
        preview = SESSION_ROOT / job_id / "preview.json"
        if preview.is_file():
            try:
                data["result"] = json.loads(preview.read_text(encoding="utf-8"))
            except Exception:
                pass
    return data


def _resolve_session_target(session_id: str, rel_path: str) -> tuple[Path | None, str | None, str]:
    """返回 (文件绝对路径, 错误信息, 规范化相对路径)。"""
    sess = SESSION_ROOT / session_id
    preview_path = sess / "preview.json"
    if not preview_path.is_file():
        return None, "会话不存在或已过期", ""
    extracted = sess / "extracted"
    root = find_package_root(extracted)
    rel = rel_path.replace("\\", "/").lstrip("/")
    if ".." in rel.split("/"):
        return None, "非法路径", rel
    target = (root / rel).resolve()
    if not str(target).startswith(str(root.resolve())):
        return None, "非法路径", rel
    if not target.is_file():
        target2 = (extracted / rel).resolve()
        if target2.is_file() and str(target2).startswith(str(extracted.resolve())):
            target = target2
        else:
            return None, "文件不存在", rel
    return target, None, rel


def get_session_file(session_id: str, rel_path: str) -> dict[str, Any]:
    target, err, rel = _resolve_session_target(session_id, rel_path)
    if err or target is None:
        return {"ok": False, "error": err or "文件不存在"}
    preview = _read_preview(target, limit=12000)
    return {
        "ok": True,
        "path": rel,
        "name": target.name,
        "preview": preview,
        "download_url": f"/api/import/session/{session_id}/download?path={rel}",
    }


def get_session_file_bytes(session_id: str, rel_path: str) -> dict[str, Any]:
    """供下载原文件：返回路径与二进制。"""
    target, err, rel = _resolve_session_target(session_id, rel_path)
    if err or target is None:
        return {"ok": False, "error": err or "文件不存在"}
    return {
        "ok": True,
        "path": rel,
        "name": target.name,
        "bytes": target.read_bytes(),
        "size": target.stat().st_size,
    }


def _suggest_of(f: dict[str, Any]) -> str:
    return str(f.get("suggest") or ("accept" if f.get("importable", True) else "reject")).lower()


def validate_human_overrides(
    files: list[dict[str, Any]], decisions: list[dict[str, Any]]
) -> dict[str, Any]:
    """覆盖系统/AI 建议时必须写理由，防止随手勾错。"""
    by_path = {str(d.get("path")): d for d in decisions if d.get("path")}
    need: list[dict[str, str]] = []
    for f in files:
        d = by_path.get(str(f.get("path") or ""), {})
        decision = str(d.get("decision") or f.get("decision") or "reject")
        sug = _suggest_of(f)
        conflict = (decision == "accept" and sug in {"reject", "skip"}) or (
            decision == "reject" and sug == "accept"
        )
        if not conflict:
            continue
        reason = str(d.get("override_reason") or f.get("override_reason") or "").strip()
        if len(reason) < 8:
            need.append(
                {
                    "path": str(f.get("path") or ""),
                    "name": str(f.get("name") or Path(str(f.get("path") or "")).name),
                    "suggest": sug,
                    "decision": decision,
                }
            )
    if not need:
        return {"ok": True}
    names = "、".join(x["name"] for x in need[:8])
    extra = f" 等 {len(need)} 份" if len(need) > 8 else ""
    return {
        "ok": False,
        "blocked": True,
        "error": (
            f"与系统/AI 建议不一致的文件须填写覆盖理由（至少 8 字）：{names}{extra}。"
            "防止随手勾错把无关材料入库，或把真证据拒掉。"
        ),
        "need_reason": need,
    }


def commit_import_session(
    session_id: str,
    decisions: list[dict[str, Any]] | None = None,
    *,
    db_path: Path | str | None = None,
    committed_by: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """按人工终审结果写入数据库。"""
    sess = SESSION_ROOT / session_id
    preview_path = sess / "preview.json"
    zip_path = sess / "upload.zip"
    overrides_path = sess / "meta_overrides.json"
    if not preview_path.is_file() or not zip_path.is_file():
        return {"ok": False, "blocked": True, "error": "会话不存在或已过期，请重新上传预览"}

    preview = json.loads(preview_path.read_text(encoding="utf-8"))
    overrides = json.loads(overrides_path.read_text(encoding="utf-8")) if overrides_path.is_file() else {}
    decisions = decisions or []
    gate = validate_human_overrides(preview.get("files") or [], decisions)
    if not gate.get("ok"):
        return gate
    by_path = {str(d.get("path")): d for d in decisions if d.get("path")}

    who = None
    if committed_by:
        who = {
            "user_id": committed_by.get("user_id"),
            "username": committed_by.get("username"),
            "display_name": committed_by.get("display_name") or committed_by.get("username"),
            "role": committed_by.get("role"),
        }
    if not who or not (who.get("display_name") or who.get("username")):
        # 未拿到登录人时仍要落名，避免溯源「谁写的」只剩时间戳
        who = {
            "user_id": None,
            "username": "accred",
            "display_name": "认证端",
            "role": "accred",
        }
    # 把人工决定写回 preview（便于留痕：谁、建议、决定、理由）
    for f in preview.get("files") or []:
        d = by_path.get(f.get("path")) or {}
        if d.get("human_slot"):
            f["human_slot"] = d["human_slot"]
        decision = str(d.get("decision") or f.get("decision") or "reject")
        sug = _suggest_of(f)
        custom = str(d.get("override_reason") or f.get("override_reason") or "").strip()
        conflict = (decision == "accept" and sug in {"reject", "skip"}) or (
            decision == "reject" and sug == "accept"
        )
        if conflict:
            reason_kind = "override"
            reason = custom
        elif decision == "accept":
            reason_kind = "follow"
            reason = custom or "按系统建议入库"
        else:
            reason_kind = "follow"
            reason = custom or "按系统建议不入库"
        f["decision"] = decision
        f["reason_kind"] = reason_kind
        f["override_reason"] = reason
        f["decided_by"] = who
        f["decided_at"] = _now()
    preview["human_committed_at"] = _now()
    preview["committed_by"] = who
    preview_path.write_text(json.dumps(preview, ensure_ascii=False, indent=2), encoding="utf-8")

    # 构造「仅含人工采纳文件」的临时 ZIP，避免拒绝项入库
    with tempfile.TemporaryDirectory(prefix="commit_zip_") as tmp:
        tmp_root = Path(tmp) / "pkg"
        extracted = sess / "extracted"
        src_root = find_package_root(extracted)
        tmp_root.mkdir(parents=True)

        # 复制 meta/links
        for name in ("meta.json", "links.json"):
            p = src_root / name
            if p.is_file():
                shutil.copy2(p, tmp_root / name)

        accepted_count = 0
        human_accepted: list[dict[str, Any]] = []
        human_rejected: list[dict[str, Any]] = []
        for f in preview.get("files") or []:
            rel = str(f.get("path") or "")
            name = Path(rel).name or str(f.get("name") or "")
            decision = f.get("decision") or "reject"
            slot = f.get("human_slot") or f.get("system_slot") or "uncategorized"
            if decision != "accept":
                human_rejected.append(
                    {
                        "path": rel,
                        "file_name": name,
                        "slot": slot,
                        "reject_reason": f.get("reject_reason")
                        or f.get("why")
                        or f.get("system_reason")
                        or "人工终审未勾选「采纳入库」",
                        "suggest": f.get("suggest"),
                        "decision": "reject",
                        "override_reason": f.get("override_reason") or "",
                    }
                )
                continue
            src = src_root / rel
            if not src.is_file():
                src = extracted / rel
            if not src.is_file():
                human_rejected.append(
                    {
                        "path": rel,
                        "file_name": name,
                        "slot": slot,
                        "reject_reason": "终审勾选了入库，但会话中找不到原文件",
                        "decision": "reject",
                    }
                )
                continue
            if slot == "uncategorized":
                human_rejected.append(
                    {
                        "path": rel,
                        "file_name": name,
                        "slot": slot,
                        "reject_reason": "仍为未分类，无法写入能力链，已跳过",
                        "decision": "reject",
                    }
                )
                continue
            if slot == "standards" or str(slot).startswith("4."):
                clause = f.get("clause_id") or (slot if str(slot).startswith("4.") else "4.4.4")
                dest_dir = tmp_root / "standards" / str(clause)
            elif slot in CHAIN_DIRS:
                dest_dir = tmp_root / slot
            else:
                dest_dir = tmp_root / "03_course"
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / src.name
            # 避免重名覆盖
            if dest.exists():
                dest = dest_dir / f"{src.stem}_{accepted_count}{src.suffix}"
            shutil.copy2(src, dest)
            accepted_count += 1
            human_accepted.append(
                {
                    "path": rel,
                    "file_name": name,
                    "slot": slot,
                    "clause_id": f.get("clause_id"),
                    "decision": "accept",
                    "suggest": f.get("suggest"),
                    "override_reason": f.get("override_reason") or "",
                }
            )

        if accepted_count == 0:
            return {
                "ok": False,
                "blocked": True,
                "error": "没有勾选任何「采纳入库」的文件。请至少保留一份可归类材料。",
                "session_id": session_id,
            }

        out_zip = Path(tmp) / "human_approved.zip"
        with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for p in tmp_root.rglob("*"):
                if p.is_file():
                    zf.write(p, p.relative_to(tmp_root).as_posix())

        result = import_course_zip(
            out_zip,
            mode=overrides.get("mode") or preview.get("mode") or "create",
            db_path=db_path or DEFAULT_DB,
            use_ai_lint=False,  # 人工已审，避免二次 AI 改判
            course_id_override=overrides.get("course_id_override"),
            course_name_override=overrides.get("course_name_override"),
            year_term_override=overrides.get("year_term_override"),
            force_duplicates=False,
            teacher_ids=overrides.get("teacher_ids") or preview.get("teacher_ids") or [],
        )
        result["session_id"] = session_id
        result["phase"] = "committed"
        result["committed_at"] = preview.get("human_committed_at")
        result["committed_by"] = who
        result["human_accepted_files"] = accepted_count
        result["human_rejected_files"] = len(human_rejected)
        result["human_review"] = {
            "accepted": human_accepted,
            "rejected": human_rejected,
            "summary": {
                "total_files": len(human_accepted) + len(human_rejected),
                "accepted": len(human_accepted),
                "rejected": len(human_rejected),
            },
        }
        # 结果页优先展示人工终审拒绝项（勿被二次分类的「拒绝 0」盖掉）
        result["rejected"] = human_rejected
        result["db_path"] = str(Path(db_path) if db_path else DEFAULT_DB)
        result["package_store"] = str(PACKAGE_STORE)
        # 更新步骤状态
        result["steps"] = [
            {"id": "upload", "title": "① 接收 ZIP", "status": "done"},
            {"id": "extract", "title": "② 解压", "status": "done"},
            {"id": "classify", "title": "③ 系统/AI 意见", "status": "done"},
            {"id": "human", "title": "④ 人工终审", "status": "done"},
            {
                "id": "commit",
                "title": "⑤ 写入 SQLite",
                "status": "done" if result.get("ok") else "error",
                "detail": result.get("message") or result.get("error") or "",
            },
        ]
        (sess / "commit_result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if result.get("ok"):
            inbox_id = preview.get("inbox_package_id")
            trace = {
                "session_id": session_id,
                "phase": "committed",
                "committed_at": preview.get("human_committed_at"),
                "committed_by": preview.get("committed_by"),
                "inbox_package_id": inbox_id,
                "course_id": result.get("course_id")
                or (preview.get("meta") or {}).get("course_id"),
                "mode": preview.get("mode"),
                "human_review": result.get("human_review"),
            }
            (sess / "commit_trace.json").write_text(
                json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            if inbox_id:
                try:
                    from .package_handoff import mark_inbox_status

                    mark_inbox_status(str(inbox_id), "imported")
                except Exception:
                    pass
            _clear_pending_lock()
        return result
