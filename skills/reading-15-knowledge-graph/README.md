# Reading 15 — Provenance-Scoped Literature Knowledge Graph (`阅读15｜文献知识图谱构建`)

面向科研文献阅读与知识图谱构建任务的 Skill 包（Skill 名称：`provenance-scoped-literature-graph`），用于在单篇或多篇文献语境下抽取证据支撑的实体、有向关系与适用条件，并利用确定的图谱校验与查询脚本执行实体消歧检索、单跳条件过滤与受控跨文献两跳路径查询。

## 核心能力与质量目标

- **抽得准**：只抽取原文明确存在的科研对象、表征与实验结论，所有节点与边均绑定 `source_id`、`paragraph_id`、`quote` 精确摘录，并对数字边界（如 `5 mg` 与 `15 mg`/`0.5 mg`）严格校对。
- **连得对**：保持 `(subject, predicate, object)` 有向性与实验适用条件（`conditions`），避免因果颠倒或脱离条件泛化。
- **对得齐**：区分跨文献共享概念（`scope: "concept"`）与单篇论文实验实例（`scope: "<source_id>"`），保证别名必须有原文摘录支撑，并妥善识别同名冲突（`ambiguous`）。
- **查得到、回得去**：通过 `scripts/query_graph.py` 验证图谱并输出 `matched`/`ambiguous`/`no_match` 查询结果、`source_coverage` 文献覆盖统计及原文回溯依据。

## 目录结构

| 文件 | 用途 |
| :--- | :--- |
| `SKILL.md` | 核心 Skill 规范、四大质量准则、图谱 Schema、工作流与红线约束 |
| `workflow.md` | `query_graph.py` 命令行快速参考、`graph.json` 骨架模板与自检清单 |
| `README.md` | Skill 包简介、目录说明、运行环境与能力边界 |
| `GITHUB_URL.txt` | 对应的 GitHub 仓库目录与 `SKILL.md` 公开链接 |
| `scripts/query_graph.py` | 确定性图谱校验与查询脚本（支持节点检索、单边过滤与两跳路径查询） |

## 运行环境要求

- Python 3.9+ 标准库（`argparse`、`json`、`re`、`pathlib`），无需额外第三方依赖。

## GitHub 仓库地址

- Skill 目录：https://github.com/yanyihang621-art/buct-playground-skills/tree/main/skills/reading-15-knowledge-graph
- `SKILL.md`：https://github.com/yanyihang621-art/buct-playground-skills/blob/main/skills/reading-15-knowledge-graph/SKILL.md
