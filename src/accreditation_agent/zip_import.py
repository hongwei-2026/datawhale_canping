"""课程 ZIP 入库：结构检查（提醒不阻断）+ create / replace / supplement。"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Literal

from .db import ROOT, connect
from .lab_import import DEFAULT_DB, PROGRAM_ID, RESOURCE_KEYWORDS
from .zip_package import (
    CHAIN_DIRS,
    CHAIN_MEANING,
    clause_folder_name,
    load_level2_clauses,
)

Mode = Literal["create", "replace", "supplement"]

PACKAGE_STORE = ROOT / "storage" / "course_packages"
SKIP_NAMES = {".gitkeep", "thumbs.db", ".ds_store"}


def _is_skip_file(name: str) -> bool:
    low = name.lower()
    if low in SKIP_NAMES:
        return True
    if low.startswith("readme"):
        return True
    return False


def decode_zip_filename(info: zipfile.ZipInfo) -> str:
    """还原 ZIP 条目文件名。

    Windows「发送到压缩文件夹」常用 GBK 存中文名且不置 UTF-8 标志；
    Python zipfile 会按 CP437 解出来，界面就变成「┐╝║╦…pdf」。
    """
    name = (info.filename or "").replace("\\", "/")
    if not name:
        return name
    # 官方 UTF-8 标志（bit 11）
    if info.flag_bits & 0x800:
        return name
    try:
        raw = name.encode("cp437")
    except UnicodeEncodeError:
        # 已是正常 Unicode，无法按 cp437 回退
        return name

    def _cjk_score(s: str) -> int:
        return sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff")

    candidates: list[str] = []
    for enc in ("utf-8", "gbk", "gb18030", "big5"):
        try:
            candidates.append(raw.decode(enc))
        except UnicodeDecodeError:
            continue
    if not candidates:
        return raw.decode("gbk", errors="replace").replace("\\", "/")

    best = max(candidates, key=_cjk_score)
    # 没有汉字时优先 utf-8，再退回 gbk
    if _cjk_score(best) == 0:
        for enc_name, text in zip(("utf-8", "gbk", "gb18030", "big5"), candidates):
            if enc_name == "utf-8":
                return text.replace("\\", "/")
        return candidates[0].replace("\\", "/")
    return best.replace("\\", "/")


def _safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for info in zf.infolist():
        name = decode_zip_filename(info)
        if name.startswith("/") or ".." in name.split("/"):
            continue
        target = dest / name
        if info.is_dir() or name.endswith("/"):
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info) as src, open(target, "wb") as out:
            shutil.copyfileobj(src, out)


def find_package_root(extracted: Path) -> Path:
    """定位含 meta.json 或 standards/ 的课程根。"""
    if (extracted / "meta.json").is_file() or (extracted / "standards").is_dir():
        return extracted
    dirs = [p for p in extracted.iterdir() if p.is_dir() and not p.name.startswith("__")]
    if len(dirs) == 1:
        child = dirs[0]
        if (child / "meta.json").is_file() or (child / "standards").is_dir():
            return child
        for s in [p for p in child.iterdir() if p.is_dir()]:
            if (s / "meta.json").is_file() or (s / "standards").is_dir():
                return s
        return child
    for d in dirs:
        if (d / "meta.json").is_file() or (d / "standards").is_dir():
            return d
    return extracted


def load_meta(root: Path) -> dict[str, Any]:
    meta_path = root / "meta.json"
    if meta_path.is_file():
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    return {
        "course_id": "CRS-" + hashlib.sha1(root.name.encode("utf-8")).hexdigest()[:10],
        "name": root.name or "未命名课程",
        "course_code": "",
        "course_type": "lab",
        "year_term": "",
        "program_id": PROGRAM_ID,
        "_meta_missing": True,
    }


def lint_package_structure(root: Path, meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """规则层检查：只产生 warnings / notes，不阻断。"""
    meta = meta or load_meta(root)
    warnings: list[str] = []
    notes: list[str] = []
    empty_dirs: list[str] = []
    missing_chain: list[str] = []
    missing_standards: list[str] = []
    present_standards: list[str] = []
    file_counts: dict[str, int] = {}

    if meta.get("_meta_missing"):
        warnings.append("缺少有效 meta.json，已用目录名生成临时 course_id（仍可导入）")
    else:
        for key in ("course_id", "name", "year_term"):
            if not meta.get(key):
                warnings.append(f"meta.json 建议填写字段：{key}")

    for d in CHAIN_DIRS:
        p = root / d
        if not p.is_dir():
            missing_chain.append(d)
            warnings.append(f"缺少能力链目录：{d}/（{CHAIN_MEANING.get(d, '')}）")
            continue
        files = [f for f in p.rglob("*") if f.is_file() and not _is_skip_file(f.name)]
        file_counts[d] = len(files)
        if not files:
            empty_dirs.append(d)
            notes.append(f"空目录（允许）：{d}/ — 将触发材料缺口类分析")

    std_root = root / "standards"
    expected = {
        clause_folder_name(c["clause_id"], c["title"]): c["clause_id"] for c in load_level2_clauses()
    }
    by_id = {cid: name for name, cid in expected.items()}

    if not std_root.is_dir():
        warnings.append("缺少 standards/ 目录（规范要求包含全部二级条款文件夹）")
        missing_standards = list(by_id.keys())
    else:
        found_dirs = {p.name: p for p in std_root.iterdir() if p.is_dir()}
        matched_ids: set[str] = set()
        for name, folder in found_dirs.items():
            cid = None
            if name in expected:
                cid = expected[name]
            else:
                m = re.match(r"^(4\.\d+(?:\.\d+)*)", name)
                if m and m.group(1) in by_id:
                    cid = m.group(1)
            if not cid:
                notes.append(f"standards/ 下未识别的文件夹：{name}")
                continue
            matched_ids.add(cid)
            present_standards.append(cid)
            files = [f for f in folder.rglob("*") if f.is_file() and not _is_skip_file(f.name)]
            file_counts[f"standards/{name}"] = len(files)
            if not files:
                empty_dirs.append(f"standards/{name}")
        for cid in by_id:
            if cid not in matched_ids:
                missing_standards.append(cid)
        if missing_standards:
            sample = ", ".join(missing_standards[:8])
            more = "…" if len(missing_standards) > 8 else ""
            warnings.append(
                f"standards/ 缺少 {len(missing_standards)} 个二级条款文件夹"
                f"（规范要求全覆盖；空文件夹即可）。缺失如：{sample}{more}"
            )

    years = root / "years"
    year_terms: list[str] = []
    if years.is_dir():
        year_terms = sorted(p.name for p in years.iterdir() if p.is_dir())
        notes.append(f"检测到年份分册 years/：{', '.join(year_terms) or '（空）'}")

    links_path = root / "links.json"
    if not links_path.is_file():
        notes.append("未提供 links.json（可选；无映射时分析会标「未纳入/无法判定」）")
    else:
        try:
            links = json.loads(links_path.read_text(encoding="utf-8"))
            n = len(links.get("links", [])) if isinstance(links, dict) else 0
            notes.append(f"links.json 含 {n} 条映射")
        except json.JSONDecodeError:
            warnings.append("links.json 不是合法 JSON（将忽略映射，仍可导入）")

    return {
        "ok_to_import": True,
        "warnings": warnings,
        "notes": notes,
        "empty_dirs": empty_dirs,
        "missing_chain_dirs": missing_chain,
        "missing_standard_clauses": missing_standards,
        "present_standard_clauses": sorted(set(present_standards)),
        "file_counts": file_counts,
        "year_terms_in_package": year_terms,
        "meta_summary": {
            "course_id": meta.get("course_id"),
            "name": meta.get("name"),
            "year_term": meta.get("year_term") or "",
            "course_code": meta.get("course_code") or "",
        },
    }


def ai_lint_package(root: Path, structure: dict[str, Any]) -> dict[str, Any]:
    """AI 提醒：结构与抽样文件；失败则返回 skipped。"""
    try:
        from .content_audit import _deepseek_chat
    except Exception as e:
        return {"skipped": True, "reason": str(e)}

    sample_files: list[str] = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or _is_skip_file(p.name):
            continue
        if p.suffix.lower() in {".txt", ".md", ".json", ".csv"}:
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")[:400]
            except Exception:
                text = ""
            rel = str(p.relative_to(root)).replace("\\", "/")
            sample_files.append(f"{rel}: {text[:200]}")
        if len(sample_files) >= 8:
            break

    payload = {
        "structure_warnings": structure.get("warnings", [])[:20],
        "empty_dirs": structure.get("empty_dirs", [])[:30],
        "missing_standards": structure.get("missing_standard_clauses", [])[:32],
        "meta": structure.get("meta_summary"),
        "sample_files": sample_files,
    }
    system = {
        "role": "system",
        "content": (
            "你是工程认证课程 ZIP 入库质检助手。只输出 JSON。"
            "空目录与材料不规范允许导入；你的职责是提醒风险，不是拒绝。"
        ),
    }
    user = {
        "role": "user",
        "content": (
            "根据下列课程 ZIP 检查摘要，给出入库提醒（不阻断）。\n"
            + json.dumps(payload, ensure_ascii=False)
            + "\n\n输出字段：\n"
            "summary: 一句话总评\n"
            "risk_level: 低|中|高\n"
            "reminders: 字符串数组（具体、可操作）\n"
            "missing_impact: 缺失标准文件夹对后续分析的影响说明\n"
            "content_hints: 对抽样文件内容是否可能「虚胖/无实质」的简短提示数组\n"
            "year_term_advice: 关于学年学期划分的建议\n"
        ),
    }
    try:
        raw = _deepseek_chat([system, user], timeout=90)
        data = json.loads(raw)
        data["skipped"] = False
        return data
    except Exception as e:
        return {"skipped": True, "reason": str(e)}


def _delete_course_graph(conn, course_id: str) -> None:
    """删除一门课在图谱中的实体与关联文件。"""
    exp_ids = [
        r["experiment_id"]
        for r in conn.execute("SELECT experiment_id FROM experiment WHERE course_id=?", (course_id,))
    ]
    work_ids = [
        r["work_id"]
        for r in conn.execute("SELECT work_id FROM student_work WHERE course_id=?", (course_id,))
    ]
    conn.execute(
        """DELETE FROM support_relation WHERE
           (from_type='course' AND from_id=?) OR (to_type='course' AND to_id=?)""",
        (course_id, course_id),
    )
    for eid in exp_ids:
        conn.execute(
            """DELETE FROM support_relation WHERE
               (from_type='experiment' AND from_id=?) OR (to_type='experiment' AND to_id=?)""",
            (eid, eid),
        )
    for wid in work_ids:
        conn.execute(
            """DELETE FROM support_relation WHERE
               (from_type='student_work' AND from_id=?) OR (to_type='student_work' AND to_id=?)""",
            (wid, wid),
        )

    art_ids = {
        r["artifact_id"]
        for r in conn.execute(
            """SELECT artifact_id FROM artifact_link
               WHERE (entity_type='course' AND entity_id=?)
                  OR (entity_type='experiment' AND entity_id IN
                        (SELECT experiment_id FROM experiment WHERE course_id=?))
                  OR (entity_type='student_work' AND entity_id IN
                        (SELECT work_id FROM student_work WHERE course_id=?))""",
            (course_id, course_id, course_id),
        )
    }
    for aid in art_ids:
        conn.execute("DELETE FROM artifact WHERE artifact_id=?", (aid,))

    conn.execute("DELETE FROM resource WHERE course_id=?", (course_id,))
    conn.execute("DELETE FROM knowledge_point WHERE course_id=?", (course_id,))
    conn.execute("DELETE FROM course WHERE course_id=?", (course_id,))


def _ensure_program(conn, program_id: str) -> None:
    row = conn.execute("SELECT 1 FROM program WHERE program_id=?", (program_id,)).fetchone()
    if row:
        return
    conn.execute(
        """INSERT INTO program(program_id, name, school, discipline_category,
           standard_version, status, notes)
           VALUES (?,?,?,?,?,?,?)""",
        (
            program_id,
            "演示专业（ZIP 导入）",
            "示例高校",
            "电子信息类",
            "CEEAA-2024",
            "active",
            "ZIP 入库自动创建",
        ),
    )


def _add_artifact(
    conn,
    file_path: Path,
    storage_rel: str,
    program_id: str,
    evidence: str,
    year_term: str | None,
    *,
    content_sha256: str | None = None,
    content_prefix16: str | None = None,
    name_norm: str | None = None,
    size_bytes: int | None = None,
) -> str:
    from .import_dedupe import ensure_artifact_dedupe_columns, normalize_filename

    ensure_artifact_dedupe_columns(conn)
    aid = "ART-" + hashlib.sha1(storage_rel.encode("utf-8")).hexdigest()[:12]
    exists = conn.execute("SELECT artifact_id FROM artifact WHERE artifact_id=?", (aid,)).fetchone()
    if exists:
        return aid
    clash = conn.execute(
        "SELECT artifact_id FROM artifact WHERE storage_path=?", (storage_rel,)
    ).fetchone()
    if clash:
        return clash["artifact_id"]
    sz = size_bytes if size_bytes is not None else (file_path.stat().st_size if file_path.exists() else None)
    nn = name_norm or normalize_filename(file_path.name)
    conn.execute(
        """INSERT INTO artifact(artifact_id, program_id, storage_path, file_name, mime,
           size_bytes, evidence_code, title, year_term, parse_status,
           content_sha256, content_prefix16, name_norm)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            aid,
            program_id,
            storage_rel,
            file_path.name,
            file_path.suffix.lower(),
            sz,
            evidence,
            file_path.stem[:200],
            year_term or None,
            "pending",
            content_sha256,
            content_prefix16,
            nn,
        ),
    )
    return aid


def _link(conn, artifact_id: str, entity_type: str, entity_id: str, role: str) -> None:
    conn.execute(
        """INSERT OR IGNORE INTO artifact_link(artifact_id, entity_type, entity_id, role)
           VALUES (?,?,?,?)""",
        (artifact_id, entity_type, entity_id, role),
    )


def _ingest_file(
    conn,
    src: Path,
    target: Path,
    *,
    root: Path,
    course_id: str,
    program_id: str,
    year_term: str,
    mode: Mode,
    batch_hashes: set[str],
    force_duplicates: bool,
    stats: dict[str, Any],
    default_role: str | None = None,
) -> str | None:
    """复制并入库单个文件；命中防重复规则则跳过，返回 artifact_id 或 None。"""
    from .import_dedupe import check_duplicate

    target.parent.mkdir(parents=True, exist_ok=True)
    if mode == "supplement" and target.exists():
        stats.setdefault("skipped_path_exists", 0)
        stats["skipped_path_exists"] = int(stats.get("skipped_path_exists") or 0) + 1
        return None

    dup = check_duplicate(
        conn,
        course_id=course_id,
        file_path=src,
        batch_hashes=batch_hashes,
        force=force_duplicates,
    )
    if dup["action"] == "skip":
        stats.setdefault("skipped_duplicates", [])
        stats["skipped_duplicates"].append(
            {
                "file": src.name,
                "kind": dup.get("kind"),
                "reason": dup.get("reason"),
                "match_file": dup.get("match_file"),
            }
        )
        return None
    if dup.get("warn") and dup.get("reason"):
        stats.setdefault("dedupe_warnings", [])
        stats["dedupe_warnings"].append(dup["reason"])

    shutil.copy2(src, target)
    storage_rel = str(target.relative_to(PACKAGE_STORE)).replace("\\", "/")
    try:
        rel_in = str(src.relative_to(root)).replace("\\", "/")
    except ValueError:
        rel_in = src.name
    evidence, role = _guess_evidence(rel_in, src.name)
    if default_role:
        role = default_role
    bind_clause = None
    m = re.search(r"standards[/\\](4\.\d+(?:\.\d+)*)", rel_in)
    if m:
        bind_clause = m.group(1)
        role = "standard_evidence"
        evidence = "E-4.1"
    aid = _add_artifact(
        conn,
        target,
        storage_rel,
        program_id,
        evidence,
        year_term,
        content_sha256=dup.get("content_sha256"),
        content_prefix16=dup.get("content_prefix16"),
        name_norm=dup.get("name_norm"),
        size_bytes=dup.get("size_bytes"),
    )
    if dup.get("content_sha256"):
        batch_hashes.add(dup["content_sha256"])
    stats["artifacts"] = int(stats.get("artifacts") or 0) + 1
    _link(conn, aid, "course", course_id, role)
    return aid


def _guess_evidence(rel: str, name: str) -> tuple[str, str]:
    rel_n = rel.replace("\\", "/")
    if "大纲" in name:
        return "E-4.1", "syllabus"
    if "评分" in name:
        return "E-ASSIGN", "score_sheet"
    if "安全" in name:
        return "E-SAFETY", "safety"
    if any(k in name for k in ("指导", "手册", "实验")):
        return "E-LAB-GUIDE", "lab_guide"
    if "07_assignments" in rel_n or "报告" in name:
        return "E-ASSIGN", "report"
    if "06_resources" in rel_n:
        return "E-LAB-GUIDE", "resource_doc"
    if rel_n.startswith("standards/"):
        return "E-4.1", "standard_evidence"
    if Path(name).suffix.lower() in {".pdf", ".docx", ".doc"}:
        return "E-LAB-GUIDE", "other"
    return "E-LAB-GUIDE", "other"


def _import_tree(
    conn,
    root: Path,
    course_id: str,
    program_id: str,
    year_term: str,
    store_root: Path,
    mode: Mode,
    force_duplicates: bool = False,
    batch_hashes: set[str] | None = None,
) -> dict[str, Any]:
    """将一个课程根（或 years 分册）写入图谱。"""
    stats: dict[str, Any] = {
        "experiments": 0,
        "artifacts": 0,
        "student_works": 0,
        "resources": 0,
        "relations": 0,
        "skipped_duplicates": [],
        "dedupe_warnings": [],
    }
    batch_hashes = batch_hashes if batch_hashes is not None else set()
    dest = store_root / course_id / (year_term or "_default")
    dest.mkdir(parents=True, exist_ok=True)
    experiments: list[dict] = []

    exp_dir = root / "04_experiments"
    if exp_dir.is_dir():
        subdirs = sorted([p for p in exp_dir.iterdir() if p.is_dir()])
        files_at_root = [p for p in exp_dir.iterdir() if p.is_file() and not _is_skip_file(p.name)]
        seq = 0
        for folder in subdirs:
            seq += 1
            exp_name = folder.name
            exp_id = "EXP-" + hashlib.sha1(
                f"{course_id}|{folder.name}|{year_term}".encode()
            ).hexdigest()[:10]
            existing = conn.execute(
                "SELECT experiment_id FROM experiment WHERE experiment_id=?", (exp_id,)
            ).fetchone()
            if not existing:
                by_name = conn.execute(
                    "SELECT experiment_id FROM experiment WHERE course_id=? AND name=?",
                    (course_id, exp_name),
                ).fetchone()
                if by_name and mode == "supplement":
                    exp_id = by_name["experiment_id"]
                else:
                    conn.execute(
                        """INSERT INTO experiment(experiment_id, course_id, code, name, seq, hours,
                           difficulty, safety_required, needs_tools, description, source_file_hint)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            exp_id,
                            course_id,
                            f"E{seq:02d}",
                            exp_name,
                            seq,
                            None,
                            "基础",
                            0,
                            1,
                            None,
                            folder.name,
                        ),
                    )
                    stats["experiments"] += 1
            experiments.append({"experiment_id": exp_id, "name": exp_name})

            for f in sorted(folder.rglob("*")):
                if not f.is_file() or _is_skip_file(f.name):
                    continue
                rel_in = f.relative_to(root)
                target = dest / rel_in
                aid = _ingest_file(
                    conn,
                    f,
                    target,
                    root=root,
                    course_id=course_id,
                    program_id=program_id,
                    year_term=year_term,
                    mode=mode,
                    batch_hashes=batch_hashes,
                    force_duplicates=force_duplicates,
                    stats=stats,
                )
                if aid:
                    _link(conn, aid, "experiment", exp_id, "lab_file")

        for f in files_at_root:
            seq += 1
            exp_name = f.stem
            exp_id = "EXP-" + hashlib.sha1(
                f"{course_id}|{f.name}|{year_term}".encode()
            ).hexdigest()[:10]
            if not conn.execute("SELECT 1 FROM experiment WHERE experiment_id=?", (exp_id,)).fetchone():
                conn.execute(
                    """INSERT INTO experiment(experiment_id, course_id, code, name, seq,
                       safety_required, needs_tools, source_file_hint)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (exp_id, course_id, f"E{seq:02d}", exp_name, seq, 0, 1, f.name),
                )
                stats["experiments"] += 1
            experiments.append({"experiment_id": exp_id, "name": exp_name})
            target = dest / "04_experiments" / f.name
            aid = _ingest_file(
                conn,
                f,
                target,
                root=root,
                course_id=course_id,
                program_id=program_id,
                year_term=year_term,
                mode=mode,
                batch_hashes=batch_hashes,
                force_duplicates=force_duplicates,
                stats=stats,
            )
            if aid:
                _link(conn, aid, "experiment", exp_id, "lab_file")

    for exp in experiments:
        for clause in ("4.3.4", "4.3.5", "4.4.4"):
            ind = conn.execute(
                "SELECT indicator_id FROM indicator WHERE indicator_id LIKE ?",
                (f"IND-{clause.replace('.', '')}-%",),
            ).fetchone()
            if not ind:
                continue
            rel_id = "REL-" + hashlib.sha1(
                f"sup|{exp['experiment_id']}|{ind['indicator_id']}".encode()
            ).hexdigest()[:12]
            conn.execute(
                """INSERT OR IGNORE INTO support_relation
                   (relation_id, program_id, from_type, from_id, to_type, to_id,
                    relation_type, strength, rationale, bind_clause, source, status)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rel_id,
                    program_id,
                    "experiment",
                    exp["experiment_id"],
                    "indicator",
                    ind["indicator_id"],
                    "EXP_SUPPORTS_INDICATOR",
                    "primary" if clause == "4.4.4" else "secondary",
                    "ZIP 导入默认关联（可经 links.json 细化）",
                    clause,
                    "zip_import",
                    "active",
                ),
            )
            stats["relations"] += 1

    # standards/ 下文件名与实验名匹配时，补条款映射
    std_root = root / "standards"
    if std_root.is_dir() and experiments:
        for clause_dir in sorted(p for p in std_root.iterdir() if p.is_dir()):
            clause = clause_dir.name
            if not re.match(r"^4\.\d+(?:\.\d+)*$", clause):
                continue
            ind = conn.execute(
                "SELECT indicator_id FROM indicator WHERE indicator_id LIKE ?",
                (f"IND-{clause.replace('.', '')}-%",),
            ).fetchone()
            if not ind:
                continue
            for f in clause_dir.iterdir():
                if not f.is_file():
                    continue
                for exp in experiments:
                    if exp["name"] and (exp["name"] in f.stem or f.stem in exp["name"]):
                        rel_id = "REL-" + hashlib.sha1(
                            f"supstd|{exp['experiment_id']}|{ind['indicator_id']}|{f.name}".encode()
                        ).hexdigest()[:12]
                        conn.execute(
                            """INSERT OR IGNORE INTO support_relation
                               (relation_id, program_id, from_type, from_id, to_type, to_id,
                                relation_type, strength, rationale, bind_clause, source, status)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (
                                rel_id,
                                program_id,
                                "experiment",
                                exp["experiment_id"],
                                "indicator",
                                ind["indicator_id"],
                                "EXP_SUPPORTS_INDICATOR",
                                "primary",
                                f"ZIP standards/{clause} 材料映射",
                                clause,
                                "zip_import",
                                "active",
                            ),
                        )
                        stats["relations"] += 1
                        break

    scan_roots = [
        ("01_outcomes", "outcome_doc"),
        ("02_skills", "skill_doc"),
        ("03_course", None),
        ("05_knowledge", "knowledge_doc"),
        ("06_resources", None),
        ("07_assignments", None),
        ("standards", None),
    ]
    for dirname, default_role in scan_roots:
        d = root / dirname
        if not d.is_dir():
            continue
        for f in sorted(d.rglob("*")):
            if not f.is_file() or _is_skip_file(f.name):
                continue
            rel_in = f.relative_to(root)
            target = dest / rel_in
            aid = _ingest_file(
                conn,
                f,
                target,
                root=root,
                course_id=course_id,
                program_id=program_id,
                year_term=year_term,
                mode=mode,
                batch_hashes=batch_hashes,
                force_duplicates=force_duplicates,
                stats=stats,
                default_role=default_role,
            )
            if not aid:
                continue
            rel_s = str(rel_in).replace("\\", "/")
            evidence, role = _guess_evidence(rel_s, f.name)
            if default_role:
                role = default_role
            bind_clause = None
            m = re.search(r"standards[/\\](4\.\d+(?:\.\d+)*)", rel_s)
            if m:
                bind_clause = m.group(1)
                role = "standard_evidence"
            if bind_clause:
                _link(conn, aid, "clause", bind_clause, "evidence")

            if dirname == "03_course" and role == "syllabus":
                conn.execute("UPDATE course SET has_syllabus=1 WHERE course_id=?", (course_id,))
            if dirname == "03_course" and role == "score_sheet":
                sid = "ASM-" + hashlib.sha1(f"{course_id}|score".encode()).hexdigest()[:10]
                conn.execute(
                    """INSERT OR IGNORE INTO assessment_scheme
                       (scheme_id, course_id, name, method, data_available)
                       VALUES (?,?,?,?,1)""",
                    (sid, course_id, "评分/过程考核", "ZIP 导入评分类材料"),
                )
            if dirname == "06_resources":
                matched = False
                for kw, rtype, clauses in RESOURCE_KEYWORDS:
                    if kw in f.name or kw in f.stem:
                        rid = "RES-" + hashlib.sha1(f"{course_id}|{kw}".encode()).hexdigest()[:10]
                        if not conn.execute(
                            "SELECT 1 FROM resource WHERE resource_id=?", (rid,)
                        ).fetchone():
                            conn.execute(
                                """INSERT INTO resource(resource_id, program_id, course_id, name,
                                   resource_type, safety_doc, bind_clauses, notes)
                                   VALUES (?,?,?,?,?,?,?,?)""",
                                (
                                    rid,
                                    program_id,
                                    course_id,
                                    kw,
                                    rtype,
                                    1 if "安全" in f.name else 0,
                                    json.dumps(clauses.split(","), ensure_ascii=False),
                                    "ZIP 资源目录关键词",
                                ),
                            )
                            stats["resources"] += 1
                        matched = True
                        break
                if not matched:
                    # 06_resources 内文件一律建资源实体（设备/安全须知等）
                    rtype = "safety" if ("安全" in f.name or "安全" in f.stem) else "facility"
                    clauses = "4.6.1,4.7.1" if rtype == "safety" else "4.6.1"
                    rid = "RES-" + hashlib.sha1(f"{course_id}|{f.stem}".encode()).hexdigest()[:10]
                    if not conn.execute(
                        "SELECT 1 FROM resource WHERE resource_id=?", (rid,)
                    ).fetchone():
                        conn.execute(
                            """INSERT INTO resource(resource_id, program_id, course_id, name,
                               resource_type, safety_doc, bind_clauses, notes)
                               VALUES (?,?,?,?,?,?,?,?)""",
                            (
                                rid,
                                program_id,
                                course_id,
                                f.stem[:120],
                                rtype,
                                1 if rtype == "safety" else 0,
                                json.dumps(clauses.split(","), ensure_ascii=False),
                                "ZIP 06_resources 目录",
                            ),
                        )
                        stats["resources"] += 1
            if dirname == "07_assignments":
                storage_rel = str(target.relative_to(PACKAGE_STORE)).replace("\\", "/")
                work_id = "WRK-" + hashlib.sha1(storage_rel.encode()).hexdigest()[:10]
                if not conn.execute(
                    "SELECT 1 FROM student_work WHERE work_id=?", (work_id,)
                ).fetchone():
                    exp_id = None
                    for exp in experiments:
                        if exp["name"] and exp["name"] in f.stem:
                            exp_id = exp["experiment_id"]
                            break
                    conn.execute(
                        """INSERT INTO student_work(work_id, course_id, experiment_id, work_type,
                           title, student_label, term, bind_clauses)
                           VALUES (?,?,?,?,?,?,?,?)""",
                        (
                            work_id,
                            course_id,
                            exp_id,
                            "report",
                            f.stem[:180],
                            "stu_anon",
                            year_term or None,
                            json.dumps(["4.1.3", "4.7.1"], ensure_ascii=False),
                        ),
                    )
                    stats["student_works"] += 1
                _link(conn, aid, "student_work", work_id, "report")

            if dirname == "05_knowledge":
                kid = "KP-" + hashlib.sha1(f"{course_id}|{f.stem}".encode()).hexdigest()[:10]
                if not conn.execute("SELECT 1 FROM knowledge_point WHERE kp_id=?", (kid,)).fetchone():
                    conn.execute(
                        """INSERT INTO knowledge_point
                           (kp_id, program_id, course_id, name, description, related_clause)
                           VALUES (?,?,?,?,?,?)""",
                        (kid, program_id, course_id, f.stem[:120], None, "4.3.1"),
                    )

            if dirname == "02_skills":
                sk = "SK-" + hashlib.sha1(f"{course_id}|{f.stem}".encode()).hexdigest()[:10]
                if not conn.execute("SELECT 1 FROM skill WHERE skill_id=?", (sk,)).fetchone():
                    conn.execute(
                        """INSERT INTO skill(skill_id, program_id, code, name, category, description)
                           VALUES (?,?,?,?,?,?)""",
                        (sk, program_id, None, f.stem[:80], "imported", "ZIP 02_skills"),
                    )

    links_path = root / "links.json"
    if links_path.is_file():
        try:
            payload = json.loads(links_path.read_text(encoding="utf-8"))
            for link in payload.get("links") or []:
                stats["relations"] += _apply_link(
                    conn, course_id, program_id, experiments, link, year_term
                )
        except json.JSONDecodeError:
            pass

    if experiments:
        for clause in ("4.3.4", "4.3.5"):
            ind = conn.execute(
                "SELECT indicator_id FROM indicator WHERE indicator_id LIKE ?",
                (f"IND-{clause.replace('.', '')}-%",),
            ).fetchone()
            if not ind:
                continue
            rel_id = "REL-" + hashlib.sha1(
                f"csup|{course_id}|{ind['indicator_id']}".encode()
            ).hexdigest()[:12]
            conn.execute(
                """INSERT OR IGNORE INTO support_relation
                   (relation_id, program_id, from_type, from_id, to_type, to_id,
                    relation_type, strength, rationale, bind_clause, source, status)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rel_id,
                    program_id,
                    "course",
                    course_id,
                    "indicator",
                    ind["indicator_id"],
                    "COURSE_SUPPORTS_INDICATOR",
                    "secondary",
                    "ZIP 导入：含实验项目",
                    clause,
                    "zip_import",
                    "active",
                ),
            )
            stats["relations"] += 1

    return stats


def _apply_link(
    conn,
    course_id: str,
    program_id: str,
    experiments: list[dict],
    link: dict,
    year_term: str,
) -> int:
    from_type = link.get("from_type")
    from_key = link.get("from_key") or link.get("from_id")
    to_type = link.get("to_type")
    to_key = link.get("to_key") or link.get("to_id")
    bind = link.get("bind_clause")
    strength = link.get("strength") or "secondary"
    if not (from_type and from_key and to_type and to_key):
        return 0

    def resolve(etype: str, key: str) -> str | None:
        if etype == "experiment":
            for e in experiments:
                if e["name"] == key or e["experiment_id"] == key:
                    return e["experiment_id"]
            row = conn.execute(
                "SELECT experiment_id FROM experiment WHERE course_id=? AND (name=? OR code=?)",
                (course_id, key, key),
            ).fetchone()
            return row["experiment_id"] if row else None
        if etype == "course":
            return course_id
        if etype in {"outcome", "indicator"}:
            if key.startswith("4."):
                row = conn.execute(
                    "SELECT indicator_id FROM indicator WHERE indicator_id LIKE ?",
                    (f"IND-{key.replace('.', '')}-%",),
                ).fetchone()
                return row["indicator_id"] if row else None
            row = conn.execute(
                "SELECT indicator_id FROM indicator WHERE code=? OR indicator_id=?",
                (key, key),
            ).fetchone()
            return row["indicator_id"] if row else None
        if etype == "clause":
            return key
        return key

    out_to_type = "indicator" if to_type == "outcome" else to_type
    fid = resolve(from_type, from_key)
    tid = resolve(out_to_type if to_type == "outcome" else to_type, to_key)
    if not fid or not tid:
        return 0
    rtype = link.get("relation_type") or "EXP_SUPPORTS_INDICATOR"
    if from_type == "experiment" and to_type in {"outcome", "indicator"}:
        rtype = "EXP_SUPPORTS_INDICATOR"
    out_from = from_type if from_type != "outcome" else "course"
    rel_id = "REL-" + hashlib.sha1(
        f"{out_from}|{fid}|{out_to_type}|{tid}|{year_term}".encode()
    ).hexdigest()[:12]
    conn.execute(
        """INSERT OR IGNORE INTO support_relation
           (relation_id, program_id, from_type, from_id, to_type, to_id,
            relation_type, strength, rationale, bind_clause, source, status)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            rel_id,
            program_id,
            out_from,
            fid,
            out_to_type,
            tid,
            rtype,
            strength,
            link.get("rationale") or "links.json",
            bind,
            "zip_import",
            "active",
        ),
    )
    return 1


def import_course_zip(
    zip_path: Path | str,
    mode: Mode = "create",
    db_path: Path | str | None = None,
    use_ai_lint: bool = True,
    course_id_override: str | None = None,
    course_name_override: str | None = None,
    year_term_override: str | None = None,
    force_duplicates: bool = False,
    teacher_ids: list[str] | None = None,
) -> dict[str, Any]:
    """
    导入课程 ZIP。
    - create: 新课；已存在则报错（仍返回 lint）
    - replace: 删除后整包重写
    - supplement: 保留实体，增量文件
    结构不规范只警告，不阻断（create 时 course_id 冲突除外）。
    网页可传 course_name / year_term / course_id 覆盖 meta.json。
    teacher_ids: 入库成功后绑定到 course_member（任课教师，可布置作业）。
    """
    zip_path = Path(zip_path)
    if zip_path.suffix.lower() != ".zip":
        return {"ok": False, "error": "仅支持 ZIP 文件", "blocked": True}
    if not zipfile.is_zipfile(zip_path):
        return {"ok": False, "error": "文件不是有效 ZIP", "blocked": True}

    db = Path(db_path) if db_path else DEFAULT_DB
    if not db.exists():
        from .lab_import import init_graph_db

        init_graph_db(db)

    with tempfile.TemporaryDirectory(prefix="course_zip_") as tmp:
        extracted = Path(tmp) / "out"
        with zipfile.ZipFile(zip_path, "r") as zf:
            _safe_extract(zf, extracted)
        root = find_package_root(extracted)
        meta = load_meta(root)
        if course_id_override:
            meta["course_id"] = course_id_override
        elif mode == "create" and course_name_override:
            # 新建时用课名生成稳定 id，避免一直撞上模板里的 CRS-template-new
            meta["course_id"] = (
                "CRS-" + hashlib.sha1(course_name_override.encode("utf-8")).hexdigest()[:10]
            )
        if course_name_override:
            meta["name"] = course_name_override
            meta.pop("_meta_missing", None)
        if year_term_override:
            meta["year_term"] = year_term_override
        if mode in {"replace", "supplement"} and not (course_id_override or meta.get("course_id")):
            return {
                "ok": False,
                "blocked": True,
                "error": "补充/重新导入请选择目标课程（course_id）",
            }

        from .zip_classify_agent import classify_package, materialize_classified_tree
        from .gap_checklist import build_gap_checklist

        classify_report = classify_package(root, use_ai=use_ai_lint)
        gap = build_gap_checklist(classify_report)
        normalized = Path(tmp) / "normalized"
        root = materialize_classified_tree(root, classify_report, normalized)
        # 写回 meta（网页覆盖优先）
        meta_out = dict(meta)
        meta_out.pop("_meta_missing", None)
        (root / "meta.json").write_text(
            json.dumps(meta_out, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        structure = lint_package_structure(root, meta)
        # 用人话缺口清单替换难懂的空目录备注
        structure["notes"] = list(gap.get("plain_tips") or [])
        structure["gap_checklist"] = gap
        structure["classify_summary"] = classify_report.get("summary")
        # 过滤「空目录（允许）：01_xxx」这类术语
        structure["warnings"] = [
            w
            for w in (structure.get("warnings") or [])
            if "空目录" not in w and "01_outcomes" not in w and "02_skills" not in w
            and "05_knowledge" not in w and "links.json" not in w
            and "缺少能力链目录" not in w
            and "standards/ 缺少" not in w
        ]
        rejected = classify_report.get("rejected") or []
        for it in rejected:
            structure["warnings"].append(
                f"拒绝入库（充数/无法归类）：{Path(str(it.get('path'))).name} — {it.get('reject_reason')}"
            )
        for m in gap.get("missing_materials") or []:
            if m.get("level") == "建议补":
                structure["notes"].append(
                    f"【建议补】{m['material']}（关联 {m['standard']}）→ {m['action']}"
                )

        ai = {
            "skipped": False,
            "summary": classify_report.get("message"),
            "risk_level": "高" if rejected else ("中" if gap.get("missing_materials") else "低"),
            "reminders": [
                f"✓ 入库 {Path(it['path']).name} → {it['slot']}"
                + (f" / {it['clause_id']}" if it.get("clause_id") else "")
                for it in (classify_report.get("accepted") or [])[:20]
            ]
            + [
                f"✗ 拒绝 {Path(it['path']).name}：{it.get('reject_reason')}"
                for it in rejected[:20]
            ],
            "classification": classify_report,
            "rejected": rejected,
            "gap_checklist": gap,
        }

        course_id = str(meta.get("course_id") or "").strip()
        if not course_id:
            course_id = "CRS-" + hashlib.sha1(zip_path.name.encode()).hexdigest()[:10]
            meta["course_id"] = course_id

        program_id = str(meta.get("program_id") or PROGRAM_ID).strip() or PROGRAM_ID
        year_term = str(meta.get("year_term") or "").strip()
        name = str(meta.get("name") or course_id).strip()
        if not name:
            return {
                "ok": False,
                "blocked": True,
                "error": "请填写课程名称（网页表单或 meta.json 的 name）",
                "structure_lint": structure,
                "ai_lint": ai,
            }

        conn = connect(db)
        try:
            _ensure_program(conn, program_id)
            exists = conn.execute(
                "SELECT course_id, name FROM course WHERE course_id=?", (course_id,)
            ).fetchone()

            if mode in {"replace", "supplement"} and exists:
                # 补充/覆盖一律保留库内课名，避免 ZIP meta（如「…·混杂包」）改名已有课
                name = exists["name"]
                if course_name_override and course_name_override != exists["name"]:
                    structure.setdefault("warnings", []).append(
                        f"已忽略 ZIP/表单课名「{course_name_override}」，保留库内课名「{exists['name']}」"
                    )

            if mode == "create" and exists:
                return {
                    "ok": False,
                    "blocked": True,
                    "error": (
                        f"「{exists['name']}」已经在库中（{course_id}）。"
                        "若要加材料：改模式为「补充材料」并选择该课；"
                        "若要整课重导：选「全部重新导入」；"
                        "若要再建一门新课：请换一个课程名称。"
                    ),
                    "structure_lint": structure,
                    "ai_lint": ai,
                    "gap_checklist": gap,
                    "course_id": course_id,
                    "hint": "not_written",
                }

            # 导入前快照（补充/覆盖时才有对照意义）
            pre_snap = None
            if exists and mode in {"replace", "supplement"}:
                try:
                    from .analyze_history import capture_course_snapshot

                    conn.commit()  # 确保只读分析看到一致状态
                    pre_snap = capture_course_snapshot(
                        course_id,
                        db_path=db,
                        trigger=f"pre_{mode}",
                    )
                except Exception:
                    pre_snap = None

            if mode == "replace" and exists:
                _delete_course_graph(conn, course_id)
                exists = None

            if not exists:
                conn.execute(
                    """INSERT INTO course(course_id, program_id, course_code, name, course_type,
                       credits, semester, source_dir, has_syllabus, notes)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        course_id,
                        program_id,
                        meta.get("course_code") or None,
                        name,
                        meta.get("course_type") or "lab",
                        meta.get("credits"),
                        year_term or None,
                        str(PACKAGE_STORE / course_id),
                        0,
                        "ZIP 入库；空目录与不规范内容允许存在",
                    ),
                )
            else:
                conn.execute(
                    """UPDATE course SET name=?, semester=COALESCE(?, semester),
                       source_dir=? WHERE course_id=?""",
                    (name, year_term or None, str(PACKAGE_STORE / course_id), course_id),
                )

            PACKAGE_STORE.mkdir(parents=True, exist_ok=True)
            totals = {
                "experiments": 0,
                "artifacts": 0,
                "student_works": 0,
                "resources": 0,
                "relations": 0,
            }
            skipped_all: list[dict] = []
            dedupe_warns: list[str] = []
            batch_hashes: set[str] = set()

            s = _import_tree(
                conn,
                root,
                course_id,
                program_id,
                year_term,
                PACKAGE_STORE,
                mode,
                force_duplicates=force_duplicates,
                batch_hashes=batch_hashes,
            )
            for k, v in s.items():
                if k == "skipped_duplicates":
                    skipped_all.extend(v or [])
                elif k == "dedupe_warnings":
                    dedupe_warns.extend(v or [])
                elif isinstance(v, int):
                    totals[k] = totals.get(k, 0) + v

            years_dir = root / "years"
            if years_dir.is_dir():
                for ydir in sorted(p for p in years_dir.iterdir() if p.is_dir()):
                    s2 = _import_tree(
                        conn,
                        ydir,
                        course_id,
                        program_id,
                        ydir.name,
                        PACKAGE_STORE,
                        mode,
                        force_duplicates=force_duplicates,
                        batch_hashes=batch_hashes,
                    )
                    for k, v in s2.items():
                        if k == "skipped_duplicates":
                            skipped_all.extend(v or [])
                        elif k == "dedupe_warnings":
                            dedupe_warns.extend(v or [])
                        elif isinstance(v, int):
                            totals[k] = totals.get(k, 0) + v

            for oc in meta.get("outcomes") or []:
                clause = oc.get("clause_id")
                if not clause:
                    continue
                ind = conn.execute(
                    "SELECT indicator_id FROM indicator WHERE indicator_id LIKE ?",
                    (f"IND-{clause.replace('.', '')}-%",),
                ).fetchone()
                if not ind:
                    continue
                rel_id = "REL-" + hashlib.sha1(
                    f"meta|{course_id}|{ind['indicator_id']}".encode()
                ).hexdigest()[:12]
                conn.execute(
                    """INSERT OR IGNORE INTO support_relation
                       (relation_id, program_id, from_type, from_id, to_type, to_id,
                        relation_type, strength, rationale, bind_clause, source, status)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        rel_id,
                        program_id,
                        "course",
                        course_id,
                        "indicator",
                        ind["indicator_id"],
                        "COURSE_SUPPORTS_INDICATOR",
                        "primary",
                        f"meta.outcomes:{oc.get('key') or oc.get('title')}",
                        clause,
                        "zip_import",
                        "active",
                    ),
                )
                totals["relations"] += 1

            for w in dedupe_warns[:12]:
                structure.setdefault("warnings", []).append(w)
            for sk in skipped_all[:20]:
                structure.setdefault("warnings", []).append(
                    f"防重复跳过：{sk.get('file')} — {sk.get('reason')}"
                )

            conn.commit()

            teacher_bind = None
            try:
                from .accred_course_admin import ensure_teachers_on_course
                from .auth_db import ensure_auth_tables

                ensure_auth_tables(conn=conn)
                teacher_bind = ensure_teachers_on_course(
                    conn, course_id, teacher_ids, commit=True
                )
            except Exception as te:
                teacher_bind = {"ok": False, "error": str(te)}

            history = None
            try:
                from .analyze_history import snapshot_and_diff_after_import

                history = snapshot_and_diff_after_import(
                    course_id,
                    db_path=db,
                    mode=mode,
                    before=pre_snap if mode in {"replace", "supplement"} else None,
                    accepted=classify_report.get("accepted") or [],
                    rejected=classify_report.get("rejected") or [],
                )
            except Exception as hist_err:
                history = {"error": str(hist_err)}

            skip_n = len(skipped_all)
            bound_n = len((teacher_bind or {}).get("teachers") or [])
            return {
                "ok": True,
                "blocked": False,
                "mode": mode,
                "course_id": course_id,
                "name": name,
                "year_term": year_term,
                "program_id": program_id,
                "stats": totals,
                "skipped_duplicates": skipped_all,
                "dedupe_warnings": dedupe_warns,
                "structure_lint": structure,
                "ai_lint": ai,
                "classification": classify_report,
                "rejected": classify_report.get("rejected") or [],
                "gap_checklist": gap,
                "teacher_bind": teacher_bind,
                "history_diff": (history or {}).get("diff"),
                "history": {
                    "before_id": ((history or {}).get("before") or {}).get("snapshot_id"),
                    "after_id": ((history or {}).get("after") or {}).get("snapshot_id"),
                    "error": (history or {}).get("error"),
                },
                "message": (
                    "已入库可分类材料。"
                    + (
                        f" 另有 {len(classify_report.get('rejected') or [])} 个文件因无法归类/疑似充数被拒绝。"
                        if classify_report.get("rejected")
                        else ""
                    )
                    + (f" 防重复跳过 {skip_n} 个（相同/疑似微调改名）。" if skip_n else "")
                    + (
                        f" 已同步任课教师 {bound_n} 人（教师端可见本课诊断/可布置作业）。"
                        if bound_n
                        else ""
                    )
                    + " 材料不完整可后续补充；不作假。"
                    + (
                        " 材料影响快照已生成，请到「结果分析 → 补充材料影响」查看升降与文件×条款矩阵。"
                        if (history or {}).get("diff")
                        else ""
                    )
                ),
            }
        except Exception as e:
            conn.rollback()
            return {
                "ok": False,
                "blocked": True,
                "error": str(e),
                "structure_lint": structure,
                "ai_lint": ai,
                "course_id": course_id,
            }
        finally:
            conn.close()


def build_template_zip(out_path: Path | str | None = None) -> Path:
    from .zip_package import build_empty_template_tree

    out = (
        Path(out_path)
        if out_path
        else ROOT / "storage" / "templates" / "course_package_template.zip"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tpl_") as tmp:
        root = build_empty_template_tree(Path(tmp) / "course_package_template", "示例实验课程")
        # 全部 ASCII 路径，避免 Windows 资源管理器解压失败
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for f in root.rglob("*"):
                if f.is_file():
                    arc = (Path("course_package_template") / f.relative_to(root)).as_posix()
                    zf.write(f, arcname=arc)
    return out
