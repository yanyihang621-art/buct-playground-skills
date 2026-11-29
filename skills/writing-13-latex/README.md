# LaTeX 写作与可复现编译 (`writing-13-latex`)

本 Skill 面向科研论文的 LaTeX 撰写、模板迁移、编译报错根因定位与可复现构建交付。入口为 `SKILL.md`，提供 `prepare.py -> find.py -> compile_check.py -> finalize.py` 四步工作流（同时保留 `prepare_case.py` 与 `build_latex_result.py` 兼容入口）。

## 快速开始（本地合成示例）

以下命令使用仓库自带的 `examples/` 合成示例（需 Python 3.9+、MiKTeX / TeX Live 与 PyMuPDF 或 Poppler）：

```sh
python3 scripts/prepare.py --input examples/project --case examples/example_case.json --work /tmp/w13-demo/work --out /tmp/w13-demo/out
python3 scripts/compile_check.py --work /tmp/w13-demo/work
python3 scripts/finalize.py --case examples/example_case.json --work /tmp/w13-demo/work --out /tmp/w13-demo/out --report examples/example_report.json --verify-repro
```

## 核心工具分工

- `prepare.py`：保留 `baseline/` 原始快照并建立可编辑 `project/` 副本；双栏感知 PDF 解析与 DOCX 图文提取写入 `reader/`；探测 `kpsewhich` 宏包与 `fc-list` 系统字体；执行基线初编并生成 `case_brief.md` 与早落盘骨架 `result.json`。
- `find.py`：检索编译根因及源码上下文（`--errors`）、工程结构与宏包摘要（`--project`）、系统字体（`--fonts`）、宏包可用性（`--pkg`）、材料原文（`--material`）及渲染指定 PDF 页（`--render-page`）。
- `compile_check.py`：在隔离临时目录执行多遍编译与可选保守 lint 修复（`--apply-lint`），检测 `??`/未解析键与页面裁切并输出页面预览，不污染 `project/`。
- `finalize.py`：执行最终编译与干净目录复编验证（`--verify-repro`）、模板占位符检查、`source_mapping` / `pdf_row` 证据回查、源码差异 `patch.diff` 与 `output_contract` 对齐打包。

## 本地自测

```sh
python3 scripts/self_test.py --out-dir /tmp/w13-selftest --compare-baseline
```
