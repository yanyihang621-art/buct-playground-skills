---
name: pdf-reading-order
description: "将科研 PDF 解析为可复核的结构化内容并完成案例问答：恢复双栏、多栏、跨栏与跨页的正确阅读顺序，逐块保留页码与 bbox 坐标，区分正文、章节标题、图表题注、脚注和页眉页脚，还原表格表头与单元格归属、公式编号与上下标，并在交付前逐项核验答案与原文依据。适用于文献文档解析、论文全文提取、阅读顺序修正、表格结构还原、公式保真及扫描页 OCR 兜底。Trigger on: '解析这份 PDF', 'reading order', 'extract the paper', 'parse this paper', 'PDF 转结构化', '表格解析', '公式提取', '扫描件识别', citing page numbers for quotes."
---

# PDF 阅读顺序与结构解析（pdf-reading-order）

将真实科研 PDF 转化为“可继续处理、且能回到原文逐项核对”的结构化结果，**并严谨完成案例问答**。
注意：解析完成并不等同于案例完成，最终状态完全由核验结果决定。

## 1. 本 Skill 解决的核心问题

| 问题 | 普通文本抽取 | 本 Skill 处理方式 |
|---|---|---|
| 双栏/多栏页面 | 按内容流输出，易出现左右栏交替或相邻段落误拼 | 先探测栏间空白通道，再分栏依次读取 |
| 跨栏标题 / 通栏图表 | 视为普通段落，把左右两栏混拼成同一句 | 识别跨栏元素并将其作为分带边界 |
| 表格 | 单元格文字散落成行 | 还原行列结构与表头，并将跨页续表合并回原表头 |
| 公式 | 符号丢失、编号与上下标离散 | 保留公式文本、编号、上下标结构与希腊字母 |
| 脚注 / 页眉页脚 | 混入正文阅读流 | 独立归类为边缘信息，不干扰正文阅读顺序 |
| 扫描页 | 静默输出空文本，看似“无内容” | 明确标记“无文字层”，尝试 OCR 兜底；失败则如实记录 |
| 定位溯源 | 无 | 每块附带 `page`、`bbox` 与 `locator`，答案另附逐字引用 |
| 案例问答 | 直接将全文输入模型，结论缺乏依据 | 答案须通过证据校验，由脚本逐项判定 |

## 2. 依赖与调用

**运行环境**：Python 3.9+。依赖自动降级：

| 依赖 | 用途 | 缺失时 |
|---|---|---|
| `pymupdf`（首选） | 字符级坐标、字体、绘图区 | 降级 pdfplumber，再降级 pypdf（结果里标注降级） |
| `pdfplumber` | 表格行列与单元格 | 几何切分做低置信度表格（confidence 0.5） |
| `tesseract`/`pytesseract`/`rapidocr`/`easyocr`/`paddleocr` | 扫描页 OCR | 标"无文字层 + 无 OCR 后端"，不猜内容 |

```bash
SKILL_DIR=/skills/weekly-skill; WORK=/app/work/parse; CASE=/input/case.json

# 1) 解析（只负责读文档）
python3 "$SKILL_DIR/scripts/pdf_outline.py" --pdf /input/paper.pdf --out "$WORK"

# 2) 骨架：解析产物自动填，判断字段留空，case_status=incomplete
python3 "$SKILL_DIR/scripts/build_result.py" --case "$CASE" \
    --blocks "$WORK/blocks.json" --markdown "$WORK/document.md" \
    --out /app/output/result.json

# 3) 读原文作答（answers.json 里每条带 page + 逐字 quote），合并并校验
python3 "$SKILL_DIR/scripts/build_result.py" --case "$CASE" \
    --result /app/output/result.json --apply-answers answers.json

# 4) 手改后重新校验（不通过退出码 2）
python3 "$SKILL_DIR/scripts/build_result.py" --case "$CASE" \
    --result /app/output/result.json --validate
```

需要文档事实（页数、表格数、可检索词）时加 `--facts`。

## 3. 输出结构

`blocks.json`：`source` / `layout` / `blocks[]`（`type/page/bbox/column/locator/text/rich_text/scripts`，
表格带 `header/rows/row_pages/header_page`，公式带 `formula_number/greek/symbols`）/`tables`/`formulas`/
`figures`/`uncertainties`/`status`。

`result.json`（`schema: pdfoutline/result/v2`）：

| 字段 | 含义 |
|---|---|
| `parse.status` | 文档能否解析：`ok`/`partial`/`failed` |
| `case_status`（= `status`） | 案例是否答完：`complete`/`incomplete`/`blocked`/`failed` |
| `answers` | 每个合同字段一项；判断字段含 `value/unit/type/evidence/locator` |
| 顶层同名字段 | 每个合同字段在根上再镜像一份，读 `result["answer"]` 也能取到 |
| `document_structure` | 标题 / 作者 / 摘要 / 章节树 / 图题注 / 表（表头、行数、跨页）/ 公式编号 / 参考文献 / 页眉页脚，各带页码 |
| `verification` | 7 项检查的通过情况（必填字段、合同覆盖、页码范围、逐字引用、数字溯源、表格行列、缺失声明） |
| `missing_information` | 答不出来时：`no_such_object` / `not_reported` / `parse_failure` + 检查记录 |
| `contract` | 读到的字段清单（structural/judgement）、是否需要、`warnings`、`coverage_complete` |
| `github` | 若 `GITHUB_URL.txt` 在 Skill 目录，写入仓库链接 |
| `change_log` | 解析、骨架、作答、校验各步记录 |

## 4. 标准工作流（请按顺序执行，切勿跳步）

1. **读取合同**：逐条读取 `/input/case.json` 中的 `output_contract`，记录每个字段的名称、类型与必填要求。
   `properties` 定义字段类型与描述，`required` 决定必填性；存在无法识别的声明时，将置 `coverage_complete=false`。
2. **执行一次解析**：仅运行一次 `pdf_outline.py` 即可；面对长文档可先用 `--max-pages` 试探，避免反复全量解析。
3. **生成结果骨架**：调用 `build_result.py --blocks …` 先行落盘结构化产物，此时 `case_status=incomplete`。
4. **补充案例作答**：为每个 judgement 字段填写 `{value, unit, evidence:[{page, quote}], locator?}`。
   表格类题目务必写明 `table/row/column`；遇到文中未提供或无对应对象的情况，如实填写 `missing_information`，严禁臆测。
5. **合并答案并校验**：使用 `--apply-answers` 合并作答后，检查 `verification` 的 7 项状态与 `answer_issues`。
6. **逐项修正未通过字段**：按问题清单补充或修改答案与证据后重跑 `--validate`；仅当全部校验通过时，状态才会转为 `complete`。

**预算控制**：900 秒 / 64 次请求。建议遵循“1 次解析 + 1 次骨架 + 1 次合并 + 最多 2 轮修订”的节奏；
切忌反复重读整份 PDF——答案应直接从 `parsed.blocks` 检索，再借助 `locator` 回到对应页码复核证据。

## 5. Validation（交付前逐项核查）

| 检查项 | 通过标准 |
|---|---|
| `required_fields` | 所有必填字段均已填充（`contract.pending` 为空） |
| `contract_coverage` | `contract.warnings` 为空，合同字段无遗漏或丢弃 |
| `evidence_pages` | 每条引用的 `page` 均位于 `1..总页数` 范围内 |
| `quotes_verbatim` | 每条 `quote` 在所引页码逐字匹配（脚本回查 blocks/表格） |
| `numbers_supported` | 答案中的全部数字均能在对应证据引用中找到 |
| `table_cells` | 表格答案给出的 `table/row/column` 真实存在且与值一致 |
| `missing_information` | “无对象/未报告”类声明附带检索检查记录（`checked.tables`、`checked.queries`） |

当 `verification.passed` 等于 7 且 `case_status=complete` 时，方可视为交付完成。

## 6. Failure modes（常见异常与处置动作）

| 异常现象 | 处置动作 |
|---|---|
| 页面缺少文字层 | 报告 `no_text_layer`；若有 OCR 后端则启用并置 `ocr_used` 同时下调置信度，否则记 `ocr_unavailable`，**严禁补写** |
| 字体缺失 ToUnicode 导致乱码 | 原样保留并标注 `garbled_text`，不要自行“改写成看似通顺的文本” |
| 表格被切碎或无线框 | 保留低置信度结构并标注 `table_structure_uncertain`；表格问答拒绝猜测（`table_cell_mismatch`），状态保持 `incomplete` |
| 同一题注编号重复出现 | 记录 `caption_conflict` 并指明首次出现的位置 |
| 加密 PDF | 返回非零退出码并在 `run.log` 说明原因；明确报告“无法读取”，而非输出空结果 |
| 合同字段无法识别 | 记录 `contract.warnings` 与 `contract_unrecognized_field`，**永远不可置为 complete** |
| 引用页码误填为总页数 | 触发 `page_out_of_range` 或 `quote_not_found`，回查原文确认准确页码 |
| 文档确无任何表格 | 填入 `tables: []`（仅在 `parse.status=ok` 时判定已填），否则报 `structural_empty_unconfirmed` |

## 7. 边界条件与已知限制

- 阅读顺序还原基于“栏间空白通道 + 跨栏分带”；遇到正文绕图、三栏夹通栏图或竖排文本时会退化。
- 表格结构还原依赖可识别线框或稳定列距；对于表头旋转、单元格内换行或无表号的跨页表格可能被切碎
  （arXiv 2010.11929 的 Table 1 即属此类），此时校验脚本将拒绝表格作答而不允许臆造数值。
- 公式提取仅做结构保真（保留文本、编号、上下标及希腊字母），不做数学语义解析或 LaTeX 重写。
- 图表仅记录位置边界（caption 与图框 bbox），不识别图像内部绘制内容。
- 若页面缺乏文字层且当前环境无可用 OCR 后端，该页内容将不纳入抽取正文。

## 8. 最小示例（示例数据，不是正式案例结果）

```bash
python3 tests/make_fixtures.py                      # 生成示例 PDF（需要 reportlab）
python3 scripts/pdf_outline.py --pdf tests/fixtures/two_column.pdf --out /tmp/ex
python3 scripts/build_result.py --case examples/case.example.json \
    --blocks /tmp/ex/blocks.json --markdown /tmp/ex/document.md --out /tmp/ex/result.json
python3 scripts/build_result.py --case examples/case.example.json \
    --result /tmp/ex/result.json --apply-answers examples/answers.example.json --validate
```

- `examples/example_result.incomplete.json`：只解析完，`status=incomplete`，`verification` 里能看到待办
- `examples/example_result.json`：`status=complete`，`answer=0.98`，证据 `page 2`，
  行列 `Two-column + skill` / `Order acc.`，`document_structure` 与 `verification` 齐全

## 9. 自查

```bash
python3 tests/make_fixtures.py      # 合成样本 + 真值
python3 tests/selftest.py           # 解析层：基线 vs Skill
python3 tests/test_cases.py         # 交付层：6 个案例的 v4/v5 对照 + 反例
python3 tests/reproduce_bug.py      # 状态缺陷回归
```

改解析逻辑先跑 `selftest.py`，改交付逻辑先跑 `test_cases.py`。
