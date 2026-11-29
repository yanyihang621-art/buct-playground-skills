---
name: writing-13-latex
description: "Author or revise editable LaTeX manuscripts from scientific materials, migrate drafts into journal/conference templates, diagnose multi-file TeX/BibTeX/Biber root-cause build errors, fix wide tables and math delimiters, verify source-to-PDF row/value grounding, and deliver reproducible source projects with rendered previews. Triggers: LaTeX, 编译错误, 期刊模板, 数学公式, 三线表, BibTeX, Biber, XeLaTeX, reproducible build."
---

# LaTeX 写作与可复现编译（writing-13-latex）

目标：**用 ≤ 18 次工具调用**完成工程诊断、源码撰写/模板迁移/根因修复、多遍编译收敛、科学数值与版面核验及可复现交付。脚本负责材料解析、系统字体/宏包探测、日志堆栈追踪、安全隔离编译、视觉裁切审计与契约打包；**科学改写、模板适配、公式表格重构与证据报告由你亲自完成**。

## Workflow

1. **解析材料、探测环境、初编基线并写早落盘骨架**（第 1 步即写保底 `/app/output/result.json`）
   ```bash
   export PYTHONDONTWRITEBYTECODE=1
   S="${SKILL_DIR:-/skills/weekly-skill}"
   [ -f "$S/scripts/prepare.py" ] || S=/app/submission
   python3 "$S/scripts/prepare.py" --input /input --case /input/case.json --work /app/work/w13 --out /app/output
   ```
   - **必读完整上下文**：通读 `/app/work/w13/case_brief.md`（未截断 `task.md`、精确 `output_contract` 树与指定文件名、工程入口与 `build_cwd`、系统可用字体/缺失宏包、基线编译根因、材料阅读稿路径）及 `/app/work/w13/answer_template.json`。
   - 原稿快照保存在 `/app/work/w13/baseline/`；**所有源码编辑只在 `/app/work/w13/project/` 进行**。再次运行 `prepare.py`（不加 `--reset`）会保留已改源码。

2. **按需查看错误上下文、系统字体/宏包与材料原文**
   ```bash
   python3 "$S/scripts/find.py" --work /app/work/w13 --errors
   python3 "$S/scripts/find.py" --work /app/work/w13 --project
   python3 "$S/scripts/find.py" --work /app/work/w13 --fonts "Noto|Serif|SimSun"
   python3 "$S/scripts/find.py" --work /app/work/w13 --pkg ctex.sty booktabs.sty
   python3 "$S/scripts/find.py" --work /app/work/w13 --material "Table|Selectivity"
   ```
   - 若 PDF 材料文本层为空或复杂公式/表格提取失真，用 `find.py --render-page <PDF> <页码> --out-png /app/work/w13/pN.png` 直接查看原页。

3. **在 `/app/work/w13/project/` 完成写作/迁移/修复并快速编译迭代**
   - **从材料写作或迁移模板**：保留指定的 `.cls`/`.sty`、作者宏与目录结构；用真实底稿信息替换所有模板占位符（标题/作者/机构/`[INSERT ... HERE]`，匿名评审任务则按要求保持匿名）；严格保留原实验有效数字、单位、符号、上下标与条件限定；补全正文到公式、图表及 `.bib` 的真实引用。
   - **修复编译与排版根因**：按 `find.py --errors` 给出的首因行号修复源码（补齐宏包与正确 `hyperref` 加载顺序、对齐 `tabular` 列数、平衡 `$`/`{}`/`\begin..\end`、转义误作注释的数字 `%`、修复图表路径大小写/扩展名、依据 `find.py --fonts` 替换容器缺失商业字体并记录替代说明）。
   - **宽表防裁切**：遇宽表溢出或 `clipped_pages` 非空时，优先采用列换行 `p{...}`/`tabularx`、转置、拆表、跨双栏 `table*` 或 `landscape`，禁止用盲目缩放掩盖不可读数据。
   - **快速迭代检查**（不污染 `project/` 源码目录）：
     ```bash
     python3 "$S/scripts/compile_check.py" --work /app/work/w13 --apply-lint
     ```
     确认 `error_count == 0`、`unresolved_keys` 为空、`rendered_unresolved_markers == []`、`clipped_pages == []`。

4. **编写证据报告并执行最终核验与契约打包**（最多修复 2 轮）
   - 撰写 `/app/work/w13/report.json`（模板见 `report_template.json`）：
     - `source_mapping`：`source`（材料文件名或 `case.json#/...`）、`source_quote`、`target`（相对 `project` 的 `.tex`）、`target_quote`、`pdf_quote`、`page`、`explanation`；表格行校验加填 `pdf_row`（按视觉左到右列序，支持非相邻列）。
     - `task_checks`（逐项任务核对）、`change_records`（改动原因）、`uncertainties`（真实缺口或字体替代说明）、`artifact_exports`（如有特定输出文件名映射）、`contract_values`（或写入 `/app/work/w13/answer.json`）。
   - 运行最终构建与干净目录复编验证：
     ```bash
     python3 "$S/scripts/finalize.py" --case /input/case.json --work /app/work/w13 --out /app/output --verify-repro
     ```
   - 清零所有 `must_fix`（编译错误、未解析 `??`/cite/ref、页面文字裁切、模板占位符残留、逐条证据失败、复编失败、契约缺失/类型错误）。非阻断 `warnings` 与诚实 `uncertainties` 不会把完整产物误降为 `partial`。

5. **最终自查**
   - 检查 `/app/output/result.json`（含 `case_id`、全部契约字段、真实 `status`）、`previews/page_*.png`、`latex_project/build_repro.sh` 及 `evidence_checks.json`。

## Validation Checklist

1. **Compile Zero Errors**：最终源码在指定引擎（`pdflatex`/`xelatex`/`lualatex`）下多遍编译 `error_count == 0` 且生成非空 PDF。
2. **Zero Unresolved Refs & Cites**：日志无未定义引用/文献，渲染 PDF 无 `??` 或 `[?]` 标记。
3. **Layout No Clipping**：核心正文/表格无边界裁切（`clipped_pages == []`），宽表数值与单位完整可读。
4. **No Template Placeholders**：无残留 `Your Paper Title`、`Firstname Lastname`、`[INSERT ... HERE]` 等待填文本。
5. **Source Evidence Verified**：`source_mapping` 与 `pdf_row` 在原材料、最终 `.tex` 与渲染 PDF 中真实定位，无串行或改数。
6. **Reproducible Delivery**：生成 `build_repro.sh` 并在干净临时目录复编页数一致、`??` 为零，PNG 预览可用。
7. **Contract & Artifacts Valid**：完全符合 `output_contract`（含封闭 schema 与自定义 `status` 枚举），所有声明文件路径真实非空。

## Failure Modes

| 现象 | 处置动作 |
|---|---|
| 缺失模板 `.cls`/`.sty` 且系统无安装 | 用 `find.py --pkg` 核查；若为官方专属类文件缺失，诚实记录 `missing_file_or_cls` 与 `uncertainties`，不伪造编译 |
| XeLaTeX/LuaLaTeX 报字体未找到 | 用 `find.py --fonts` 查询容器已安装中英文字体，替换为可用开源字体并在 `uncertainties`/`change_records` 说明 |
| `biblatex` 与 `bibtex` 后端冲突 | 检查 `.bcf` 与 `\usepackage[backend=...]{biblatex}`，`compile_latex.py` 自动匹配 `biber`/`bibtex` |
| 子目录入口 `paper/main.tex` 找不到 `sections/` | 传 `--build-cwd .`（相对工程根构建）并检查 `\graphicspath` |
| 数字后 `%` 误作注释吞掉单位或 `\\` | 修复源码为 `\%`，或若确属有意注释则记入 `report.json["confirmed_comments"]` |
| 封闭 `output_contract` 报 extra/type 错误 | 对照 `answer_template.json` 与 `case_brief.md` 契约树，在 `answer.json` 补齐准确键名与类型 |

## Budget Guardrail

- 单案例预算 **900 秒 / 64 次模型请求**：若工具调用接近 40 次或耗时超 600 秒，立即运行 `finalize.py` 交付当前已编辑源码、编译结果与诚实 `partial` 诊断。
