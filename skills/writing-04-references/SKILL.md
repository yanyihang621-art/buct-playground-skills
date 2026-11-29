---
name: writing-04-references
description: "Edit and place academic citations at exact claim clauses, reconcile and deduplicate multi-format reference libraries (BibTeX/RIS/EndNote/CNKI/CSL-JSON/bilingual), renumber and convert styles (GB/T 7714 numeric & author-year, APA 7, IEEE, Nature, Vancouver, ACS, Chicago, Harvard, footnote, BibTeX, RIS), verify sentence-level source evidence, and export editable Markdown/LaTeX/DOCX with rendered previews. Triggers: 参考文献, 引用管理, 引文去重, 顺序编码, GB/T 7714, APA, BibTeX, citation management, reference deduplication."
---

# 参考文献与引用管理（writing-04-references）

目标：**用 ≤ 18 次工具调用**完成文献库去重、精确论断级插引/调序、格式转换、逐句来源核验与可编辑产物交付。脚本负责多格式解析、双栏 PDF 阅读、无破坏同步、7 项确定性校验与契约打包；**引文位置判断、跨语种合并裁决、语义支持度审核与缺失材料说明由你亲自完成**。

## Workflow

1. **解析材料、去重并生成早落盘骨架**（第 1 步即写保底 `/app/output/result.json`）
   ```bash
   export PYTHONDONTWRITEBYTECODE=1
   S="${SKILL_DIR:-/skills/weekly-skill}"
   [ -f "$S/scripts/prepare.py" ] || S=/app/submission
   python3 "$S/scripts/prepare.py" --input /input --case /input/case.json --work /app/work/w04 --out /app/output
   ```
   - **必读完整上下文**：通读 `/app/work/w04/case_brief.md`（未截断 `task.md`、目标引用体例、完整 `output_contract` 树、自动去重与待确认对、未解析旧号、漏引高风险论断）以及 `/app/work/w04/library_summary.md`、`/app/work/w04/answer_template.json`。
   - 若自动选错主稿或文献库，重跑 `prepare.py --manuscript <相对路径> --bib <文件...>`。

2. **按需检索文献、漏引论断与原文证据**
   - 直接阅读 `/app/work/w04/manuscript_draft.md` 与 `/app/work/w04/evidence_reader/*.md`，或使用 `find.py`：
     ```bash
     python3 "$S/scripts/find.py" --work /app/work/w04 --bib "keyword"
     python3 "$S/scripts/find.py" --work /app/work/w04 --claims
     python3 "$S/scripts/find.py" --work /app/work/w04 --evidence "keyword"
     python3 "$S/scripts/find.py" --work /app/work/w04 --render-page paper.pdf 2 --out-png /app/work/w04/p2.png
     ```

3. **在可编辑草稿直接改稿并记录审阅决策**
   - **直接编辑 `/app/work/w04/manuscript_draft.md`**（或保留旧编号并只用 `review.json` 映射）：
     - **挂得对**：把 `[@cite_key]` 或 `\cite{key}` 紧贴需要支撑的**具体论断分句**（勿堆在整段末尾），处理一句多引 `[@k1; @k2]` 与图表注引用，剔除错引与无中生有引用，保留正文科学数字、单位、比较方向与限定词。
     - **编得顺**：插入、删除或重排段落后无需手动改号，`finalize.py` 自动按首次出现顺序（或著者—出版年字母序）重排并压缩连续区间（如 `[1–3]`），同时保持非引用方括号（如 `[0, 1]`、`arr[2]`、`[2024]`）不被误伤。
     - **收得净**：预印本与正式版自动归并并优先保留正式版；若遇到中英文同名文献、元数据字段缺失或可疑同作同年文献，在 `/app/work/w04/review.json` 的 `dedup_overrides`（`manual_merges` / `manual_splits` / `metadata_patches`）给出可解释依据（严禁编造 DOI/页码）。
   - **撰写 `/app/work/w04/review.json`**（格式见 `review_template.json`）：
     - 指定 `style`（支持 `gbt7714`、`gbt7714_ay`、`apa7`、`ieee`、`nature`、`vancouver`、`acs`、`chicago`、`harvard`、`footnote`、`bibtex`、`ris`）、`original_number_map`（如存在未自动映射的旧号）、`claim_reviews`（每条含 `cite_key`、`claim_quote`、`verdict`: `supported|partial|mismatch|insufficient`、`source_field`: `abstract|title|evidence_file`、`source_quote` 及 `reason`）、`claim_resolutions`（处理外部定量漏引或标注 `own_result`/`shared_citation`/`insufficient_evidence`）、`uncertainties`、`output_names` 与 `contract_values`。
     - 若 `output_contract` 有专属自定义字段，也可直接写入 `/app/work/w04/answer.json`。

4. **确定性核验、导出与契约打包**（最多修复 2 轮）
   ```bash
   python3 "$S/scripts/finalize.py" --case /input/case.json --work /app/work/w04 --out /app/output
   ```
   - 如任务要求 Word 或可视化预览，追加 `--docx`；如题面要求联网核验 DOI 且环境允许，追加 `--verify-doi-online`。
   - 优先清零 `must_fix`（未解析标记、编号断档、双向同步失败、伪造/冲突 DOI、原文数值矛盾、`mismatch` 错引、契约缺失/类型错误）。非阻断 `warnings` 与诚实 `uncertainties` 不会把完整结果强行降级为 `partial`。

5. **最终自查**
   - 检查 `/app/output/result.json`（含 `case_id`、契约字段、真实 `status`）、同步后稿件与文献表、`evidence/field_provenance.json`、`evidence/dedup_report.json` 及 DOCX/PNG 预览页。

## Validation Checklist

1. **Numbering Continuity**：顺序制编号从 `1..N` 严格连续无断档，区间压缩符合体例。
2. **Bidirectional Sync**：正文全部引文键与文末文献表集合严格一一对应，零悬空键、零未引用冗余条目。
3. **Dedup & Field Provenance**：重复记录按可解释判据归并，正式版优先于预印本，每个字段保留原始文件或显式补丁来源。
4. **Metadata & DOI Validity**：必填题名/作者完整，拒绝 `10.0000/...` 等占位 DOI；缺失字段诚实记录而不编造。
5. **Claim-Reference Alignment**：论断与引用摘要/全文原句对齐，无同条件数值矛盾或极性反转。
6. **Zero Unresolved Placeholders**：成品无残留 `[@...]`、`[CITE:...]`、`TODO`、`??` 等未解析标记。
7. **Contract & Artifact Integrity**：完全符合 `output_contract`（含封闭 schema `additionalProperties: false` 与自定义 `status` 枚举），所有声明产物路径真实非空。

## Failure Modes

| 现象 | 处置动作 |
|---|---|
| 旧编号 `[7]` 无法从文末表自动匹配 | 在 `review.json` 的 `original_number_map` 中显式给出 `"7": "cite_key"`，或在 `manuscript_draft.md` 直接替换为 `[@cite_key]` |
| `[0, 1]` 或 `arr[2]` 被误当引文 | 已内置非引文过滤；特殊情况在 `review.json` 的 `non_citations` 登记行号与上下文保护 |
| 中英文双语对照文献未自动合并 | 检查 `library_summary.md` 的 `bilingual_candidate`，在 `review.json` `dedup_overrides.manual_merges` 确认合并 |
| Word 含 Zotero/EndNote 动态域或脚注 | 查看 `evidence/word_citation_audit.json`，保留 `original_with_live_fields.docx`，无法无损映射时在 `uncertainties` 注明需在原软件刷新 |
| PDF 为双栏或扫描件导致漏读 | `prepare.py` 已启用双栏阅读序解析；局部模糊页用 `find.py --render-page` 渲染查看 |
| 封闭 `output_contract` 报 extra/type 错误 | 检查 `answer_template.json` 与 `case_brief.md` 契约树，在 `answer.json` 补齐精确键名和类型 |

## Budget Guardrail

- 单案例预算 **900 秒 / 64 次模型请求**：若工具调用接近 40 次或耗时超 600 秒，立即运行 `finalize.py` 交付当前已核验稿件与诚实 `partial` 报告，禁止超预算空手退出。
