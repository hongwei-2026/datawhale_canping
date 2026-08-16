"""工程认证视角的材料缺口清单（给人看，不堆目录名）。"""

from __future__ import annotations

from typing import Any

# 能力链槽位 → 人话材料名 + 关联条款 + 建议补什么文件
SLOT_GUIDE: dict[str, dict[str, str]] = {
    "03_course": {
        "name": "课程大纲 / 课程目标 / 考核办法",
        "clauses": "4.7.1（课程评价）、4.4（课程体系）",
        "suggest": "建议补充：教学大纲 PDF、课程目标与毕业要求对应表、成绩评定办法。",
    },
    "04_experiments": {
        "name": "实验项目与实验指导书",
        "clauses": "4.4.4（工程实践）、4.3.4（研究）",
        "suggest": "建议补充：实验项目清单、每项实验的指导书（含目的/步骤/数据记录/结果分析）。",
    },
    "06_resources": {
        "name": "实验室条件、设备/软件与安全",
        "clauses": "4.6.1（师资与实验室等条件）、4.3.5（现代工具）",
        "suggest": "建议补充：设备清单、软件清单、实验室安全制度或安全教育记录。",
    },
    "07_assignments": {
        "name": "学生过程产出与形成性评价",
        "clauses": "4.1.3（学习过程跟踪）、4.7.1（课程评价）",
        "suggest": "建议补充：学生实验报告样本、过程考核记录、形成性评价评分表。",
    },
    "01_outcomes": {
        "name": "毕业要求 / 指标点对应说明",
        "clauses": "4.3（毕业要求）、4.4.1（对毕业要求的支撑）",
        "suggest": "建议补充：本课支撑哪些毕业要求的说明表（可简单一页）。",
    },
    "02_skills": {
        "name": "技能点说明",
        "clauses": "4.3 相关能力分解",
        "suggest": "建议补充：本课训练的技能清单（可选）。",
    },
    "05_knowledge": {
        "name": "知识点材料",
        "clauses": "4.3.1（工程知识）",
        "suggest": "建议补充：与实验相关的知识点讲义或预习材料（可选）。",
    },
}

CLAUSE_FILE_HINTS: list[dict[str, str]] = [
    {
        "clause_id": "4.4.4",
        "title": "工程实践（实验教学）",
        "need": "至少 1 份实验指导书 + 最好有学生实验报告",
        "slot": "04_experiments",
    },
    {
        "clause_id": "4.3.4",
        "title": "研究",
        "need": "含「数据记录/结果分析」的实验指导或分析说明；最好有学生报告",
        "slot": "04_experiments",
    },
    {
        "clause_id": "4.3.5",
        "title": "现代工具",
        "need": "仪器/软件清单或实验中写明使用的工具",
        "slot": "06_resources",
    },
    {
        "clause_id": "4.6.1",
        "title": "师资与实验室等条件",
        "need": "实验室介绍、设备清单或安全管理制度",
        "slot": "06_resources",
    },
    {
        "clause_id": "4.1.3",
        "title": "学习过程跟踪与形成性评价",
        "need": "学生报告样本或形成性评价评分表",
        "slot": "07_assignments",
    },
    {
        "clause_id": "4.7.1",
        "title": "课程评价与改进",
        "need": "课程大纲（含考核方式）+ 评价/评分材料",
        "slot": "03_course",
    },
]


def build_gap_checklist(classify_report: dict[str, Any] | None = None) -> dict[str, Any]:
    """根据本次分类结果，生成「缺什么文件、对应哪条标准」清单。"""
    summary = (classify_report or {}).get("summary") or {}
    present = set(summary.get("by_slot") or {})
    accepted = (classify_report or {}).get("accepted") or []

    have_files = {
        "syllabus": any(
            it.get("slot") == "03_course"
            and any(k in (it.get("path") or "") for k in ("大纲", "syllabus", "目标", "考核"))
            for it in accepted
        )
        or any(it.get("slot") == "03_course" for it in accepted),
        "lab_guide": any(it.get("slot") == "04_experiments" for it in accepted),
        "report": any(it.get("slot") == "07_assignments" for it in accepted),
        "resource": any(it.get("slot") == "06_resources" for it in accepted),
        "outcomes": any(it.get("slot") == "01_outcomes" for it in accepted),
    }

    missing_types: list[dict[str, str]] = []
    for slot, guide in SLOT_GUIDE.items():
        if slot not in present:
            level = "建议补" if slot in {"03_course", "04_experiments", "06_resources", "07_assignments"} else "可选"
            missing_types.append(
                {
                    "level": level,
                    "material": guide["name"],
                    "standard": guide["clauses"],
                    "action": guide["suggest"],
                }
            )

    clause_gaps: list[dict[str, str]] = []
    for h in CLAUSE_FILE_HINTS:
        slot = h["slot"]
        ok = slot in present
        # 细一点：4.4.4 要实验；4.1.3 要作业；4.7.1 要大纲类
        if h["clause_id"] == "4.4.4" and have_files["lab_guide"]:
            ok = True
        if h["clause_id"] == "4.1.3" and have_files["report"]:
            ok = True
        if h["clause_id"] == "4.7.1" and have_files["syllabus"]:
            ok = True
        if h["clause_id"] == "4.6.1" and have_files["resource"]:
            ok = True
        if h["clause_id"] in {"4.3.4", "4.3.5"} and have_files["lab_guide"]:
            # 有实验指导可部分覆盖，仍提示可加强
            clause_gaps.append(
                {
                    "status": "部分具备",
                    "clause": f"{h['clause_id']} {h['title']}",
                    "need": h["need"] + "（本次已有实验类材料，可再补数据分析章节/工具清单以加强）",
                }
            )
            continue
        if ok:
            clause_gaps.append(
                {
                    "status": "已覆盖",
                    "clause": f"{h['clause_id']} {h['title']}",
                    "need": f"本次已有相关材料。仍建议核对：{h['need']}",
                }
            )
        else:
            clause_gaps.append(
                {
                    "status": "缺材料",
                    "clause": f"{h['clause_id']} {h['title']}",
                    "need": h["need"],
                }
            )

    must = [m for m in missing_types if m["level"] == "建议补"]
    optional = [m for m in missing_types if m["level"] == "可选"]
    headline = (
        "本次关键材料较齐，可按下方「标准对照」做加强。"
        if not must
        else f"建议优先补齐 {len(must)} 类核心材料（见下表）；缺材料不等于禁止入库。"
    )

    return {
        "headline": headline,
        "missing_policy": {
            "allow_import": True,
            "block_on_missing": False,
            "headline": "缺材料可以入库，不会拦；相关条款达成指数会偏低。系统只建议补充，不是禁止提交。",
            "score_effect": "缺口条款通常停在 E0/E1，无法进入 E2（过程证据）。教师端收到分数后再补交，认证端再审。",
        },
        "missing_materials": must + optional,
        "clause_checklist": clause_gaps,
        "plain_tips": [
            "「缺材料」= 建议补，不是拒绝入库。没有也可以导入，但分数会低。",
            "补文件时用能看懂的名字，例如《实验指导书-测距.pdf》《学生报告样本.pdf》《设备与安全清单.pdf》。",
            "无法归类、与实验教学无关的文件建议拒绝；缺某一类佐证只影响对应条款分。",
        ],
    }
