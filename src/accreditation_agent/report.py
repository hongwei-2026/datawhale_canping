from __future__ import annotations

import json
from pathlib import Path


SEVERITY_ORDER = {
    "不合规": 0,
    "机制不完整": 1,
    "材料缺口": 2,
    "弱支撑": 3,
    "达成证据不足": 4,
    "通过": 9,
}


def render_markdown(result: dict) -> str:
    s = result["summary"]
    findings = result["findings"]
    clauses = result.get("clauses", {})

    lines = [
        f"# 分析报告：{s['course_name']}（{s['course_id']}）",
        "",
        "## 总览",
        "",
        f"- **总体结论**：{s['overall']}",
        f"- **标准版本**：{s['standard_version']}",
        f"- **权重方案**：{s['profile_id']}（{s['profile_scene']} / {s['profile_version']}）",
        f"- **规则通过**：{s['passed']} / {s['total_rules']}",
        f"- **问题项**：{s['failed']}",
        f"- **分析时间**：{s['created_at']}",
        f"- **运行编号**：{result['run_id']}",
        "",
        "> 输出范式：分析结论先行 + 标准条款溯源 + 分析过程 + 权重贡献 + 改进建议",
        "",
        "## 结论明细",
        "",
    ]

    ordered = sorted(
        findings,
        key=lambda f: (SEVERITY_ORDER.get(f["severity"], 5), f["rule_id"]),
    )

    for f in ordered:
        status = "PASS" if f["passed"] else "FAIL"
        lines.extend(
            [
                f"### [{status}] {f['rule_id']} {f.get('title', '')}",
                "",
                f"1. **结论**：{f['conclusion']}",
                f"2. **依据条款**：{', '.join(f['bind_clauses'])}",
            ]
        )
        for cid in f["bind_clauses"]:
            c = clauses.get(cid)
            if c:
                lines.append(f"   - `{cid}` {c['title']}：{c['text']}")
        lines.extend(
            [
                f"3. **分析过程**：{f['process']}",
                f"4. **标准贡献权重**：{f['weight_contribution']}",
                f"5. **改进建议**：{f['suggestion']}",
                "",
            ]
        )

    return "\n".join(lines)


def write_report(result: dict, out_path: Path | str) -> Path:
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    md = render_markdown(result)
    path.write_text(md, encoding="utf-8")
    json_path = path.with_suffix(".json")
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
