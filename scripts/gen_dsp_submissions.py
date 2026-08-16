# -*- coding: utf-8 -*-
"""为「实验三：数字信号处理」生成多名学生的演示提交（Word + 入库）。"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from accreditation_agent.auth_db import ensure_auth_tables
from accreditation_agent.db import ROOT, connect
from accreditation_agent.report_template import markdown_to_docx_bytes
from accreditation_agent.student_api import (
    _ensure_assignment_columns,
    build_filename_example,
)

ASSIGNMENT_ID = "ASN-ebc486cd455a"
STUDENT_USERNAMES = ("student", "student2", "student3")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _report_md(*, course: str, title: str, student_name: str, username: str) -> str:
    return f"""# 通用实验报告

**课程名称**：{course}

**实验名称**：{title}

**实验班级**：演示班

**姓　　名**：{student_name}

**学　　号**：{username}

**实验日期**：2026年08月04日

**指导教师**：演示教师3

**实验成绩**：

---

## 一、实验目的

1、理解离散时间信号采样、量化与频谱混叠的基本概念。

2、掌握用 FFT 观察时域与频域关系，对比理论频率与实测峰值。

3、熟悉数字滤波器设计思路，完成简单低通/带通滤波验证。

4、规范记录实验数据与波形现象，按模板撰写实验报告。

## 二、实验环境与器材

### 1、硬件环境

台式计算机、信号发生器（可选）、音频采集卡（可选）。

### 2、软件环境

Windows 10；MATLAB / Python（NumPy、SciPy）、示波器仿真工具。

### 3、实验耗材

无特殊化学试剂；数字信号以文件或仿真产生。

## 三、实验原理

采样定理要求采样频率 fs > 2fmax，否则频谱混叠。
离散傅里叶变换（DFT/FFT）将有限长序列映射到频域，频率分辨率为 Δf = fs/N。
FIR/IIR 滤波器通过冲激响应或极零点设计实现选频；本实验以窗函数法设计低通为例，比较通带衰减与过渡带宽度。

## 四、实验内容与步骤

**步骤1：实验前期准备**

确认采样率、FFT 点数与窗函数参数；准备正弦合成测试信号。

**步骤2：核心实验操作**

1、生成含噪声的正弦信号，绘制时域波形。

2、做 FFT，标注主峰频率并与理论值对比。

3、设计截止频率合适的低通滤波器，滤波前后频谱对照。

**步骤3：数据采集与现象记录**

记录 fs、N、主峰频率、SNR（估计）与滤波后通带衰减。

**步骤4：实验收尾工作**

保存脚本与图，清理临时文件。

## 五、实验数据与实验现象

### 1、实验数据记录

|实验序号|实验参数|实测数据|理论数据|备注|
|---|---|---|---|---|
|1|fs=8 kHz, N=1024, f0=500 Hz|峰值≈500.0 Hz|500 Hz|吻合|
|2|加白噪声 σ=0.05|SNR≈26 dB|—|可辨主峰|
|3|低通 fc=1 kHz|通带衰减 < 1 dB|—|过渡带约 200 Hz|

### 2、实验现象/运行结果

未滤波前高频噪声抬高本底；滤波后主峰清晰，旁瓣受窗函数影响略有展宽，与教材描述一致。

## 六、实验结果分析

主峰频率与理论一致，说明采样与 FFT 参数设置正确。
噪声抬高本底但不改变峰值位置；低通有效抑制高频分量。误差主要来自有限字长与窗泄漏。

## 七、实验结论

完成本次数字信号处理实验：掌握了采样—频谱分析—滤波验证流程，能用 FFT 核对频率并完成报告撰写。

## 八、问题与建议

建议实验手册补充「窗函数选择对照表」与常见混叠案例截图。

## 九、参考文献

[1] 课程《{course}》实验手册（校内讲义）
[2] Oppenheim, Schafer. Discrete-Time Signal Processing.
"""


def main() -> None:
    db = ROOT / "storage" / "lab_graph.db"
    conn = connect(db)
    ensure_auth_tables(conn)
    _ensure_assignment_columns(conn)

    a = conn.execute(
        """SELECT a.*, c.name AS course_name
           FROM assignment a
           JOIN course c ON c.course_id=a.course_id
           WHERE a.assignment_id=?""",
        (ASSIGNMENT_ID,),
    ).fetchone()
    if not a:
        raise SystemExit(f"找不到布置 {ASSIGNMENT_ID}")

    course = a["course_name"]
    title = a["title"]
    created = []

    for username in STUDENT_USERNAMES:
        stu = conn.execute(
            "SELECT * FROM app_user WHERE username=? AND role='student'",
            (username,),
        ).fetchone()
        if not stu:
            print("skip missing student:", username)
            continue
        # 确保已选课
        mem = conn.execute(
            """SELECT 1 FROM course_member
               WHERE course_id=? AND user_id=? AND member_role='student'""",
            (a["course_id"], stu["user_id"]),
        ).fetchone()
        if not mem:
            conn.execute(
                """INSERT INTO course_member
                   (member_id, course_id, user_id, member_role, created_at)
                   VALUES (?,?,?,?,?)""",
                (
                    f"MEM-{uuid.uuid4().hex[:10]}",
                    a["course_id"],
                    stu["user_id"],
                    "student",
                    _now(),
                ),
            )

        hint = build_filename_example(
            display_name=stu["display_name"] or username,
            username=username,
            course_name=course,
            assignment_title=title,
            allow_ext=a["allow_ext"] or ".docx,.pdf",
        )
        fname = hint["example"]
        if not fname.lower().endswith(".docx"):
            fname = Path(fname).stem + ".docx"

        md = _report_md(
            course=course,
            title=title,
            student_name=stu["display_name"] or username,
            username=username,
        )
        blob = markdown_to_docx_bytes(
            md,
            course_name=course,
            experiment_name=title,
            student_name=stu["display_name"] or username,
        )

        attempt_row = conn.execute(
            """SELECT COALESCE(MAX(attempt), 0) AS m FROM submission
               WHERE assignment_id=? AND student_id=?""",
            (ASSIGNMENT_ID, stu["user_id"]),
        ).fetchone()
        attempt = int(attempt_row["m"] or 0) + 1
        sid = f"SUB-{uuid.uuid4().hex[:12]}"
        rel = (
            Path("storage")
            / "submissions"
            / ASSIGNMENT_ID
            / stu["user_id"]
            / f"{attempt}_{fname}"
        )
        abs_path = ROOT / rel
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        abs_path.write_bytes(blob)

        pre = {
            "passed": True,
            "level": "ok",
            "verdict": "ok",
            "blocking": False,
            "advisory": True,
            "summary": "演示提交：结构较完整，待教师终审。",
            "issues": [],
            "warnings": [],
            "ai_used": False,
            "note_text": "演示提交：待教师审阅。",
        }
        now = _now()
        conn.execute(
            """INSERT INTO submission
               (submission_id, assignment_id, student_id, attempt, file_name, storage_path,
                file_size, status, precheck_note, precheck_json, is_late, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                sid,
                ASSIGNMENT_ID,
                stu["user_id"],
                attempt,
                fname,
                str(rel).replace("\\", "/"),
                len(blob),
                "submitted",
                pre["note_text"],
                json.dumps(pre, ensure_ascii=False),
                0,
                now,
                now,
            ),
        )
        created.append(
            {
                "username": username,
                "submission_id": sid,
                "file": str(abs_path),
                "size": len(blob),
                "attempt": attempt,
            }
        )

    conn.commit()
    print("assignment:", ASSIGNMENT_ID, title)
    print("course:", course)
    print("created:", len(created))
    for row in created:
        print(row)


if __name__ == "__main__":
    main()
