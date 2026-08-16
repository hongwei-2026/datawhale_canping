# -*- coding: utf-8 -*-
"""生成《通信基础实验》教师材料 ZIP（仅文件，不入库）。

用法（在 accreditation-agent 目录）：
  set PYTHONPATH=src
  python scripts/gen_comm_teacher_zip.py

输出：storage/demos/通信基础实验_教师材料包.zip
"""
from __future__ import annotations

import json
from pathlib import Path

from accreditation_agent.db import ROOT
from accreditation_agent.demo_zips import _pdf


def _write_zip_utf8(path: Path, files: dict[str, bytes | str]) -> Path:
    import zipfile

    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            data = content.encode("utf-8") if isinstance(content, str) else content
            info = zipfile.ZipInfo(filename=name.replace("\\", "/"))
            info.flag_bits |= 0x800
            zf.writestr(info, data)
    return path


def build_comm_fundamentals_teacher_zip(out: Path | None = None) -> Path:
    out = out or (ROOT / "storage" / "demos" / "通信基础实验_教师材料包.zip")
    files: dict[str, bytes | str] = {
        "meta.json": json.dumps(
            {
                "name": "通信基础实验",
                "course_code": "COM2101",
                "year_term": "2024-2025-1",
                "course_type": "lab",
                "notes": "测试用教师材料包：大纲/实验指导/资源与安全；不含学生作业。勿直接当生产数据。",
            },
            ensure_ascii=False,
            indent=2,
        ),
        "README.txt": (
            "通信基础实验 · 教师材料包（测试用）\n"
            "================================\n"
            "本包仅供本地/云端导入测试，不会自动写入系统。\n"
            "含：课程大纲、实验指导、知识点、设备与安全。\n"
            "不含：布置作业、学生报告、评分表。\n\n"
            "认证端导入：选「新建课程」或「补充材料」，课程名填「通信基础实验」。\n"
        ),
        "03_course/课程大纲_通信基础实验.txt": (
            "通信基础实验 · 课程大纲\n"
            "课程类型：基础实验课。学分：1.5。适用专业：通信工程 / 电子信息工程。\n"
            "学年学期：2024-2025-1。\n\n"
            "【课程目标】\n"
            "1. 能搭建并调试基本模拟/数字通信链路，理解调制解调流程。\n"
            "2. 能使用示波器、频谱仪、信号源等工具完成测量与参数核对（支撑 4.3.5）。\n"
            "3. 能对误码、信噪比等实验数据做记录与解释（支撑 4.3.4）。\n"
            "4. 完成本课独立实验学时与安全规范训练（支撑 4.4.4 / 4.6.1）。\n\n"
            "【教学内容概要】\n"
            "- 实验一：幅度调制（AM）与解调观测\n"
            "- 实验二：频率调制（FM）与频谱分析\n"
            "- 实验三：基带码型与眼图观察\n"
            "- 实验四：数字调制（ASK/PSK）与误码粗测\n\n"
            "【考核与评价】\n"
            "预习 15% + 操作与数据记录 45% + 实验报告 30% + 安全规范 10%。\n"
            "报告须含原始波形/数据表与结果讨论（关联 4.1.3 / 4.7.1）。\n"
        ),
        "03_course/课程目标与毕业要求对应.txt": (
            "课程目标与毕业要求对应说明\n课程：通信基础实验\n\n"
            "目标1（链路搭建）→ 工程知识 / 问题分析\n"
            "目标2（仪器与工具）→ 4.3.5 现代工具\n"
            "目标3（数据分析）→ 4.3.4 研究（实验与数据解释）\n"
            "目标4（实验学时与安全）→ 4.4.4 / 4.6.1\n"
            "过程评价与报告 → 4.1.3 学习过程跟踪；4.7.1 持续改进证据\n"
        ),
        "03_course/考核评价方案.txt": (
            "考核评价方案 · 通信基础实验\n"
            "1. 预习：原理简述与仪器预习题。\n"
            "2. 操作：接线/参数设置正确、波形可复现、记录完整。\n"
            "3. 报告：含原始数据/截图、计算过程、误差与改进。\n"
            "4. 安全：射频与电源操作规范、工位复位。\n"
        ),
        "04_experiments/实验01_AM幅度调制与解调.txt": (
            "实验一 AM 幅度调制与解调观测\n"
            "【目的】观察 AM 调制波时域与频谱，完成包络解调。\n"
            "【仪器】信号源、示波器、频谱仪（或 FFT）、调制实验箱。\n"
            "【步骤】\n"
            "1. 设置载波与调制信号频率、幅度，观察调制度变化。\n"
            "2. 记录时域波形与频谱边带位置。\n"
            "3. 完成包络检波，对比输入输出波形。\n"
            "【评分要点】调制度计算、频谱标注、记录完整性。\n"
            "【安全】注意信号源输出电平，避免过驱。\n"
        ),
        "04_experiments/实验02_FM频率调制与频谱.txt": (
            "实验二 FM 频率调制与频谱分析\n"
            "【目的】理解频偏与调制指数，观察 FM 频谱。\n"
            "【仪器】信号源、示波器、频谱仪、FM 实验模块。\n"
            "【步骤】\n"
            "1. 改变频偏，观察载波与边带能量分布。\n"
            "2. 估算调制指数并与理论对比。\n"
            "3. 讨论测量误差来源。\n"
            "【对应条款】4.3.4 数据分析；4.3.5 仪器工具。\n"
        ),
        "04_experiments/实验03_基带码型与眼图.txt": (
            "实验三 基带码型与眼图观察\n"
            "【目的】观察 NRZ/Manchester 等码型，理解眼图张开度。\n"
            "【仪器】码型发生器、示波器、误码仪（可选）。\n"
            "【步骤】\n"
            "1. 产生不同码型并记录波形。\n"
            "2. 触发眼图，测量张开度与抖动粗估。\n"
            "3. 讨论码间干扰对眼图的影响。\n"
            "【安全】遵守实验室用电规范。\n"
        ),
        "04_experiments/实验04_数字调制与误码粗测.txt": (
            "实验四 数字调制（ASK/PSK）与误码粗测\n"
            "【目的】搭建简易数字调制链路，粗测误码并分析。\n"
            "【要求】\n"
            "1. 完成 ASK 或 PSK 调制解调演示。\n"
            "2. 改变信噪条件，记录误码变化趋势。\n"
            "3. 报告中给出原始计数与讨论（本包不含学生报告样本）。\n"
            "【评价】链路可通、数据可信、问题定位清楚。\n"
        ),
        "04_experiments/知识点清单_通信基础实验.txt": (
            "知识点清单\n"
            "- 调制与解调基本概念\n"
            "- AM/FM 时域与频域特征\n"
            "- 调制度、频偏、调制指数\n"
            "- 基带码型与眼图\n"
            "- ASK/PSK 基本原理\n"
            "- 误码粗测与误差讨论\n"
            "- 仪器使用与实验室安全\n"
        ),
        "06_resources/实验室设备清单.txt": (
            "实验室设备清单（4.6.1）\n"
            "- 双通道示波器、频谱仪（或带 FFT 示波器）\n"
            "- 信号发生器 / 任意波形发生器\n"
            "- 通信原理实验箱（AM/FM/数字调制模块）\n"
            "- 射频衰减器、同轴连接线\n"
            "- 防静电手环、常用探头\n"
        ),
        "06_resources/实验室安全须知.txt": (
            "实验室安全须知 · 通信基础实验\n"
            "1. 上电前检查电源与接地；禁止私自改接线。\n"
            "2. 射频输出注意电平，避免直连敏感输入口。\n"
            "3. 佩戴防静电手环；禁止湿手操作。\n"
            "4. 下课断电、整理线缆并复位工位。\n"
            "对应关注：实验室条件与安全管理（4.6.1）。\n"
        ),
        "03_course/课程大纲_通信基础实验.pdf": _pdf(
            [
                (
                    "通信基础实验 · 课程大纲",
                    [
                        "## 课程信息",
                        "基础实验课，学分 1.5，通信/电子信息类专业。",
                        "## 课程目标",
                        "- 完成基本通信链路搭建与调试。",
                        "- 使用现代仪器完成测量与频谱分析（4.3.5）。",
                        "- 完成实验数据记录与解释（4.3.4）。",
                        "- 完成本课实验学时与安全训练（4.4.4 / 4.6.1）。",
                        "## 考核",
                        "预习 + 操作 + 报告 + 安全。报告须含原始数据与结果讨论。",
                    ],
                )
            ]
        ),
    }
    return _write_zip_utf8(out, files)


if __name__ == "__main__":
    p = build_comm_fundamentals_teacher_zip()
    alias = ROOT / "storage" / "demos" / "COM_fundamentals_lab_teacher_pack.zip"
    alias.write_bytes(p.read_bytes())
    print(p)
    print(alias)
    print("size", p.stat().st_size)
