# -*- coding: utf-8 -*-
"""生成《机器视觉与图像处理实验》教师提交 ZIP（库内尚无此课；不含布置与学生作业）。"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

from accreditation_agent.db import ROOT
from accreditation_agent.demo_zips import _pdf


def _write_zip_utf8(path: Path, files: dict[str, bytes | str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            data = content.encode("utf-8") if isinstance(content, str) else content
            info = zipfile.ZipInfo(filename=name.replace("\\", "/"))
            info.flag_bits |= 0x800
            zf.writestr(info, data)
    return path


def build_mv_lab_teacher_zip(out: Path | None = None) -> Path:
    course = "机器视觉与图像处理实验"
    out = out or (ROOT / "storage" / "demos" / f"{course}_教师材料包.zip")
    files: dict[str, bytes | str] = {
        "meta.json": json.dumps(
            {
                "name": course,
                "course_code": "EI3308",
                "year_term": "2025-2026-1",
                "course_type": "lab",
                "notes": "新课教师材料包（库内无此课）：仅大纲/实验指导/资源，不含布置与学生作业",
            },
            ensure_ascii=False,
            indent=2,
        ),
        "README.txt": (
            f"{course} · 教师提交材料包\n"
            "================================\n"
            "本课为新建课演示包，库内原先无此课程名。\n"
            "仅含大纲、实验指导、知识点、设备与安全。\n"
            "不含：布置作业说明、学生报告、评分表。\n\n"
            f"认证端：选「新建课程」，课程名填「{course}」。\n"
        ),
        f"03_course/课程大纲_{course}.txt": (
            f"{course} · 课程大纲\n"
            "课程类型：实验课。学分：2。适用专业：电子信息 / 人工智能 / 自动化。\n"
            "学年学期：2025-2026-1。\n\n"
            "【课程目标】\n"
            "1. 掌握工业相机成像、标定与采集流程。\n"
            "2. 能用 OpenCV 等工具完成滤波、边缘与特征提取（支撑 4.3.5）。\n"
            "3. 能设计对比实验并解释识别误差来源（支撑 4.3.4）。\n"
            "4. 完成视觉检测小项目训练（支撑 4.4.4）。\n\n"
            "【教学内容】\n"
            "- 实验一：相机标定与畸变校正\n"
            "- 实验二：图像预处理与边缘检测\n"
            "- 实验三：模板匹配与缺陷检测入门\n"
            "- 实验四：综合项目：传送带工件定位演示\n\n"
            "【考核】预习 10% + 操作 40% + 项目报告 40% + 安全 10%。\n"
            "报告须含原始图像样例、指标表与误差分析（关联 4.1.3 / 4.7.1）。\n"
        ),
        "03_course/课程目标与毕业要求对应.txt": (
            f"课程目标与毕业要求对应 · {course}\n\n"
            "目标1 成像与标定 → 工程知识 / 问题分析\n"
            "目标2 工具与算法实现 → 4.3.5 现代工具\n"
            "目标3 实验对比与误差解释 → 4.3.4 研究\n"
            "目标4 综合检测项目 → 4.4.4 实验课程\n"
            "过程与报告 → 4.1.3 / 4.7.1\n"
        ),
        "03_course/考核评价方案.txt": (
            "考核评价方案\n"
            "1. 预习：标定原理与安全须知抽查。\n"
            "2. 操作：接线/光源调节、程序可复现、记录完整。\n"
            "3. 项目：现场演示 + 书面报告（指标、混淆情况、改进）。\n"
            "4. 安全：强光/激光提示、静电与电源规范。\n"
        ),
        "04_experiments/实验01_相机标定与畸变校正.txt": (
            "实验一 相机标定与畸变校正\n"
            "【目的】完成棋盘格标定，获得内参与畸变系数并校正图像。\n"
            "【设备】工业/USB 相机、标定板、环形光源、三脚架。\n"
            "【步骤】\n"
            "1. 采集不少于 15 张不同姿态标定图。\n"
            "2. 运行标定程序，记录重投影误差。\n"
            "3. 对测试图做畸变校正，对比校正前后。\n"
            "【评分】误差是否可复现、记录是否完整、结论是否合理。\n"
            "【安全】避免直视强光源；固定相机防跌落。\n"
        ),
        "04_experiments/实验02_图像预处理与边缘检测.txt": (
            "实验二 图像预处理与边缘检测\n"
            "【目的】比较高斯滤波、中值滤波与 Canny/Sobel 边缘效果。\n"
            "【步骤】\n"
            "1. 采集含噪声与清晰两类样本。\n"
            "2. 分别滤波并计算边缘连续性主观评分。\n"
            "3. 调整 Canny 阈值，记录召回/误检变化。\n"
            "【对应】4.3.4 数据分析；4.3.5 OpenCV 工具链。\n"
        ),
        "04_experiments/实验03_模板匹配与缺陷检测.txt": (
            "实验三 模板匹配与缺陷检测入门\n"
            "【目的】用模板匹配定位工件，并做简单缺陷对比。\n"
            "【步骤】\n"
            "1. 制作标准件模板。\n"
            "2. 在传送带/固定工位图像上匹配定位。\n"
            "3. 对划痕/缺角样本输出检出结果表。\n"
            "【讨论】光照变化、尺度变化对匹配分数的影响。\n"
        ),
        "04_experiments/实验04_综合项目_工件定位演示.txt": (
            "实验四 综合项目：传送带工件定位演示\n"
            "【目的】串联采集—预处理—定位—结果输出。\n"
            "【要求】\n"
            "1. 给出系统框图与软硬件接口。\n"
            "2. 现场演示连续帧定位成功率。\n"
            "3. 提交含失败案例分析的报告（本包不含学生报告）。\n"
            "【评价】稳定性、指标诚实性、改进建议。\n"
        ),
        f"04_experiments/知识点清单_{course}.txt": (
            "知识点清单\n"
            "- 针孔模型与相机内参\n"
            "- 畸变模型与重投影误差\n"
            "- 空域滤波与边缘算子\n"
            "- 模板匹配与相似度度量\n"
            "- 缺陷检测评估指标（准确率/漏检）\n"
            "- 工业现场光照与工装影响\n"
            "- 实验室光学与用电安全\n"
        ),
        "06_resources/实验室设备清单.txt": (
            "实验室设备清单（4.6.1）\n"
            "- USB/工业相机、镜头、标定板\n"
            "- 环形/条形光源、遮光罩\n"
            "- 实验用 PC（预装 OpenCV）\n"
            "- 简易传送带或固定工装台\n"
            "- 防静电手环、常用连接线\n"
        ),
        "06_resources/实验室安全须知.txt": (
            "实验室安全须知\n"
            "1. 禁止直视强光/激光类光源。\n"
            "2. 相机与光源固定牢靠，防止倾倒。\n"
            "3. 用电设备先断电再接线。\n"
            "4. 下课关闭光源与采集软件，复位工位。\n"
            "对应关注：实验室条件与安全管理（4.6.1）。\n"
        ),
        f"03_course/课程大纲_{course}.pdf": _pdf(
            [
                (
                    f"{course} · 课程大纲",
                    [
                        "## 课程信息",
                        "新建实验课，学分 2，面向电子信息与人工智能方向。",
                        "## 课程目标",
                        "- 完成相机标定与图像采集。",
                        "- 使用 OpenCV 等现代工具（4.3.5）。",
                        "- 设计对比实验并解释误差（4.3.4）。",
                        "- 完成视觉检测综合项目（4.4.4）。",
                        "## 考核",
                        "预习 + 操作 + 项目报告 + 安全。报告须含原始样例与指标表。",
                    ],
                )
            ]
        ),
    }
    return _write_zip_utf8(out, files)


if __name__ == "__main__":
    p = build_mv_lab_teacher_zip()
    alias = ROOT / "storage" / "demos" / "MV_image_processing_lab_teacher_pack.zip"
    alias.write_bytes(p.read_bytes())
    print(p)
    print(alias)
    print("size", p.stat().st_size)
