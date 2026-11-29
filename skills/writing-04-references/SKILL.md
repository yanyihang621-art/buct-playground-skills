---
name: writing-04-references
description: "Edit and place academic citations at exact claim clauses, reconcile and deduplicate multi-format reference libraries (BibTeX/RIS/EndNote/CNKI/CSL-JSON/bilingual), renumber and convert styles (GB/T 7714 numeric & author-year, APA 7, IEEE, Nature, Vancouver, ACS, Chicago, Harvard, footnote, BibTeX, RIS), verify sentence-level source evidence, and export editable Markdown/LaTeX/DOCX with rendered previews. Triggers: 参考文献, 引用管理, 引文去重, 顺序编码, GB/T 7714, APA, BibTeX, citation management, reference deduplication."
---

# 参考文献与引用管理（writing-04-references）

目标：**用 ≤ 18 次工具调用**完成文献库去重、精确论断级插引/调序、格式转换、逐句来源核验与可编辑产物交付。脚本负责多格式解析、双栏 PDF 阅读、无破坏同步、7 项确定性校验与契约打包；**引文位置、跨语种合并、语义支持度与缺失说明由你完成**。

## Workflow

1. **解析材料、去重并生成早落盘骨架**（第 1 步即写保底 `/app/output/result.json`）
   ```bash
   export PYTHONDONTWRITEBYTECODE=1
   S="${SKILL_DIR:-/skills/weekly-skill}"
   [ -f "$S/scripts/prepare.py" ] || S=/app/submission
   python3 "$S/scripts/prepare.py" --input /input --case /input/case.json --work /app/work/w04 --out /app/output
   ```
   - 通读 `/app/work/w04/case_brief.md`（未截断 `task.md`、样式、`output_contract` 树、去重待确认对、未解析旧号、漏引高风险论断）与 `/app/work/w04/library_summary.md`、`/app/work/w04/answer_template.json`、`block_manifest.json`。
   - 主稿或库文件判别有误时重跑 `prepare.py --manuscript <相对路径> --bib <文件...>`。

2. **按需检索文献、漏引论断与原文证据**
   - 直接读 `/app/work/w04/manuscript_draft.md` 与 `evidence_reader/*.md`，或调用 `find.py`（`--bib` / `--claims` / `--evidence` / `--render-page PDF PAGE`）。

3. **改稿并撰写 `/app/work/w04/review.json`**（可直接改 `manuscript_draft.md` 或用 `block_patches` 做块锚定最小补丁）
   - `style` 支持 `gbt7714`、`gbt7714_ay`、`apa7`、`ieee`、`nature`、`vancouver`、`acs`、`chicago`、`harvard`、`footnote`、`bibtex`、`ris`。
   - 核验重点（核心严格规范）：
     - **中英文混排引文**：中文 2 作者正文用`与/和`、括号用顿号`、`及全角括号；3+ 作者首次即缩写`等`/`et al.`，但**同年同首作碰撞必须保留区分作者**（仅末位不同列全作者）；保留中文原名与笔画序（不擅自拼音化）；二次转引（`as cited in`/`转引自`）仅绑定直引文献不判孤儿引文。
     - **漏引三条件与 4 层守卫**：仅对含实证动词/定量数据、定义句除外且句内/相邻从句窗口无引文者标漏引；不误报 4 位年份、版本号 `v3.7.3` 与 `Table 2`/`Section 3.1`。
     - **Blocking vs Advisory 分层**：真错引/`unconfirmed_anchor`/无说明撤稿引用/`10.0000/...` 伪 DOI/契约缺漏属于 **Blocking**（`must_fix`）；材料缺失原件（`source_missing`）、离线合法 DOI 未联查（`not_checked`）、限定词剥离过誉（`overclaiming_qualifier_drift`）、关注声明（`expression_of_concern_advisory`）仅记 **Advisory**（`warnings`），绝不强行打成 `partial`。
     - **块锚定最小差异补丁**：优先直接局部改 `manuscript_draft.md` 或提交 `review.json["block_patches"]`（校验 `old_sha256` 失败封闭），确保未改段落逐字节无损、不破坏科学数值与单位。

4. **确定性核验、导出与契约打包**（最多修复 2 轮）
   ```bash
   python3 "$S/scripts/finalize.py" --case /input/case.json --work /app/work/w04 --out /app/output
   ```
   - 需 Word 或预览追加 `--docx`；若题面明确要求联网核对且容器通外网可追加 `--verify-doi-online`。
   - 优先清零 `must_fix`；检查 `/app/output/result.json`、同步稿件、文献表、`evidence/qa_report.json` 及 DOCX/PNG。

## Validation Checklist

1. **Numbering & Sync**：顺序编号 `1..N` 严格连续、保留 `[0, 1]`/`arr[2]` 非引文方括号，正文与文献表 100% 双向匹配。
2. **Dedup & Field Provenance**：预印本归并正式版，双语合并可解释，字段保留来源或补丁凭证，不编造 DOI/页码。
3. **Bilingual & Disambiguation**：严格执行中英文 2/3+ 作者规则、同年同首作消歧与 `as cited in`/`转引自` 语义。
4. **6-State Provenance & Safety**：正确区分 `verified_exact_match` / `agent_extracted` / `unconfirmed_anchor` / `source_missing` / `not_checked` / `anchorless`，拦截未标注撤稿与占位标记，对齐 `output_contract`（含封闭 schema）。

## Budget Guardrail

- 预算 **900 秒 / 64 次请求 / 16K 输出**：接近 40 次调用或 600 秒时立即执行 `finalize.py` 交付当前核验产物与诚实 `partial` 报告。
