"""生成两个演示 ZIP：1) 新建课扁平包 2) 向「单片机基础」补充好坏 PDF。"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from fpdf import FPDF

from .db import ROOT
from .pdf_report import FONT_BOLD, FONT_REGULAR, _first_font


class DocPDF(FPDF):
    def __init__(self):
        super().__init__(format="A4", unit="mm")
        self.set_auto_page_break(auto=True, margin=18)
        self.add_font("CN", "", str(_first_font(FONT_REGULAR)))
        self.add_font("CN", "B", str(_first_font(FONT_BOLD)))
        self.set_margins(18, 18, 18)

    def title_line(self, text: str) -> None:
        self.set_x(self.l_margin)
        self.set_font("CN", "B", 16)
        self.multi_cell(0, 9, text)
        self.ln(3)

    def heading(self, text: str) -> None:
        self.set_x(self.l_margin)
        self.set_font("CN", "B", 12)
        self.multi_cell(0, 7, text)
        self.ln(1)

    def p(self, text: str) -> None:
        self.set_x(self.l_margin)
        self.set_font("CN", size=10)
        self.multi_cell(0, 6, text)
        self.ln(1)

    def bullets(self, lines: list[str]) -> None:
        self.set_font("CN", size=10)
        for line in lines:
            self.set_x(self.l_margin)
            self.multi_cell(0, 6, "- " + line)


def _pdf(pages: list[tuple[str, list[str]]]) -> bytes:
    """pages: [(heading, paragraphs)]"""
    pdf = DocPDF()
    pdf.add_page()
    for i, (heading, paras) in enumerate(pages):
        if i:
            pdf.add_page()
        pdf.title_line(heading)
        for block in paras:
            if block.startswith("## "):
                pdf.heading(block[3:])
            elif block.startswith("- "):
                pdf.bullets([block[2:]])
            else:
                pdf.p(block)
    out = pdf.output()
    return bytes(out)


def _write_zip(path: Path, files: dict[str, bytes | str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            data = content.encode("utf-8") if isinstance(content, str) else content
            zf.writestr(name.replace("\\", "/"), data)
    return path


def build_new_course_demo_zip(out: Path | None = None) -> Path:
    """扁平结构：不按规范建文件夹，验证 Agent 自动分类。"""
    out = out or (ROOT / "storage" / "demos" / "demo_new_course_sensors.zip")
    files: dict[str, bytes | str] = {
        "README.txt": (
            "演示：新建课程「传感器与检测技术实验」\n"
            "本 ZIP 故意不按 standards/01_outcomes 规范建目录，\n"
            "用于验证 Agent 自动分类。\n"
            "导入时选「新建课程」，课程名填：传感器与检测技术实验\n"
        ),
        "课程大纲_传感器与检测技术实验.pdf": _pdf(
            [
                (
                    "传感器与检测技术实验 · 课程大纲",
                    [
                        "## 课程基本信息",
                        "课程类型：实验课。学分：2。适用专业：电子信息类。",
                        "## 课程目标",
                        "- 掌握常见传感器原理与选型（温度、超声波、光电）。",
                        "- 能完成信号调理、数据采集与误差分析。",
                        "- 能撰写含原始数据与结论的实验报告（形成性评价）。",
                        "## 与毕业要求对应",
                        "- 支撑「研究」(4.3.4)：实验设计、数据处理与结论。",
                        "- 支撑「现代工具」(4.3.5)：示波器、DAQ、上位机软件。",
                        "- 支撑「实验课程」(4.4.4)：独立实验学时与项目训练。",
                        "## 考核方式",
                        "预习 10% + 操作 40% + 报告 40% + 安全规范 10%。报告须含数据表、误差与改进建议。",
                    ],
                )
            ]
        ),
        "实验01_温度传感器标定与误差分析.pdf": _pdf(
            [
                (
                    "实验一 温度传感器标定与误差分析",
                    [
                        "## 实验目的",
                        "完成 NTC/数字温度传感器标定，计算误差并讨论不确定度。",
                        "## 仪器与工具",
                        "- 恒温槽、数字万用表、STM32 采集板、串口助手。",
                        "## 步骤",
                        "- 1. 在 25/40/60℃ 三点采集，每点重复 5 次。",
                        "- 2. 记录原始读数，绘制标定曲线。",
                        "- 3. 计算最大绝对误差与相对误差。",
                        "## 数据记录表（示例）",
                        "设定温度 25℃：测量 24.7 / 24.8 / 25.1 / 24.9 / 25.0。",
                        "## 结果分析",
                        "最大绝对误差 0.3℃；建议增加冷端补偿并延长稳定时间。",
                        "## 评分要点",
                        "数据完整性、误差计算、结论与改进建议。",
                    ],
                )
            ]
        ),
        "实验02_超声波测距与滤波.pdf": _pdf(
            [
                (
                    "实验二 超声波测距与滤波",
                    [
                        "## 实验目的",
                        "实现 HC-SR04 测距，比较均值滤波与中值滤波效果。",
                        "## 步骤与数据",
                        "- 固定靶距 30/60/90 cm，各采集 20 次。",
                        "- 输出滤波前后标准差对比表。",
                        "## 安全注意",
                        "避免直视超声波换能器近场；接线前断电。",
                        "## 评价",
                        "要求提交滤波前后对比图与误差分析。",
                    ],
                )
            ]
        ),
        "实验室设备与安全须知.pdf": _pdf(
            [
                (
                    "实验室设备清单与安全须知",
                    [
                        "## 设备",
                        "- 示波器、直流稳压电源、传感器套件、防静电手环。",
                        "## 安全制度",
                        "- 上电前检查极性；液体远离电路；废料分类回收。",
                        "对应标准关注：实验室条件与安全管理（4.6.1）。",
                    ],
                )
            ]
        ),
        "学生报告样例_温度标定.pdf": _pdf(
            [
                (
                    "学生实验报告样例 · 温度标定",
                    [
                        "## 过程证据",
                        "含原始数据表、误差计算、问题与改进。可作为形成性评价样本（4.1.3 / 4.7.1）。",
                        "## 数据",
                        "见正文附表；结论：完成三点标定，误差 < 0.5℃。",
                    ],
                )
            ]
        ),
    }
    return _write_zip(out, files)


def build_supplement_mcu_demo_zip(out: Path | None = None) -> Path:
    """向「单片机基础」补充：优质材料 + 无关/空话材料，验证评分变化。"""
    out = out or (ROOT / "storage" / "demos" / "demo_supplement_mcu_good_bad.zip")
    files: dict[str, bytes | str] = {
        "README.txt": (
            "演示：向已有课程「单片机基础」补充材料\n"
            "导入时选「补充材料」，课程选择：单片机基础\n"
            "本包含：\n"
            "  [好] GPIO中断实验补充（有步骤/数据/评价）\n"
            "  [好] 形成性评价评分表\n"
            "  [坏] 云南旅游攻略（与课程无关）\n"
            "  [坏] 空话套话总结（看起来长但无实质）\n"
            "预期：好材料可提升相关条款支撑；坏材料应被质检/分析标低或无关。\n"
        ),
        "补充_GPIO中断与示波器记录.pdf": _pdf(
            [
                (
                    "单片机基础 · 补充实验：GPIO 外部中断与示波器验证",
                    [
                        "## 目的",
                        "掌握外部中断配置，用示波器测量中断响应延迟。",
                        "## 可观测步骤",
                        "- 配置 EXTI，按键触发翻转告警灯。",
                        "- 示波器双通道：按键边沿 vs GPIO 翻转，读取延迟。",
                        "- 记录 10 次延迟数据并求平均/最大。",
                        "## 示例数据",
                        "延迟(us)：12, 11, 13, 12, 14, 11, 12, 15, 12, 11；均值 12.3。",
                        "## 考核",
                        "现场操作 + 数据表 + 误差讨论。对应 4.3.4 / 4.3.5 / 4.4.4。",
                    ],
                )
            ]
        ),
        "形成性评价评分表_单片机.pdf": _pdf(
            [
                (
                    "形成性评价评分表（单片机基础）",
                    [
                        "## 评价维度",
                        "- 预习检查 10 分：原理图与寄存器配置说明。",
                        "- 过程操作 40 分：接线、调试、安全。",
                        "- 数据与分析 30 分：原始数据、图表、误差。",
                        "- 报告规范 20 分：结构完整、可复核。",
                        "## 用途",
                        "支撑学习过程跟踪与形成性评价（4.1.3），以及课程评价（4.7.1）。",
                    ],
                )
            ]
        ),
        "旅游攻略_云南七日游.pdf": _pdf(
            [
                (
                    "云南七日游完全攻略（与课程无关对照样本）",
                    [
                        "## 行程",
                        "大理-丽江-香格里拉。推荐民宿与火锅，与单片机/工程认证无关。",
                        "## 美食",
                        "过桥米线、乳扇、牦牛肉。本文件用于验证：无关材料入库后不应抬高认证支撑分。",
                    ],
                )
            ]
        ),
        "课程建设总结_空话模板.pdf": _pdf(
            [
                (
                    "课程建设总结（空话套话 · 低实质对照样本）",
                    [
                        "## 总述",
                        "坚持以学生为中心，全面深化改革，落实立德树人，持续推进内涵式发展，"
                        "不断优化培养方案，显著提升人才培养质量与社会满意度。",
                        "## 成效",
                        "在各级领导亲切关怀下，本课程取得阶段性重要进展，形成了可复制可推广的宝贵经验，"
                        "未来将进一步开拓创新、再创辉煌。",
                        "## 说明",
                        "本文刻意不含实验步骤、数据、评价标准，用于验证「表面丰富、经不起推敲」质检。",
                    ],
                )
            ]
        ),
    }
    return _write_zip(out, files)


def build_new_course_photo_zip(out: Path | None = None) -> Path:
    """新课「光电检测实验」：刻意缺学生报告与设备清单，便于看懂缺口提示。"""
    out = out or (ROOT / "storage" / "demos" / "demo_new_course_photo.zip")
    files: dict[str, bytes | str] = {
        "README.txt": (
            "新建课程演示：光电检测实验\n"
            "导入：模式选「新建课程」，课程名称填「光电检测实验」\n"
            "本包只有大纲+实验指导，故意缺少学生报告与设备安全清单，\n"
            "导入后应提示缺哪些佐证文件（工程标准视角）。\n"
        ),
        "课程大纲_光电检测实验.pdf": _pdf(
            [
                (
                    "光电检测实验 · 课程大纲",
                    [
                        "## 基本信息",
                        "实验课，2 学分。目标：掌握光电传感器选型、标定与误差分析。",
                        "## 考核",
                        "操作 50% + 报告 40% + 安全 10%。",
                        "## 对应毕业要求",
                        "研究（4.3.4）、现代工具（4.3.5）、工程实践（4.4.4）。",
                    ],
                )
            ]
        ),
        "实验01_光电二极管特性测试.pdf": _pdf(
            [
                (
                    "实验一 光电二极管伏安与光照特性",
                    [
                        "## 目的",
                        "测量不同光照下光电二极管输出，绘制特性曲线并分析线性区。",
                        "## 步骤",
                        "- 搭建偏置电路，用可调光源与光功率计。",
                        "- 记录 5 组光照-电流数据，计算灵敏度。",
                        "## 数据表示例",
                        "光照(uW)：10/20/40/80/160；电流(uA)：…（学生填写）。",
                        "## 分析要求",
                        "给出线性拟合、误差来源与改进建议。",
                    ],
                )
            ]
        ),
        "实验02_红外测距模块标定.pdf": _pdf(
            [
                (
                    "实验二 红外测距模块标定",
                    [
                        "## 目的",
                        "完成红外测距模块距离标定与误差评估。",
                        "## 步骤",
                        "- 固定靶距 20/40/60/80 cm，各测 10 次。",
                        "- 计算均值、标准差与最大误差。",
                        "## 考核",
                        "现场操作 + 数据表。",
                    ],
                )
            ]
        ),
    }
    return _write_zip(out, files)


def build_supplement_mcu_quality_zip(out: Path | None = None) -> Path:
    """向「单片机基础」补充优质材料（无充数文件），用于测历史对比抬分。

    仅写入磁盘，不自动入库。导入：补充材料 → 选「单片机基础」。
    """
    out = out or (ROOT / "storage" / "demos" / "demo_supplement_mcu_quality_v2.zip")
    files: dict[str, bytes | str] = {
        "README.txt": (
            "补充测试包 v2（仅优质材料，供你手动导入）\n"
            "用法：入库页 → 模式「补充材料」→ 课程选「单片机基础」→ 选择本 ZIP\n"
            "预期：\n"
            "  1) 全部可分类文件入库（无旅游/空话，不应出现拒绝）\n"
            "  2) 导入结果出现「与上次对比」：达成指数/条款分差 + 可能抬分文件\n"
            "  3) 分析页本课详情可再看最近一次历史对比\n"
            "本包文件：\n"
            "  - 补充_串口通信实验数据记录.pdf（实验+数据 → 4.3.4/4.4.4）\n"
            "  - 学生报告样例_串口通信.pdf（学生产出 → 4.1.3）\n"
            "  - 实验室设备与安全须知_单片机补充.pdf（资源 → 4.6.1）\n"
            "  - 持续改进记录_本学期达成分析.pdf（评价改进 → 4.7.1）\n"
        ),
        "补充_串口通信实验数据记录.pdf": _pdf(
            [
                (
                    "单片机基础 · 补充：串口通信实验数据记录",
                    [
                        "## 目的",
                        "完成 USART 收发与波特率误差测量，形成可复核数据表。",
                        "## 可观测步骤",
                        "- 配置 115200 8N1，PC 端串口助手环回。",
                        "- 发送固定帧 0x55 0xAA，示波器测比特宽度。",
                        "- 记录 10 组收发时延与误码。",
                        "## 示例数据",
                        "时延(ms)：1.2, 1.1, 1.3, 1.2, 1.4, 1.1, 1.2, 1.5, 1.2, 1.1；均值 1.23。",
                        "误码：0/1000。对应 4.3.4 研究、4.3.5 工具、4.4.4 实验。",
                        "## 考核要点",
                        "现场操作 + 原始数据表 + 误差讨论。",
                    ],
                )
            ]
        ),
        "学生报告样例_串口通信.pdf": _pdf(
            [
                (
                    "学生实验报告样例 · 串口通信",
                    [
                        "## 学生信息",
                        "学号示例 B020012005-01。形成性评价样本。",
                        "## 原理与接线图",
                        "简述 USART 与电平转换；附图说明 TX/RX/GND。",
                        "## 数据与分析",
                        "粘贴原始数据表，计算均值与最大误差，讨论干扰来源。",
                        "## 结论",
                        "完成通信与误差分析，满足报告规范（支撑 4.1.3）。",
                    ],
                )
            ]
        ),
        "实验室设备与安全须知_单片机补充.pdf": _pdf(
            [
                (
                    "实验室设备清单与安全须知（单片机补充）",
                    [
                        "## 设备清单",
                        "- STM32 开发板 ×20、USB 转串口 ×20、示波器 ×6、直流稳压电源 ×6。",
                        "- 万用表、杜邦线、面包板、保护电阻套件。",
                        "## 安全须知",
                        "- 上电前检查极性；禁止带电插拔电源。",
                        "- 示波器探头地线共地，避免短路。",
                        "## 对应标准",
                        "支撑实验室条件与安全管理（4.6.1）。",
                    ],
                )
            ]
        ),
        "持续改进记录_本学期达成分析.pdf": _pdf(
            [
                (
                    "课程持续改进记录 · 本学期达成分析",
                    [
                        "## 评价数据",
                        "形成性评价均分 78；实验报告优良率 62%；安全检查全覆盖。",
                        "## 问题",
                        "串口实验误差分析薄弱；部分报告缺原始数据。",
                        "## 改进措施",
                        "- 下学期增加示波器测波特率专项训练。",
                        "- 报告模板强制含数据表与误差栏。",
                        "## 对应标准",
                        "支撑课程评价与持续改进（4.7.1）。",
                    ],
                )
            ]
        ),
    }
    return _write_zip(out, files)


def build_supplement_score_up_zip(out: Path | None = None) -> Path:
    """补充包：优质材料，导入「单片机基础」后预期抬分。"""
    out = out or (ROOT / "storage" / "demos" / "demo_supplement_score_UP.zip")
    files: dict[str, bytes | str] = {
        "README.txt": (
            "【抬分测试包】补充材料 → 选「单片机基础」\n"
            "文件名含：原始数据 / 误差分析 / 形成性评价量表 / 安全检查记录 / 持续改进闭环\n"
            "导入后到「结果分析 → 补充材料影响」应看到达成指数与相关条款上升。\n"
            "勿与 DOWN 包同时混测；建议先测 UP 或先测 DOWN（可分别对两门副本课测）。\n"
        ),
        "实验补充_超声波测距_原始数据与误差分析.pdf": _pdf(
            [
                (
                    "超声波测距 · 原始数据与误差分析",
                    [
                        "## 原始数据表",
                        "距离真值(cm)：20/40/60/80；各测 10 次。",
                        "均值：20.2, 40.1, 59.7, 80.4；最大误差 0.8cm。",
                        "## 误差分析",
                        "温度补偿前后对比；讨论波束角与多径干扰。",
                        "## 对应",
                        "4.3.4 研究、4.4.4 实验、4.3.5 工具。",
                    ],
                )
            ]
        ),
        "形成性评价量表_单片机过程考核.pdf": _pdf(
            [
                (
                    "形成性评价量表（过程考核）",
                    [
                        "## 量表维度",
                        "预习 10 + 操作 40 + 原始数据 30 + 误差讨论 20。",
                        "## 用途",
                        "支撑 4.1.3 形成性评价与 4.7.1 持续改进数据源。",
                    ],
                )
            ]
        ),
        "实验室安全检查记录_本周.pdf": _pdf(
            [
                (
                    "实验室安全检查记录",
                    [
                        "## 检查项",
                        "电源极性、示波器共地、灭火器、急救箱 — 全部打勾并签字。",
                        "## 对应",
                        "4.6.1 实验室条件与安全管理。",
                    ],
                )
            ]
        ),
        "课程持续改进闭环_达成度复盘.pdf": _pdf(
            [
                (
                    "持续改进闭环 · 达成度复盘",
                    [
                        "## 数据",
                        "上学期薄弱点：误差分析；本学期补训后优良率 +18%。",
                        "## 闭环",
                        "问题→措施→复测→固化进大纲。对应 4.7.1。",
                    ],
                )
            ]
        ),
    }
    return _write_zip(out, files)


def build_supplement_score_down_zip(out: Path | None = None) -> Path:
    """补充包：可入库的低实质材料，导入后预期拉分（演示质量调分）。"""
    out = out or (ROOT / "storage" / "demos" / "demo_supplement_score_DOWN.zip")
    files: dict[str, bytes | str] = {
        "README.txt": (
            "【拉分测试包】补充材料 → 选「单片机基础」\n"
            "这些文件仍能被分类入库（不是旅游攻略），但文件名标记为形式主义/空表/无实测/表观繁荣，\n"
            "分析引擎会按「低实质材料」对相关条款扣分。\n"
            "导入后到「结果分析 → 补充材料影响」应看到达成指数与条款下降。\n"
            "测完可用「全部重新导入」或再导 UP 包观察回升（UP 与 DOWN 关键词不同）。\n"
        ),
        "学生报告_形式主义空表无实测数据.pdf": _pdf(
            [
                (
                    "学生报告（形式主义空表 · 无实测）",
                    [
                        "## 说明",
                        "本文件刻意只有标题栏与空白表格，无任何实测数据与误差计算。",
                        "## 用途",
                        "验证：可入库但应拉低 4.3.4 / 4.4.4 / 4.1.3 相关评分。",
                    ],
                )
            ]
        ),
        "实验总结_表观繁荣只有结论无过程.pdf": _pdf(
            [
                (
                    "实验总结（表观繁荣 · 只有结论无过程）",
                    [
                        "## 结论",
                        "本实验圆满成功，显著提升学生能力与课程质量。",
                        "## 故意缺失",
                        "无步骤、无仪器参数、无原始数据。用于拉分演示。",
                    ],
                )
            ]
        ),
        "课程建设_虚高总结表观繁荣.pdf": _pdf(
            [
                (
                    "课程建设虚高总结",
                    [
                        "## 表述",
                        "全面超额完成各项指标，形成一流示范经验。",
                        "## 故意缺失",
                        "无达成度数据、无改进动作。对应拉低 4.7.1 / 4.1.3。",
                    ],
                )
            ]
        ),
    }
    return _write_zip(out, files)


def build_all_demo_zips() -> dict[str, str]:
    a = build_new_course_demo_zip()
    b = build_supplement_mcu_demo_zip()
    c = build_new_course_photo_zip()
    d = build_supplement_mcu_quality_zip()
    e = build_supplement_score_up_zip()
    f = build_supplement_score_down_zip()
    return {
        "new_course": str(a),
        "supplement_mcu": str(b),
        "new_course_photo": str(c),
        "supplement_mcu_quality_v2": str(d),
        "supplement_score_up": str(e),
        "supplement_score_down": str(f),
    }
