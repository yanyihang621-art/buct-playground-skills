# 参考文献与引用管理 (`writing-04-references`)

本 Skill 提供面向科研写作的参考文献与引用管理全流程工具链，支持多源文献解析、可解释去重与字段溯源、11 种常见学术引用体例格式化、无破坏引文重排与同步、论断级证据一致性校验，以及 Markdown / LaTeX / Word (`.docx` + 多页 PNG 预览) 交付。

## 快速开始（本地合成示例）

以下示例完全使用仓库自带的合成教学数据（Python 3.10+ 标准库即可运行核心文本流程；PDF 版面解析与渲染需 PyMuPDF，Word 预览需 LibreOffice 或 Windows Word）：

```sh
python3 scripts/prepare.py --input examples --case examples/example_case.json --work /tmp/w04-demo/work --out /tmp/w04-demo/out
python3 scripts/find.py --work /tmp/w04-demo/work --bib
python3 scripts/finalize.py --case examples/example_case.json --work /tmp/w04-demo/work --out /tmp/w04-demo/out --review examples/example_review.json
```

亦可通过兼容入口单步运行：`python3 scripts/build_reference_result.py --input-dir examples --case examples/example_case.json --work-dir /tmp/w04-demo/work --output-dir /tmp/w04-demo/out --review examples/example_review.json`。

## 支持的输入与引用体例

- **输入格式**：
  - 稿件：Markdown (`.md`)、纯文本 (`.txt`)、LaTeX (`.tex`，含 `\input`/`\include` 多文件工程)、Word (`.docx`，支持 Zotero/EndNote/Word 原生引用域与脚注/尾注审计)、PDF (`.pdf`，双栏感知阅读序解析) 以及 `case.json` 内联稿件。
  - 文献库：BibTeX (`.bib`，含 `@string` 宏与 LaTeX 重音转义)、RIS (`.ris`)、EndNote Tagged (`.enw`)、RefWorks / CNKI 导出、CSL-JSON / JSON、带表头的 CSV/TSV 与纯文本书目列表。
- **支持体例**（`--style` 或 `review.json["style"]`）：
  - 顺序编码制：`gbt7714`（GB/T 7714-2015）、`ieee`、`nature`（上标）、`vancouver`、`acs`（上标）、`footnote`（脚注）
  - 著者—出版年制：`gbt7714_ay`、`apa7`、`chicago`、`harvard`
  - 结构化导出：`bibtex`、`ris`

## 输出目录与核验文件

- `synced_manuscript.md` / `.tex` / `tex_project/` / `synced_manuscript.docx` + 关键页预览 PNG
- `bibliography_<style>.txt` / `.md` / `.bib` / `.ris`
- `evidence/field_provenance.json`：每条文献每个字段（标题/作者/年份/卷期页/DOI）的原始来源或补丁依据
- `evidence/dedup_report.json`：合并簇、冲突字段、防误并记录（同作同年不同论文隔离）与候选对
- `evidence/citation_map.json`、`evidence/claim_evidence.json`、`evidence/qa_report.json`、`evidence/final_claim_audit.json`、`evidence/manuscript.diff`、`evidence/artifact_manifest.json`
- `result.json`：严格对齐 `case.json` `output_contract` 的结构化交付结果（封闭契约下完整审计保留于 `evidence/delivery_record.json`）

## 本地自测

```sh
python3 scripts/self_test.py --out-dir /tmp/w04-selftest --compare-baseline
```
