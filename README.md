# 工程认证智能体（实验教学方向）MVP

标准驱动的实验教学合规分析原型，对应仓库文档：

- `../题目方向.md`
- `../项目架构.md`
- `../工程认证标准设计.md`

## 已实现

1. **分析基准层**：CEEAA-2024 条款 / 术语 / 证据类型 / EXP 规则 / 权重方案种子数据  
2. **数据底座层**：SQLite 关系模型 + 课程分层目录导入  
3. **核心分析层**：EXP-01～EXP-10 规则引擎，输出「结论 + 条款溯源 + 过程 + 权重 + 建议」  
4. **测试验证层**：`demo_complete`（较完备）与 `demo_gap`（故意留空）示例课程  

> AI 智能体语义增强层尚未接入；当前为规则引擎主干。

## 快速开始

```bash
cd accreditation-agent
# 浏览工程认证标准（网站）
python -m accreditation_agent serve
# 浏览器打开 http://127.0.0.1:8765/
```

导入真实实验资料并查看课程关联：

```bash
$env:PYTHONPATH = "src"
python -m accreditation_agent import-labs
python -m accreditation_agent show-course 单片机基础
```

浏览统一网站（工程标准 + 关系数据库 + 有向追溯）：

```bash
python -m accreditation_agent serve-app --port 8768
# http://127.0.0.1:8768/
```

追溯规则：
- ↑ 向上：课程/实验 → 毕业要求 → **工程标准（终点）**
- ↓ 向下：工程标准 → 毕业要求 → 课程/实验 → **佐证文件（终点）**
- 禁止同层横跳与循环下钻；面包屑可回溯

若需 DeepSeek 白话解释（可选），请自行设置环境变量 `DEEPSEEK_API_KEY`（不要把 key 写进仓库）。

图谱库文件：`storage/lab_graph.db`

分析演示：

```bash
python -m accreditation_agent demo
```

常用命令：

```bash
# 初始化库并导入标准
python -m accreditation_agent init

# 查看标准条款
python -m accreditation_agent show-standards

# 导入课程目录
python -m accreditation_agent import-course data/samples/courses/demo_complete

# 分析并生成报告
python -m accreditation_agent analyze demo_complete
```

报告默认写入 `storage/reports/<course_id>.md` 与同名 `.json`。

## 课程目录规范

```text
<course_root>/
  meta.json              # 课程元数据、毕业要求、技能、学分
  links.json             # 实体关联（实验→毕业要求等）
  01_outcomes/           # 毕业要求能力材料
  02_skills/             # 技能
  03_course/             # 大纲/课程目标/达成评价
  04_experiments/<id>/   # 各实验项目材料
  05_knowledge/          # 知识点
  06_resources/          # 实验室/安全/工具
  07_assignments/        # 学生作业与报告
```

文件名关键词会影响自动打标（如「指导书」「安全」「达成评价」「软件」），供规则引擎识别证据类型。

## 标准依据

默认标准版本：`CEEAA-2024`  
官方文本：https://www.ceeaa.org.cn/gcjyzyrzxh/xwdt/tzgg56/677023/2024120114575853318.pdf
