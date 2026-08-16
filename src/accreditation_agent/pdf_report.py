"""分析报告 PDF：总册 / 分册，注重层级、留白与可读性。"""

from __future__ import annotations

import json
import re
from pathlib import Path

from fpdf import FPDF

# 与站点一致的色板
INK = (24, 35, 31)
MUTED = (95, 109, 103)
ACCENT = (15, 95, 76)
ACCENT_SOFT = (217, 235, 228)
LINE = (207, 216, 210)
CARD_BG = (247, 250, 248)
WARN_BG = (255, 248, 232)
WHITE = (255, 255, 255)

FONT_REGULAR = [
    Path(r"C:\Windows\Fonts\Deng.ttf"),
    Path(r"C:\Windows\Fonts\simhei.ttf"),
    Path(r"C:\Windows\Fonts\msyh.ttc"),
]
FONT_BOLD = [
    Path(r"C:\Windows\Fonts\Dengb.ttf"),
    Path(r"C:\Windows\Fonts\simhei.ttf"),
    Path(r"C:\Windows\Fonts\msyhbd.ttc"),
]


def _first_font(cands: list[Path]) -> Path:
    for p in cands:
        if p.is_file():
            return p
    raise FileNotFoundError("未找到中文字体（等线/黑体/雅黑）。")


def _clean(s: object) -> str:
    text = str(s if s is not None else "").replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)


def _fmt(value: object) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return _clean(value)


def _tone_rgb(label: str | None) -> tuple[int, int, int]:
    t = str(label or "")
    if any(k in t for k in ("充分", "可支撑", "E2", "绿", "达成")):
        return (26, 107, 74)
    if any(k in t for k in ("弱", "缺口", "不足", "琥珀", "风险")):
        return (154, 59, 22)
    if any(k in t for k in ("无法", "未纳入", "灰", "信息不足")):
        return (95, 109, 103)
    return ACCENT


def _score_num(v: object) -> float | None:
    try:
        if v is None:
            return None
        n = float(v)
        if n < 0:
            return None
        return max(0.0, min(100.0, n))
    except (TypeError, ValueError):
        return None


class ReportPDF(FPDF):
    def __init__(self, doc_kind: str = "总册"):
        super().__init__(format="A4", unit="mm")
        self.doc_kind = doc_kind
        self.set_auto_page_break(auto=True, margin=20)
        reg = _first_font(FONT_REGULAR)
        bold = _first_font(FONT_BOLD)
        self.add_font("CN", "", str(reg))
        self.add_font("CN", "B", str(bold))
        self.set_margins(18, 18, 18)
        self._skip_header = False

    # ----- chrome -----
    def header(self) -> None:
        if self._skip_header or self.page_no() == 1:
            return
        self.set_x(self.l_margin)
        self.set_font("CN", size=8)
        self.set_text_color(*MUTED)
        self.cell(
            0,
            5,
            f"工程认证智能体  ·  {self.doc_kind}",
            align="L",
            new_x="LMARGIN",
            new_y="NEXT",
        )
        self.set_draw_color(*LINE)
        y = self.get_y() + 0.5
        self.line(self.l_margin, y, 210 - self.r_margin, y)
        self.set_y(y + 5)
        self.set_text_color(*INK)

    def footer(self) -> None:
        self.set_y(-15)
        self.set_draw_color(*LINE)
        self.line(self.l_margin, self.get_y(), 210 - self.r_margin, self.get_y())
        self.set_y(-12)
        self.set_font("CN", size=8)
        self.set_text_color(*MUTED)
        self.cell(0, 8, f"{self.page_no()}", align="C")

    def content_width(self) -> float:
        return 210 - self.l_margin - self.r_margin

    def ensure_space(self, h: float) -> None:
        if self.get_y() + h > self.page_break_trigger:
            self.add_page()

    # ----- building blocks -----
    def cover_band(self, eyebrow: str, title: str, subtitle: str = "") -> None:
        """首页顶部色带。"""
        self._skip_header = True
        x, w = self.l_margin, self.content_width()
        y0 = 14
        self.set_fill_color(*ACCENT)
        self.rect(0, 0, 210, 42, style="F")
        # 左侧细亮条
        self.set_fill_color(*ACCENT_SOFT)
        self.rect(0, 0, 3.5, 42, style="F")

        self.set_xy(x, y0)
        self.set_text_color(*ACCENT_SOFT)
        self.set_font("CN", size=9)
        self.cell(w, 5, _clean(eyebrow), new_x="LMARGIN", new_y="NEXT")
        self.set_x(x)
        self.set_text_color(*WHITE)
        self.set_font("CN", "B", size=18)
        self.multi_cell(w, 9, _clean(title))
        if subtitle:
            self.set_x(x)
            self.set_font("CN", size=9)
            self.set_text_color(200, 225, 216)
            self.multi_cell(w, 5, _clean(subtitle))
        self.set_y(48)
        self.set_text_color(*INK)
        self._skip_header = False

    def section_title(self, text: str) -> None:
        self.ensure_space(16)
        self.ln(3)
        y = self.get_y()
        self.set_fill_color(*ACCENT)
        self.rect(self.l_margin, y + 1, 2.2, 6.5, style="F")
        self.set_xy(self.l_margin + 5, y)
        self.set_font("CN", "B", size=12)
        self.set_text_color(*INK)
        self.cell(0, 8, _clean(text), new_x="LMARGIN", new_y="NEXT")
        self.ln(1)

    def muted(self, text: str, size: int = 9) -> None:
        self.set_x(self.l_margin)
        self.set_font("CN", size=size)
        self.set_text_color(*MUTED)
        self.multi_cell(self.content_width(), 5, _clean(text))
        self.set_text_color(*INK)

    def conclusion_box(self, headline: str, meta_left: str, meta_right: str = "") -> None:
        self.ensure_space(28)
        x, w = self.l_margin, self.content_width()
        pad = 4
        y0 = self.get_y()
        # 先排版测高（透明写），再画底
        self.set_xy(x + pad, y0 + 3)
        self.set_font("CN", size=8)
        self.multi_cell(w - 2 * pad, 4, "一句话结论")
        self.set_x(x + pad)
        self.set_font("CN", "B", size=11)
        self.multi_cell(w - 2 * pad, 6, _clean(headline))
        self.set_x(x + pad)
        self.set_font("CN", size=8)
        self.multi_cell(w - 2 * pad, 5, _clean(f"{meta_left}    {meta_right}".strip()))
        y1 = self.get_y() + 3
        # 底层色块（会盖住文字，所以再重写一遍）
        self.set_fill_color(*ACCENT_SOFT)
        self.set_draw_color(*ACCENT)
        self.rect(x, y0, w, y1 - y0, style="FD")
        self.set_fill_color(*ACCENT)
        self.rect(x, y0, 2.2, y1 - y0, style="F")
        self.set_xy(x + pad + 1, y0 + 3)
        self.set_font("CN", size=8)
        self.set_text_color(*ACCENT)
        self.multi_cell(w - 2 * pad - 1, 4, "一句话结论")
        self.set_x(x + pad + 1)
        self.set_font("CN", "B", size=11)
        self.set_text_color(*INK)
        self.multi_cell(w - 2 * pad - 1, 6, _clean(headline))
        self.set_x(x + pad + 1)
        self.set_font("CN", size=8)
        self.set_text_color(*MUTED)
        self.multi_cell(w - 2 * pad - 1, 5, _clean(f"{meta_left}    {meta_right}".strip()))
        self.set_y(y1 + 4)
        self.set_text_color(*INK)

    def metric_row(self, items: list[tuple[str, str]]) -> None:
        """顶部关键指标条。"""
        self.ensure_space(22)
        n = max(1, len(items))
        gap = 3
        w = (self.content_width() - gap * (n - 1)) / n
        x0 = self.l_margin
        y0 = self.get_y()
        h = 18
        for i, (label, value) in enumerate(items):
            x = x0 + i * (w + gap)
            self.set_fill_color(*CARD_BG)
            self.set_draw_color(*LINE)
            self.rect(x, y0, w, h, style="FD")
            self.set_xy(x + 3, y0 + 2.5)
            self.set_font("CN", size=7.5)
            self.set_text_color(*MUTED)
            self.cell(w - 6, 4, _clean(label), new_x="LMARGIN", new_y="NEXT")
            self.set_xy(x + 3, y0 + 8)
            self.set_font("CN", "B", size=11)
            self.set_text_color(*INK)
            self.cell(w - 6, 7, _clean(str(value))[:18])
        self.set_y(y0 + h + 5)
        self.set_text_color(*INK)

    def score_bar(self, score: float | None, label: str = "") -> None:
        w = self.content_width()
        track_h = 3.2
        self.ensure_space(10)
        y = self.get_y()
        self.set_fill_color(238, 243, 240)
        self.rect(self.l_margin, y, w, track_h, style="F")
        if score is not None:
            fill = w * (score / 100.0)
            color = (26, 107, 74) if score >= 75 else (180, 120, 40) if score >= 50 else (154, 59, 22)
            self.set_fill_color(*color)
            self.rect(self.l_margin, y, max(0.8, fill), track_h, style="F")
        self.set_y(y + track_h + 1.5)
        if label:
            self.set_font("CN", size=7.5)
            self.set_text_color(*MUTED)
            self.set_x(self.l_margin)
            self.cell(0, 4, _clean(label), new_x="LMARGIN", new_y="NEXT")
            self.set_text_color(*INK)

    def pill(self, text: str, rgb: tuple[int, int, int] | None = None) -> None:
        rgb = rgb or ACCENT
        self.set_font("CN", size=8)
        label = _clean(text)
        tw = self.get_string_width(label) + 6
        tw = min(tw, 48)
        y = self.get_y()
        x = self.get_x()
        self.set_fill_color(rgb[0], rgb[1], rgb[2])
        # 浅底：混合到白
        soft = (
            int(rgb[0] * 0.15 + 255 * 0.85),
            int(rgb[1] * 0.15 + 255 * 0.85),
            int(rgb[2] * 0.15 + 255 * 0.85),
        )
        self.set_fill_color(*soft)
        self.set_draw_color(*rgb)
        self.rect(x, y, tw, 5.5, style="FD")
        self.set_xy(x, y + 0.4)
        self.set_text_color(*rgb)
        self.cell(tw, 4.8, label, align="C")
        self.set_xy(x + tw + 2, y)
        self.set_text_color(*INK)

    def indicator_card(
        self,
        clause_id: str,
        title: str,
        score: object,
        verdict: str,
        headline: str,
        weight: object = None,
        extra_tags: list[str] | None = None,
    ) -> None:
        self.ensure_space(36)
        x, w = self.l_margin, self.content_width()
        y0 = self.get_y()
        # 内容先写在内存估算：写完后回填底？简化为先画固定最小框再扩展
        # 采用：不预先画高，写完后用线框不够——改为浅底分段
        self.set_fill_color(*CARD_BG)
        self.set_draw_color(*LINE)
        # 临时高度，写完校正
        start_y = y0

        self.set_xy(x + 3.5, y0 + 3)
        tone = _tone_rgb(verdict)
        self.pill(str(verdict or "-"), tone)
        if weight is not None:
            self.pill(f"权重 {weight}", MUTED)
        for t in extra_tags or []:
            if t:
                self.pill(str(t), MUTED)
        self.ln(7)
        self.set_x(x + 3.5)
        self.set_font("CN", "B", size=10.5)
        self.set_text_color(*INK)
        self.multi_cell(w - 7, 5.5, _clean(f"{clause_id}  {title}"))
        sc = _score_num(score)
        self.set_x(x + 3.5)
        self.score_bar(sc, f"得分  {('—' if sc is None else f'{sc:.0f}')}")
        self.set_x(x + 3.5)
        self.set_font("CN", size=9)
        self.set_text_color(*MUTED)
        self.multi_cell(w - 7, 5, _clean(headline))
        end_y = self.get_y() + 2
        # 背景卡片：重画底层会盖字，改为左侧色条 + 底线
        self.set_fill_color(*tone)
        self.rect(x, start_y, 1.8, end_y - start_y, style="F")
        self.set_draw_color(*LINE)
        self.line(x, end_y, x + w, end_y)
        self.set_y(end_y + 4)
        self.set_text_color(*INK)

    def reason_block(self, title: str, detail: str, optimize: str = "", evidence: str = "") -> None:
        self.ensure_space(24)
        x, w = self.l_margin, self.content_width()
        y0 = self.get_y()
        self.set_fill_color(*WARN_BG)
        self.set_draw_color(230, 212, 168)
        # 预留，写完再画不方便；直接写带缩进
        self.set_xy(x + 3, y0 + 2)
        self.set_font("CN", "B", size=9)
        self.set_text_color(*INK)
        self.multi_cell(w - 6, 5, _clean(f"原因 · {title}"))
        self.set_x(x + 3)
        self.set_font("CN", size=9)
        self.set_text_color(60, 70, 66)
        self.multi_cell(w - 6, 5, _clean(detail))
        if optimize:
            self.set_x(x + 3)
            self.set_font("CN", size=8.5)
            self.set_text_color(*ACCENT)
            self.multi_cell(w - 6, 4.8, _clean(f"优化建议：{optimize}"))
        if evidence:
            self.set_x(x + 3)
            self.set_font("CN", size=8)
            self.set_text_color(*MUTED)
            self.multi_cell(w - 6, 4.5, _clean(f"证据：{evidence}"))
        end_y = self.get_y() + 1.5
        self.set_draw_color(230, 212, 168)
        self.set_fill_color(*WARN_BG)
        # 左侧竖线提示
        self.set_fill_color(180, 140, 60)
        self.rect(x, y0, 1.2, end_y - y0, style="F")
        self.set_y(end_y + 3)
        self.set_text_color(*INK)

    def course_table_row(self, idx: int, name: str, verdict: str, score: object, cid: str) -> None:
        self.ensure_space(10)
        x, w = self.l_margin, self.content_width()
        y = self.get_y()
        h = 8
        bg = CARD_BG if idx % 2 else WHITE
        self.set_fill_color(*bg)
        self.rect(x, y, w, h, style="F")
        self.set_xy(x + 2, y + 1.5)
        self.set_font("CN", size=9)
        self.set_text_color(*MUTED)
        self.cell(8, 5, f"{idx:02d}")
        self.set_text_color(*INK)
        self.set_font("CN", "B", size=9)
        self.cell(62, 5, _clean(name)[:22])
        sc = _score_num(score)
        self.set_font("CN", size=8)
        self.set_text_color(*_tone_rgb(verdict))
        self.cell(36, 5, _clean(str(verdict or "-"))[:12])
        self.set_text_color(*INK)
        self.cell(18, 5, "—" if sc is None else f"{sc:.0f}")
        self.set_text_color(*MUTED)
        self.set_font("CN", size=7.5)
        self.cell(0, 5, _clean(cid)[:28])
        self.set_y(y + h)
        self.set_text_color(*INK)

    def optimize_item(self, rank: int, clause: str, title: str, actions: str, courses: str) -> None:
        self.ensure_space(22)
        x, w = self.l_margin, self.content_width()
        y0 = self.get_y()
        self.set_fill_color(*ACCENT)
        self.circle(x + 3.5, y0 + 4, 3, style="F")
        self.set_xy(x + 1.2, y0 + 1.8)
        self.set_text_color(*WHITE)
        self.set_font("CN", "B", size=8)
        self.cell(5, 4, str(rank), align="C")
        self.set_xy(x + 9, y0 + 1)
        self.set_text_color(*INK)
        self.set_font("CN", "B", size=10)
        self.multi_cell(w - 9, 5, _clean(f"{clause}  {title}"))
        self.set_x(x + 9)
        self.set_font("CN", size=9)
        self.set_text_color(50, 60, 56)
        self.multi_cell(w - 9, 5, _clean(actions))
        if courses:
            self.set_x(x + 9)
            self.set_font("CN", size=8)
            self.set_text_color(*MUTED)
            self.multi_cell(w - 9, 4.5, _clean(f"涉及课程：{courses}"))
        self.ln(2)
        self.set_text_color(*INK)


def _pdf_bytes(pdf: ReportPDF) -> bytes:
    out = pdf.output()
    return bytes(out)


def render_program_pdf(data: dict) -> bytes:
    c = data.get("conclusion") or {}
    pdf = ReportPDF("全部课程诊断总册")
    pdf.add_page()
    pdf.cover_band(
        "CEEAA 工程教育专业认证  ·  实验教学支撑诊断",
        "全部课程 · 诊断总册",
        f"生成时间  {_fmt(data.get('created_at'))}",
    )
    pdf.conclusion_box(
        str(c.get("headline") or ""),
        f"口径  {_fmt(c.get('verdict'))}",
        f"课程数  {_fmt(c.get('course_count'))}",
    )
    counts = c.get("counts") or {}
    if isinstance(counts, dict):
        metrics = [(k, str(v)) for k, v in list(counts.items())[:4]]
    else:
        metrics = [("统计", _fmt(counts))]
    if c.get("attainment_index") is not None:
        metrics = [("达成指数", f"{c.get('attainment_index')}")] + metrics
    pdf.metric_row(metrics[:4] or [("课程数", str(c.get("course_count") or 0))])

    if data.get("disclaimer"):
        pdf.muted(_fmt(data.get("disclaimer")), size=8)

    pdf.section_title("各指标汇总（按权重）")
    for ind in data.get("indicators") or []:
        pdf.indicator_card(
            str(ind.get("clause_id") or ""),
            str(ind.get("title") or ""),
            ind.get("avg_score"),
            str(ind.get("verdict") or ""),
            str(ind.get("headline") or ""),
            weight=ind.get("weight"),
            extra_tags=[_fmt(ind.get("counts"))] if ind.get("counts") else None,
        )

    opts = data.get("optimize_priority") or []
    if opts:
        pdf.section_title("优化方向（优先级）")
        for i, o in enumerate(opts, start=1):
            pdf.optimize_item(
                i,
                str(o.get("clause_id") or ""),
                str(o.get("title") or ""),
                "；".join(o.get("actions") or []),
                "、".join((o.get("courses") or [])[:10]),
            )

    pdf.section_title("课程清单")
    # 表头
    pdf.set_fill_color(*ACCENT)
    pdf.set_text_color(*WHITE)
    pdf.set_font("CN", "B", size=8)
    x, w = pdf.l_margin, pdf.content_width()
    y = pdf.get_y()
    pdf.rect(x, y, w, 7, style="F")
    pdf.set_xy(x + 2, y + 1.2)
    pdf.cell(8, 5, "No")
    pdf.cell(62, 5, "课程")
    pdf.cell(36, 5, "口径")
    pdf.cell(18, 5, "均分")
    pdf.cell(0, 5, "course_id")
    pdf.set_y(y + 7)
    pdf.set_text_color(*INK)
    for i, rep in enumerate(data.get("course_reports") or [], start=1):
        cc = rep.get("conclusion") or {}
        pdf.course_table_row(
            i,
            str(rep.get("course_name") or ""),
            str(cc.get("verdict") or ""),
            cc.get("avg_score"),
            str(rep.get("course_id") or ""),
        )

    pdf.ln(4)
    pdf.muted("说明：各课程详细诊断见 ZIP 内 courses/ 目录，每课一份独立 PDF。", size=8)
    return _pdf_bytes(pdf)


def render_course_pdf(rep: dict) -> bytes:
    name = rep.get("course_name") or rep.get("course_id") or "课程"
    c = rep.get("conclusion") or {}
    pdf = ReportPDF(f"课程分册 · {name}")
    pdf.add_page()
    pdf.cover_band(
        "CEEAA 工程教育专业认证  ·  单课支撑诊断",
        f"课程分册  ·  {name}",
        f"course_id  {_fmt(rep.get('course_id'))}",
    )
    pdf.conclusion_box(
        str(c.get("headline") or ""),
        f"口径  {_fmt(c.get('verdict'))}",
        f"均分  {_fmt(c.get('avg_score'))}",
    )
    pdf.metric_row(
        [
            ("均分", _fmt(c.get("avg_score"))),
            ("风险权重", _fmt(c.get("risk_weight"))),
            ("证据统计", _fmt(c.get("counts"))),
            ("达成指数", _fmt(c.get("attainment_index") if c.get("attainment_index") is not None else "—")),
        ]
    )
    if rep.get("disclaimer"):
        pdf.muted(_fmt(rep.get("disclaimer")), size=8)

    pdf.section_title("指标得分与溯源")
    for ind in rep.get("indicators") or []:
        tags = []
        if ind.get("evidence_level"):
            tags.append(str(ind.get("evidence_level")))
        if ind.get("status"):
            tags.append(str(ind.get("status")))
        pdf.indicator_card(
            str(ind.get("clause_id") or ""),
            str(ind.get("title") or ""),
            ind.get("score"),
            str(ind.get("status") or ind.get("verdict") or ""),
            str(ind.get("headline") or ""),
            weight=ind.get("weight"),
            extra_tags=tags,
        )
        for r in ind.get("reasons") or []:
            evid = "；".join(r.get("evidence") or []) if r.get("evidence") else ""
            pdf.reason_block(
                str(r.get("title") or ""),
                str(r.get("detail") or ""),
                str(r.get("optimize") or ""),
                evid,
            )
        if ind.get("optimize"):
            pdf.muted("本指标优化：" + "；".join(ind.get("optimize") or []), size=8)
            pdf.ln(1)

    return _pdf_bytes(pdf)


def ascii_slug(s: str, n: int = 40) -> str:
    out = []
    for ch in s:
        if ch.isascii() and (ch.isalnum() or ch in "-_"):
            out.append(ch)
        elif ch.isspace() or ch in {"/", "\\"}:
            out.append("_")
    return ("".join(out).strip("_") or "item")[:n]
