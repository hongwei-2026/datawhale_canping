# -*- coding: utf-8 -*-
"""材料文件类型：不是同一套糊弄流水线。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

KIND_POLICY: list[dict[str, str]] = [
    {
        "kind": "pdf",
        "label": "PDF",
        "extract": "抽前若干页文本（默认不做全文 OCR）",
        "if_empty": "抽不出正文仍可入库，终审须打开原件核对",
        "if_missing": "允许缺失；相关条款难进 E2，达成指数会偏低",
    },
    {
        "kind": "word",
        "label": "Word",
        "extract": "抽段落正文（.docx；.doc 尽量转文本）",
        "if_empty": "抽不出正文仍可入库，请下载原文件核对",
        "if_missing": "允许缺失；大纲/指导书缺口会拉低 4.7.1 / 4.4.4",
    },
    {
        "kind": "excel",
        "label": "Excel",
        "extract": "抽表头与抽样单元格，不当成图片识别",
        "if_empty": "空表可入库，但几乎不贡献条款分",
        "if_missing": "允许缺失；成绩/设备清单缺口会停在 E0/E1",
    },
    {
        "kind": "image",
        "label": "图片",
        "extract": "识图或文件名启发（非像素级认证结论）",
        "if_empty": "未配置视觉 Key 时仍可入库，终审必须看原图",
        "if_missing": "允许缺失；装置/波形照片不是硬门槛",
    },
    {
        "kind": "text",
        "label": "文本 / Markdown",
        "extract": "按 UTF-8 直接读正文",
        "if_empty": "空文件建议拒绝，除非人工写明用途",
        "if_missing": "允许缺失",
    },
    {
        "kind": "other",
        "label": "其它 / 二进制",
        "extract": "不抽正文，只看路径与文件名",
        "if_empty": "须人工打开判断是否与实验教学相关",
        "if_missing": "允许缺失；无关类型建议拒绝",
    },
]

_KIND_BY_SUFFIX: dict[str, str] = {
    ".pdf": "pdf",
    ".doc": "word",
    ".docx": "word",
    ".xls": "excel",
    ".xlsx": "excel",
    ".csv": "excel",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".gif": "image",
    ".webp": "image",
    ".bmp": "image",
    ".txt": "text",
    ".md": "text",
    ".json": "text",
    ".log": "text",
    ".v": "text",
    ".sv": "text",
    ".py": "text",
    ".c": "text",
    ".h": "text",
}

_POLICY_INDEX = {p["kind"]: p for p in KIND_POLICY}


def classify_file_kind(path: str | Path | None, suffix: str | None = None) -> dict[str, Any]:
    suf = (suffix or Path(str(path or "")).suffix or "").lower()
    kind = _KIND_BY_SUFFIX.get(suf, "other")
    pol = _POLICY_INDEX[kind]
    return {
        "file_kind": kind,
        "kind_label": pol["label"],
        "kind_extract": pol["extract"],
        "kind_if_empty": pol["if_empty"],
        "suffix": suf,
    }


def summarize_kinds(files: list[dict[str, Any]]) -> dict[str, Any]:
    counts: dict[str, int] = {p["kind"]: 0 for p in KIND_POLICY}
    for f in files:
        k = str(f.get("file_kind") or "other")
        if k not in counts:
            k = "other"
        counts[k] += 1
    rows = []
    for p in KIND_POLICY:
        rows.append({**p, "count": counts.get(p["kind"], 0)})
    return {
        "policy": KIND_POLICY,
        "rows": rows,
        "headline": "不同类型材料走不同抽取路径，不是同一套糊弄流水线。缺某一类可以入库，但对应条款分数会低。",
    }
