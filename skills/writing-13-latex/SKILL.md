---
name: writing-13-latex
description: "Author or revise editable LaTeX manuscripts from scientific materials, migrate drafts into journal/conference templates, diagnose multi-file TeX/BibTeX/Biber root-cause build errors, fix wide tables and math delimiters, verify source-to-PDF row/value grounding, and deliver reproducible source projects with rendered previews. Triggers: LaTeX, 编译错误, 期刊模板, 数学公式, 三线表, BibTeX, Biber, XeLaTeX, reproducible build."
---

# LaTeX 写作与可复现编译（writing-13-latex）

目标：**用 ≤ 18 次工具调用**完成工程诊断、源码撰写/模板迁移/根因修复、多遍编译收敛、科学数值与版面核验及可复现交付。脚本负责材料解析、字体/宏包探测、日志堆栈追踪、安全隔离编译、裁切审计与契约打包；**科学改写、模板适配、公式表格重构与证据报告由你完成**。

## Workflow

1. **解析材料、探测环境、初编基线并写早落盘骨架**（第 1 步即写 `/app/output/result.json`）
   ```bash
   export PYTHONDONTWRITEBYTECODE=1
   S="${SKILL_DIR:-/skills/weekly-skill}"
   [ -f "$S/scripts/prepare.py" ] || S=/app/submission
   python3 "$S/scripts/prepare.py" --input /input --case /input/case.json --work /app/work/w13 --out /app/output
   ```
   - 通读 `/app/work/w13/case_brief.md`（完整 `task.md`、`output_contract` 树、工程入口、`build_cwd`、字体/缺失宏包、基线根因、材料阅读路径）及 `/app/work/w13/answer_template.json`。
   - 原稿保存在 `/app/work/w13/baseline/`；**所有编辑仅在 `/app/work/w13/project/` 进行**（仅修改目标章节文件，保持未改动文件逐字节无损）。

2. **按需查看错误上下文、系统字体/宏包与材料原文**
   - `find.py --errors` / `--project` / `--fonts "Noto|Serif"` / `--pkg ctex.sty booktabs.sty` / `--material "Table"` / `--render-page PDF PAGE`。

3. **在 `/app/work/w13/project/` 完成写作/迁移/修复与规范核对**
   - **模板与占位符**：保留 `.cls`/`.sty`、作者宏与结构；替换全部 `Your Paper Title`/`Firstname Lastname`/`[INSERT ... HERE]`，匿名评审则保留匿名；严守原实验有效数字、单位与条件。
   - **排版与包序严格规范**：
     - **跨页表宽**。以表格所在位置的 `\linewidth` 为准，先扣除留白，再分给各列。普通三列共有六份 `\tabcolsep`，单侧写 `@{}` 时为五份，两侧都写时为四份。例如普通三列等宽可各用 `p{\dimexpr(\linewidth-6\tabcolsep)/3\relax}`。竖线、自定义列和插入文字另占宽度。保留有意义的间隔与表头，复编后核对末列、单位及分页续表。
     - **`apa7` `man` 排版对齐与宏包顺序**：`\documentclass[man,...]{apa7}` 默认左对齐 ragged-right，需按需求通过 `ragged2e` `\justifying` 恢复两端对齐；`xurl` 必须加载在 `hyperref` 之后；`biblatex` 下用 `\citet`/`\citep` 时必须开启 `natbib=true`。
     - **中文 XeLaTeX**：必须配合 `xeCJK` 并在 `\setCJKmainfont` 中选用 `find.py --fonts` 实测已安装字体；替代商业字体须在 `uncertainties` 如实说明。
   - **期刊随稿文献表**。若传统 BibTeX 稿件只有与主文件同名的成品 `.bbl`，保留它，核对最终 PDF 的引文和对应条目，并说明重建文献表仍缺原始数据库。有可用的 `.bib` 时用原库重建，校对新增或修改的引文。
   - **快速迭代编译**（不污染源码目录）：`python3 "$S/scripts/compile_check.py" --work /app/work/w13 --apply-lint`。

4. **编写证据报告并执行最终核验与契约打包**（最多修复 2 轮）
   - 在 `/app/work/w13/report.json` 填写 `source_mapping`（含非相邻视觉行 `pdf_row`；若原材料未提供某条全文证据，设 `"source_status": "source_missing"` 附说明记入 Advisory，绝不编造摘录）、`task_checks`、`change_records`、`uncertainties`、`artifact_exports`、`contract_values`（或写 `answer.json`）。
   - 执行最终构建：`python3 "$S/scripts/finalize.py" --case /input/case.json --work /app/work/w13 --out /app/output --verify-repro`。
   - **Blocking vs Advisory 分层**：编译报错、未解析 `??`/cite/ref、正文/表格边界裁切、`unconfirmed_anchor` 证据失实、残余占位符、复编失败与契约错误为 **Blocking**（必须清零）；`longtable_tabcolsep_overflow`/`xurl_before_hyperref` 等样式提醒与 `source_missing` 属于 **Advisory**，不把完整产物误降为 `partial`。

## Validation Checklist

1. **Zero Compile Errors & Unresolved**：指定引擎编译 `error_count == 0`，渲染 PDF 无 `??`/`[?]`。
2. **Layout & Minimal-Diff Integrity**：`clipped_pages == []`、遵循 `longtable`/包序规范、`diff_integrity` 确认未改文件完整保留。
3. **6-State Source Grounding**：`source_mapping` 与 `pdf_row` 实定位通过（区分 `verified_exact_match`/`agent_extracted` 与 `source_missing`/`not_checked`/`unconfirmed_anchor`）。
4. **Reproducible & Contract Valid**：`build_repro.sh` 干净目录复编一致、PNG 预览就绪，完全契合 `output_contract`（含封闭 schema）。

## Budget Guardrail

- 预算 **900 秒 / 64 次请求 / 16K 输出**：接近 40 次调用或 600 秒时立即执行 `finalize.py` 交付当前结果与诚实 `partial` 诊断。
