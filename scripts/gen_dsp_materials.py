# -*- coding: utf-8 -*-
"""为「数字信号处理」生成：
1) 教师端静态材料（写入 teacher_material，供打包）
2) 外部「标准材料」测试 ZIP（认证端/教师导入用）
3) 可选：立即打一包教师认证 ZIP 到 ready_to_submit
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from accreditation_agent.auth_db import ensure_auth_tables
from accreditation_agent.db import ROOT, connect
from accreditation_agent.package_handoff import build_course_accred_package
from accreditation_agent.teacher_api import _ensure_material_size_col

COURSE_ID = "CRS-c21aa6f7df"
TEACHER_USERNAME = "teacher3"
OUT_DIR = ROOT / "storage" / "ready_to_submit"
DEMOS = ROOT / "storage" / "demos"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _txt(title: str, body: str) -> bytes:
    return f"{title}\n{'=' * len(title)}\n\n{body.strip()}\n".encode("utf-8")


MATERIALS = [
    (
        "03_course",
        "课程大纲_数字信号处理.txt",
        "数字信号处理 · 课程大纲",
        """课程类型：实验课（含理论与上机）
学分：2
适用专业：电子信息类 / 通信工程

课程目标：
1. 掌握采样定理、DFT/FFT 与频谱分析基本方法；
2. 能设计并验证 FIR/IIR 数字滤波器；
3. 能规范记录实验数据并撰写实验报告，支撑形成性评价。

与毕业要求对应（示例）：
- 研究（4.3.4）：实验设计、数据处理与结论；
- 现代工具（4.3.5）：MATLAB/Python、示波器/信号源仿真；
- 实验课程（4.4.4）：独立实验学时与项目训练。
""",
    ),
    (
        "03_course",
        "课程目标与评价_数字信号处理.txt",
        "课程目标与评价方案",
        """评价构成：
- 预习与到课 20%
- 实验操作与数据 40%
- 实验报告 30%
- 思考题与改进建议 10%

达成判定：报告结构完整、数据可复核、分析与结论对应实验目的。
布置作业须与实验项目对齐，采信样本进入认证课程包 07_assignments。
""",
    ),
    (
        "04_experiments",
        "实验指导书_采样与FFT.txt",
        "实验一：采样与 FFT 频谱分析",
        """实验目的：验证采样定理，掌握 FFT 频率分辨率。
器材：台式计算机；MATLAB 或 Python（NumPy/SciPy）。
步骤概要：生成正弦+噪声 → FFT → 标注主峰 → 对比理论频率。
考核点：频率误差、波形记录、误差来源说明。
""",
    ),
    (
        "04_experiments",
        "实验指导书_数字滤波器.txt",
        "实验二：FIR/IIR 数字滤波器设计",
        """实验目的：窗函数法设计低通 FIR，对比滤波前后频谱。
步骤概要：设定 fc → 设计滤波器 → 滤波 → 通带/阻带指标记录。
考核点：指标表、频谱对照图说明、参数选择理由。
""",
    ),
    (
        "05_knowledge",
        "知识点清单_数字信号处理.txt",
        "知识点清单",
        """- 采样定理与混叠
- DFT/FFT 与频率分辨率 Δf=fs/N
- 窗函数与频谱泄漏
- FIR/IIR 滤波器结构与指标
- SNR 估计与误差分析
""",
    ),
    (
        "06_resources",
        "实验室与软件资源_数字信号处理.txt",
        "实验室与工具资源",
        """硬件：计算机机房；可选信号发生器/音频采集。
软件：MATLAB 或 Python；示波器仿真工具。
安全：用电安全、数据备份；禁止提交无关充数材料。
""",
    ),
    (
        "01_outcomes",
        "毕业要求支撑说明_数字信号处理.txt",
        "毕业要求支撑说明",
        """本课重点支撑「研究」「现代工具」「实验课程」相关二级条款。
证据链：课程大纲 → 实验指导书 → 布置说明 → 采信学生报告。
""",
    ),
]


EXTERNAL_ZIP_FILES = {
    "README.txt": (
        "外部标准材料包（测试用）· 数字信号处理\n"
        "用途：教师端可导入到材料库；或认证端按「补充」导入已有课。\n"
        "课程名：数字信号处理\n"
        "建议导入模式：补充到 CRS-c21aa6f7df\n"
    ),
    "meta.json": json.dumps(
        {
            "name": "数字信号处理",
            "course_id": COURSE_ID,
            "course_type": "lab",
            "year_term": "2025-2026-1",
            "program_id": "PROG-DEMO-EE",
            "_comment": "外部标准材料测试包",
        },
        ensure_ascii=False,
        indent=2,
    ),
    "03_course/外部标准_课程教学大纲补充.txt": (
        "【外部标准材料】数字信号处理教学大纲补充条款\n"
        "补充形成性评价细则与实验学时分配表，供认证对照。\n"
    ),
    "04_experiments/外部标准_实验项目一览.txt": (
        "实验项目一览（外部标准）：\n"
        "1. 采样与频谱分析\n"
        "2. 数字滤波器设计与验证\n"
        "3. 综合应用：噪声抑制案例\n"
    ),
    "06_resources/外部标准_设备清单.txt": (
        "设备清单（外部标准）：计算机、可选采集卡、仿真软件授权说明。\n"
    ),
    "standards/4.3.4/研究能力佐证说明.txt": (
        "条款 4.3.4 研究：本课通过 FFT/滤波实验训练问题分析与结论表述。\n"
    ),
    "standards/4.3.5/现代工具佐证说明.txt": (
        "条款 4.3.5 现代工具：MATLAB/Python 与仿真工具使用记录。\n"
    ),
    "standards/4.4.4/实验课程佐证说明.txt": (
        "条款 4.4.4 实验课程：独立实验学时与报告评价方案。\n"
    ),
}


def seed_teacher_materials(conn, teacher_id: str, course_id: str) -> list[str]:
    _ensure_material_size_col(conn)
    created = []
    base = ROOT / "storage" / "teacher_materials" / course_id / teacher_id
    base.mkdir(parents=True, exist_ok=True)
    now = _now()
    for slot, fname, title, body in MATERIALS:
        # skip if same file_name already exists for this teacher/course
        exists = conn.execute(
            """SELECT material_id FROM teacher_material
               WHERE course_id=? AND teacher_id=? AND file_name=?""",
            (course_id, teacher_id, fname),
        ).fetchone()
        if exists:
            created.append(f"skip:{fname}")
            continue
        mid = f"MAT-{uuid.uuid4().hex[:12]}"
        rel = Path("storage") / "teacher_materials" / course_id / teacher_id / f"{mid}_{fname}"
        abs_path = ROOT / rel
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        blob = _txt(title, body)
        abs_path.write_bytes(blob)
        conn.execute(
            """INSERT INTO teacher_material
               (material_id, course_id, teacher_id, slot, file_name, storage_path,
                file_size, note, created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                mid,
                course_id,
                teacher_id,
                slot,
                fname,
                str(rel).replace("\\", "/"),
                len(blob),
                "演示静态材料·数字信号处理",
                now,
            ),
        )
        created.append(fname)
    conn.commit()
    return created


def write_external_zip() -> Path:
    import zipfile

    DEMOS.mkdir(parents=True, exist_ok=True)
    out = DEMOS / "dsp_standard_materials_test.zip"
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in EXTERNAL_ZIP_FILES.items():
            data = content.encode("utf-8") if isinstance(content, str) else content
            zf.writestr(name.replace("\\", "/"), data)
    return out


def main() -> None:
    conn = connect(ROOT / "storage" / "lab_graph.db")
    ensure_auth_tables(conn)
    course = conn.execute(
        "SELECT * FROM course WHERE course_id=?", (COURSE_ID,)
    ).fetchone()
    if not course:
        raise SystemExit(f"找不到课程 {COURSE_ID}")
    teacher = conn.execute(
        "SELECT * FROM app_user WHERE username=? AND role='teacher'",
        (TEACHER_USERNAME,),
    ).fetchone()
    if not teacher:
        raise SystemExit(f"找不到教师 {TEACHER_USERNAME}")

    mats = seed_teacher_materials(conn, teacher["user_id"], COURSE_ID)
    print("materials:", mats)

    ext = write_external_zip()
    print("external_zip:", ext)

    built = build_course_accred_package(conn, teacher["user_id"], COURSE_ID)
    if not built.get("ok"):
        raise SystemExit(built)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / built["filename"]
    out.write_bytes(built["bytes"])
    # 固定别名方便找
    alias = OUT_DIR / "DSP_teacher3_accred_package.zip"
    alias.write_bytes(built["bytes"])
    print("accred_zip:", out)
    print("alias:", alias)
    print("size:", built["size"])
    print("counts:", built.get("pack_info", {}).get("counts"))


if __name__ == "__main__":
    main()
