# -*- coding: utf-8 -*-
"""通用实验报告模板：Markdown 源 → Word(.docx) 供学生下载填写。"""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt

from .db import ROOT

TEMPLATE_MD = ROOT / "docs" / "templates" / "通用实验报告模板.md"
# 兼容仓库外原始路径
FALLBACK_MD = ROOT.parent / "通用实验报告模板.md"


def load_template_markdown() -> str:
    for p in (TEMPLATE_MD, FALLBACK_MD):
        if p.is_file():
            return p.read_text(encoding="utf-8")
    raise FileNotFoundError("找不到通用实验报告模板.md")


def _set_run_font(run, *, size_pt: float = 12, bold: bool = False, name: str = "宋体") -> None:
    run.bold = bold
    run.font.size = Pt(size_pt)
    run.font.name = name
    r = run._element
    rPr = r.get_or_add_rPr()
    rFonts = rPr.get_or_add_rFonts()
    rFonts.set(qn("w:eastAsia"), name)


def _add_mixed_runs(paragraph, text: str, *, size_pt: float = 12) -> None:
    """支持行内 **加粗**。"""
    parts = re.split(r"(\*\*[^*]+\*\*)", text)
    for part in parts:
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            run = paragraph.add_run(part[2:-2])
            _set_run_font(run, size_pt=size_pt, bold=True)
        else:
            run = paragraph.add_run(part)
            _set_run_font(run, size_pt=size_pt, bold=False)


def _fill_header_blanks(md: str, *, course_name: str = "", experiment_name: str = "", student_name: str = "") -> str:
    """把封面空栏预填课程/实验/姓名（若有）。"""

    def fill(label: str, value: str, src: str) -> str:
        if not value:
            return src
        # **课程名称**：________ 或已有空白
        pat = rf"(\*\*{re.escape(label)}\*\*[：:]\s*)[_\s　年日月]+"
        return re.sub(pat, rf"\g<1>{value}", src, count=1)

    out = md
    out = fill("课程名称", course_name, out)
    out = fill("实验名称", experiment_name, out)
    out = fill("姓　　名", student_name, out)
    out = fill("姓名", student_name, out)
    return out


def markdown_to_docx_bytes(
    md: str,
    *,
    course_name: str = "",
    experiment_name: str = "",
    student_name: str = "",
) -> bytes:
    md = _fill_header_blanks(
        md,
        course_name=course_name,
        experiment_name=experiment_name,
        student_name=student_name,
    )
    doc = Document()
    section = doc.sections[0]
    section.top_margin = Cm(2.54)
    section.bottom_margin = Cm(2.54)
    section.left_margin = Cm(2.8)
    section.right_margin = Cm(2.8)

    style = doc.styles["Normal"]
    style.font.name = "宋体"
    style.font.size = Pt(12)
    style._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")

    lines = md.replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        raw = line.rstrip()

        if not raw.strip():
            i += 1
            continue

        if raw.strip() == "---":
            i += 1
            continue

        if raw.startswith("# "):
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = p.add_run(raw[2:].strip())
            _set_run_font(run, size_pt=18, bold=True, name="黑体")
            i += 1
            continue

        if raw.startswith("## "):
            p = doc.add_paragraph()
            run = p.add_run(raw[3:].strip())
            _set_run_font(run, size_pt=14, bold=True, name="黑体")
            i += 1
            continue

        if raw.startswith("### "):
            p = doc.add_paragraph()
            run = p.add_run(raw[4:].strip())
            _set_run_font(run, size_pt=12, bold=True, name="黑体")
            i += 1
            continue

        if raw.startswith("> "):
            p = doc.add_paragraph()
            _add_mixed_runs(p, raw[2:].strip(), size_pt=10)
            i += 1
            continue

        # Markdown 表格
        if "|" in raw and i + 1 < len(lines) and re.match(r"^\|?\s*:?-{3,}", lines[i + 1].strip()):
            header_cells = [c.strip() for c in raw.strip("|").split("|")]
            i += 2  # skip separator
            rows: list[list[str]] = []
            while i < len(lines) and "|" in lines[i]:
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            table = doc.add_table(rows=1 + len(rows), cols=len(header_cells))
            table.style = "Table Grid"
            for ci, h in enumerate(header_cells):
                cell = table.rows[0].cells[ci]
                cell.text = h
                for p in cell.paragraphs:
                    for run in p.runs:
                        _set_run_font(run, size_pt=10, bold=True)
            for ri, row in enumerate(rows):
                for ci in range(len(header_cells)):
                    val = row[ci] if ci < len(row) else ""
                    cell = table.rows[ri + 1].cells[ci]
                    cell.text = val
                    for p in cell.paragraphs:
                        for run in p.runs:
                            _set_run_font(run, size_pt=10)
            doc.add_paragraph()
            continue

        p = doc.add_paragraph()
        _add_mixed_runs(p, raw, size_pt=12)
        i += 1

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def build_report_template_docx(
    *,
    course_name: str = "",
    experiment_name: str = "",
    student_name: str = "",
) -> tuple[bytes, str]:
    """返回 (docx_bytes, download_filename)。"""
    md = load_template_markdown()
    blob = markdown_to_docx_bytes(
        md,
        course_name=course_name,
        experiment_name=experiment_name,
        student_name=student_name,
    )
    base = "通用实验报告模板"
    if course_name:
        safe = re.sub(r'[\\/:*?"<>|]+', "_", course_name)[:40]
        base = f"{safe}_实验报告模板"
    return blob, f"{base}.docx"


def assignment_uses_report_template(assignment: dict[str, Any] | None) -> bool:
    """实验报告类布置使用统一模板；预习等短作业不强制。"""
    if not assignment:
        return True
    title = str(assignment.get("title") or "")
    desc = str(assignment.get("description") or "")
    text = title + desc
    if "预习" in title and "报告" not in title:
        return False
    if "实验报告" in text or "报告" in title:
        return True
    # 默认开放下载，保证各课材料模板一致
    return True
