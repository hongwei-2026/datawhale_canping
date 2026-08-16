"""分析报告导出：总册 PDF + 每课 PDF（ZIP 内均为 PDF）。"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from .lab_analyze import analyze_program_lab
from .lab_import import DEFAULT_DB
from .pdf_report import ascii_slug, render_course_pdf, render_program_pdf


def build_export_bundle(db_path: Path | str | None = None) -> bytes:
    """
    ZIP 结构（全 PDF）：
      00_program_summary.pdf     全部课程总册
      courses/01_<course_id>.pdf 每课一份
      README.txt
    """
    data = analyze_program_lab(db_path=db_path, content_ai=False)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("00_program_summary.pdf", render_program_pdf(data))
        zf.writestr(
            "README.txt",
            (
                "本压缩包内容说明\n"
                "1) 00_program_summary.pdf —— 全部课程诊断总册（一份）\n"
                "2) courses/ 目录 —— 每门课一份独立 PDF 分册\n"
                "请勿与「把所有课塞进同一个 PDF」混淆。\n"
            ).encode("utf-8"),
        )
        for i, rep in enumerate(data.get("course_reports") or [], start=1):
            cid = rep.get("course_id") or f"course_{i}"
            safe = ascii_slug(str(cid), 48)
            zf.writestr(f"courses/{i:02d}_{safe}.pdf", render_course_pdf(rep))
    return buf.getvalue()


def build_program_pdf(db_path: Path | str | None = None) -> bytes:
    data = analyze_program_lab(db_path=db_path, content_ai=False)
    return render_program_pdf(data)


def build_course_pdf(course_id: str, db_path: Path | str | None = None) -> bytes:
    from .lab_analyze import analyze_course_lab

    rep = analyze_course_lab(
        course_id,
        db_path=db_path,
        content_audit=True,
        content_ai=False,
    )
    return render_course_pdf(rep)


def write_program_pdf(out_path: Path | str, db_path: Path | str | None = None) -> Path:
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(build_program_pdf(db_path or DEFAULT_DB))
    return path
