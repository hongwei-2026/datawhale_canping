"""补充入库防重复 / 防「改名微调刷分」的弹性规则。

策略（默认偏严，可 force 放开）：
1. 精确重复：同课已有相同 content_sha256 → 跳过
2. 疑似重复：同课 name_norm 相同且体积接近，或前缀哈希相同且体积接近 → 跳过
3. 同名实质更新：同名但内容与体积明显不同 → 允许入库，并提示人工核对

不做「永久封禁」：全部重新导入(replace)会清课重写；force_duplicates=True 可强制写入疑似重复。
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path
from typing import Any


def ensure_artifact_dedupe_columns(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(artifact)")}
    if "content_sha256" not in cols:
        conn.execute("ALTER TABLE artifact ADD COLUMN content_sha256 TEXT")
    if "content_prefix16" not in cols:
        conn.execute("ALTER TABLE artifact ADD COLUMN content_prefix16 TEXT")
    if "name_norm" not in cols:
        conn.execute("ALTER TABLE artifact ADD COLUMN name_norm TEXT")


def normalize_filename(name: str) -> str:
    """弹性文件名归一：去扩展名、副本/版本号/空白，便于抓「改名一点点」。"""
    stem = Path(name).stem.lower()
    stem = stem.replace("＿", "_").replace("－", "-")
    stem = re.sub(r"[\s\u3000]+", "", stem)
    # 常见副本/版本尾巴
    stem = re.sub(
        r"(副本|拷贝|copy|final|改|新版|旧版|v?\d+(\.\d+)*)+$",
        "",
        stem,
        flags=re.I,
    )
    stem = re.sub(r"[\(\)（）\[\]【】_\-]+$", "", stem)
    stem = re.sub(r"(?:_?-?\(?\d+\)?)+$", "", stem)
    return stem or Path(name).stem.lower()


def hash_file(path: Path) -> tuple[str, str, int]:
    """返回 (sha256, prefix16_of_first_64kib, size)."""
    data = path.read_bytes()
    size = len(data)
    full = hashlib.sha256(data).hexdigest()
    prefix = hashlib.sha256(data[:65536]).hexdigest()[:16]
    return full, prefix, size


def _course_artifacts(conn: sqlite3.Connection, course_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            """SELECT a.artifact_id, a.file_name, a.size_bytes, a.content_sha256,
                      a.content_prefix16, a.name_norm, a.storage_path
               FROM artifact a
               JOIN artifact_link al ON al.artifact_id = a.artifact_id
               WHERE al.entity_type='course' AND al.entity_id=?""",
            (course_id,),
        ).fetchall()
    )


def check_duplicate(
    conn: sqlite3.Connection,
    *,
    course_id: str,
    file_path: Path,
    batch_hashes: set[str] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """
    返回 {action: allow|skip, reason, kind, ...}
    kind: exact | near_name | near_prefix | batch_exact | none
    """
    ensure_artifact_dedupe_columns(conn)
    full, prefix, size = hash_file(file_path)
    name_norm = normalize_filename(file_path.name)
    batch_hashes = batch_hashes if batch_hashes is not None else set()

    if full in batch_hashes:
        return {
            "action": "skip",
            "kind": "batch_exact",
            "reason": f"本包内已有相同内容文件，跳过：{file_path.name}",
            "content_sha256": full,
            "content_prefix16": prefix,
            "name_norm": name_norm,
            "size_bytes": size,
        }

    existing = _course_artifacts(conn, course_id)
    for row in existing:
        if row["content_sha256"] and row["content_sha256"] == full:
            return {
                "action": "skip",
                "kind": "exact",
                "reason": (
                    f"精确重复：与已入库《{row['file_name']}》内容完全相同（sha256），"
                    f"不重复计分"
                ),
                "match_file": row["file_name"],
                "content_sha256": full,
                "content_prefix16": prefix,
                "name_norm": name_norm,
                "size_bytes": size,
            }

    if force:
        return {
            "action": "allow",
            "kind": "forced",
            "reason": "已勾选强制导入，跳过疑似重复拦截",
            "content_sha256": full,
            "content_prefix16": prefix,
            "name_norm": name_norm,
            "size_bytes": size,
            "warn": True,
        }

    for row in existing:
        old_size = int(row["size_bytes"] or 0)
        size_ratio = (
            abs(size - old_size) / max(size, old_size, 1) if (size or old_size) else 0.0
        )
        old_norm = row["name_norm"] or normalize_filename(row["file_name"] or "")
        # 改名一点点 + 体积接近
        if old_norm and old_norm == name_norm and size_ratio <= 0.08:
            return {
                "action": "skip",
                "kind": "near_name",
                "reason": (
                    f"疑似重复：与《{row['file_name']}》归一文件名相同且体积接近"
                    f"（Δ{size_ratio:.0%}）。若确为大幅改版，请勾选「强制导入疑似重复」"
                    "或使用「全部重新导入」。"
                ),
                "match_file": row["file_name"],
                "content_sha256": full,
                "content_prefix16": prefix,
                "name_norm": name_norm,
                "size_bytes": size,
            }
        # 前缀哈希相同 + 体积接近：微调后半段 / 改扩展名
        if (
            row["content_prefix16"]
            and row["content_prefix16"] == prefix
            and size_ratio <= 0.12
        ):
            return {
                "action": "skip",
                "kind": "near_prefix",
                "reason": (
                    f"疑似微调重复：与《{row['file_name']}》正文前缀高度相似且体积接近。"
                    "防止「改几个字再导一遍」刷分。"
                ),
                "match_file": row["file_name"],
                "content_sha256": full,
                "content_prefix16": prefix,
                "name_norm": name_norm,
                "size_bytes": size,
            }
        # 同名但内容明显不同 → 允许，提示更新
        if old_norm and old_norm == name_norm and size_ratio > 0.2:
            return {
                "action": "allow",
                "kind": "name_update",
                "reason": (
                    f"同名实质更新：与《{row['file_name']}》归一名相同但内容体积差"
                    f"{size_ratio:.0%}，允许入库；请人工确认是否需清理旧版。"
                ),
                "match_file": row["file_name"],
                "content_sha256": full,
                "content_prefix16": prefix,
                "name_norm": name_norm,
                "size_bytes": size,
                "warn": True,
            }

    return {
        "action": "allow",
        "kind": "none",
        "reason": "",
        "content_sha256": full,
        "content_prefix16": prefix,
        "name_norm": name_norm,
        "size_bytes": size,
    }
