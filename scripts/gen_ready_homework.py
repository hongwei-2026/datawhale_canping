# -*- coding: utf-8 -*-
"""生成一份可直接在学生端提交的演示实验报告 Word。"""
from __future__ import annotations

from pathlib import Path

from accreditation_agent.auth_db import ensure_auth_tables
from accreditation_agent.db import connect
from accreditation_agent.report_template import markdown_to_docx_bytes
from accreditation_agent.student_api import build_filename_example, list_assignments_for_student

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "storage" / "ready_to_submit"

FILLED_MD = """# 通用实验报告

**课程名称**：电子电路2

**实验名称**：电子电路2实验手册 · 实验报告

**实验班级**：演示班

**姓　　名**：演示学生

**学　　号**：20260001

**实验日期**：2026年08月04日

**指导教师**：演示教师

**实验成绩**：

---

## 一、实验目的

1、掌握 RC 振荡与放大电路的基本原理，理解频率、增益与反馈的关系。

2、熟练使用示波器、信号源与万用表，规范完成电路搭建与参数测量。

3、通过实测验证理论计算，提升数据处理与问题分析能力。

4、观察波形失真、起振过程等现象，总结调试规律。

5、按《通用实验报告模板》规范撰写实验报告。

## 二、实验环境与器材

### 1、硬件环境

台式计算机、数字示波器、函数信号发生器、直流稳压电源、面包板、电阻电容若干、运算放大器芯片。

### 2、软件环境

Windows 10；可选：Multisim / LTspice 做仿真对照。

### 3、实验耗材

杜邦线、面包板跳线；无化学试剂。

## 三、实验原理

本实验以运放构成的 RC 振荡与放大电路为核心：利用正反馈满足起振条件产生近似正弦波，
通过反馈网络与时间常数决定振荡频率；放大级增益由反馈电阻比决定。
理论频率可按 f ≈ 1/(2πRC) 估算，实测时对比示波器读数与计算值，分析误差来源（元件公差、负载效应、电源噪声）。

## 四、实验内容与步骤

结合课程实验手册，按下列顺序完成：

**步骤1：实验前期准备**

检查电源极性与限流，确认示波器探头已校准；在面包板上按原理图摆放元器件。

**步骤2：核心实验操作**

1、按手册连接振荡级与反馈网络，核对 R、C 取值。

2、上电后用示波器观察输出是否起振，必要时微调反馈电阻。

3、接入放大级，测量不同输入幅度下的输出峰峰值与失真情况。

**步骤3：数据采集与现象记录**

记录振荡频率、峰峰值、电源电压；保存 2～3 组波形截图说明。

**步骤4：实验收尾工作**

断电、拆线、整理元器件，备份测量数据表。

## 五、实验数据与实验现象

### 1、实验数据记录

|实验序号|实验参数|实测数据|理论数据|备注|
|---|---|---|---|---|
|1|R=10kΩ, C=0.1μF|f≈152 Hz|f≈159 Hz|误差约 4%|
|2|放大增益设定≈10|增益≈9.6|10|轻度负载效应|
|3|电源 ±12V|纹波 < 20 mV|—|正常|

### 2、实验现象/运行结果

上电约 1～2 秒后稳定起振，波形接近正弦；增大反馈过强时出现削顶失真，减小反馈后恢复。

## 六、实验结果分析

实测频率略低于理论值，主要来自电容公差与面包板分布电容。增益略低与输出负载及运放有限带宽有关。
整体现象与原理一致，说明电路搭建正确；后续可换精密电容并缩短连线以降低误差。

## 七、实验结论

完成本次电子电路实验：掌握了 RC 振荡与放大的调试方法，能用示波器完成频率与增益测量，
并按模板完成报告。仍需加强失真判定与误差来源表述。

## 八、问题与建议

面包板接触偶发不稳，建议实验课提供焊板或更短跳线；手册可补充「起振失败排查」一页。

## 九、参考文献

[1] 课程《电子电路2》实验手册（校内讲义）
[2] 童诗白, 华成英. 模拟电子技术基础.
"""


def main() -> None:
    conn = connect(ROOT / "storage" / "lab_graph.db")
    ensure_auth_tables(conn)
    user = conn.execute("SELECT * FROM app_user WHERE username='student'").fetchone()
    if not user:
        raise SystemExit("找不到演示账号 student")

    items = list_assignments_for_student(conn, user["user_id"])
    target = None
    for a in items:
        title = a.get("title") or ""
        if "预习" in title and "报告" not in title:
            continue
        target = a
        break
    if not target:
        raise SystemExit("没有可交的实验报告类布置")

    course = target.get("course_name") or "课程"
    title = target.get("title") or "实验报告"
    hint = build_filename_example(
        display_name=user["display_name"] or "演示学生",
        username=user["username"],
        course_name=course,
        assignment_title=title,
    )
    fname = hint["example"]
    # 正文封面与选定课程对齐
    md = FILLED_MD.replace("电子电路2", course, 1).replace(
        "电子电路2实验手册 · 实验报告", title, 1
    )
    blob = markdown_to_docx_bytes(
        md,
        course_name=course,
        experiment_name=title,
        student_name=user["display_name"] or "演示学生",
    )
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / fname
    out.write_bytes(blob)
    # 再写一份固定英文旁路名，方便资源管理器定位
    side = OUT_DIR / "SUBMIT_ME_lab_report.docx"
    side.write_bytes(blob)
    print("assignment_id:", target["assignment_id"])
    print("course:", course)
    print("title:", title)
    print("file:", out)
    print("alias:", side)
    print("size:", len(blob))


if __name__ == "__main__":
    main()
