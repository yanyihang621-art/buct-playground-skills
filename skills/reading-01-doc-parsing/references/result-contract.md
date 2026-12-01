# 结果、证据与变更记录合同

本文件约定通用的后备结果结构。实际 `/input/case.json` 中的 `output_contract` 始终具有最高优先级：字段名、字段层级、必需键、状态枚举及文件格式均须严格按原合同执行，不得为套用本示例而删除或重命名原合同字段。

## 1. 最终文件

每个案例至少写入 `/app/output/result.json`，并将任务要求的结构化或 editable artifacts 放在 `/app/output`。解析工作文件可位于 `/app/work`，但最终交付所引用的文件必须复制或生成到 `/app/output`，并使用真实存在的相对路径。

`result.json` 必须是 UTF-8、无注释、无 `NaN`/`Infinity` 的有效 JSON。数组为空表示没有该项，不得用空数组掩盖未执行检查；未执行或无法判断应写入 `uncertainty` 并影响 `status`。

## 2. 原合同未规定时的后备结构

```json
{
  "case_id": "来自 case.json 的实际标识",
  "status": "success | partial | unreadable | refused",
  "result": {
    "answer": "按 task.md 组织的实际答案、翻译、提取字段或知识结构"
  },
  "sources": [
    {
      "pdf": "实际文件名.pdf",
      "sha256": "实际输入文件的 SHA-256",
      "page": 1,
      "block_id": "p0001_b001",
      "line_id": "p0001_b001_l01",
      "bbox": [0.0, 0.0, 100.0, 20.0],
      "quote": "支持该结论的逐字原文",
      "source_type": "pdf_text_layer | ocr | rendered_page",
      "verification": "text_only | visually_verified | unresolved"
    }
  ],
  "uncertainty": [
    {
      "item": "未解决的具体字段、页码或结构",
      "reason": "未报告、不可读、工具缺失、材料冲突或尚未核验",
      "pages": [1],
      "effect": "对结论或交付范围的实际影响"
    }
  ],
  "artifacts": [
    {
      "path": "parsed/document.json",
      "kind": "structured_extraction",
      "sha256": "实际输出文件的 SHA-256"
    }
  ],
  "change_records": [
    {
      "target": "实际区块、表格或输出文件",
      "operation": "ocr | reading_order_inference | table_transcription | latex_transcription | translation | normalization",
      "detail": "简述可审计操作及未解决项，不记录隐含思维过程"
    }
  ]
}
```

若原合同要求 `answer`、`tables` 或其他键位于顶层，就放在顶层；不要额外包进 `result`。可以增加 `sources`、`uncertainty`、`artifacts` 和 `change_records`，但不能替代合同要求的内容字段。

## 3. 证据粒度

- 每个关键数值、结论、提取字段或翻译段至少有一个直接来源。多项结论来自不同页时分别给出来源，不以一个总页码覆盖全部。
- `page` 是从 1 开始的 PDF 物理页码。`bbox` 来自解析记录，采用应用旋转后的可见页面左上角坐标系（`displayed_page_top_left`）；人工视觉补充且没有可靠坐标时省略 `bbox`，不得编造坐标，并将 `source_type` 设为 `rendered_page`。
- `quote` 必须逐字支持对应结论。概括或推断可以写在答案中，但应标明为概括或推断；引文不得用译文、总结或模型记忆替代。
- 表格证据增加 `table_id`、`row`、`column`（均从 1 开始）及对应 `source_line_ids`，优先从 `cell_objects` 读取。若 OCR 后的来源行属于 `original_text_blocks_preserved`，应在该保留集合中定位。跨页续表的一行若由多页组成，列出全部来源。
- 公式证据增加 `source_line_id` 和公式编号（仅当原文可见）。LaTeX 是转写结果，不冒充 PDF 中的原始字符串。
- OCR 证据保留 `source_type: "ocr"` 与置信度（若有）；低置信度或关键字符未视觉复核时，`verification` 不得写成 `visually_verified`。

## 4. 状态和变更

`success` 只表示任务范围完成且关键项已核验，不表示论文结论为真。`partial` 必须说明缺失部分是否影响最终答案。`unreadable` 或 `refused` 仍需保留 `case_id`、原因和真实生成的诊断产物。

变更记录用于可审计操作，不是推理日志。至少记录 OCR、人工表格转录、跨页表格合并、公式 LaTeX 转写、去连字符、阅读顺序人工调整和任何对原始提取值的解释性展开。未被修改的原始提取无需逐行记录。

## 5. 最小调用示例（合成接口示意，非正式案例结果）

示意输入：`/input/case.json` 含 `case_id: "synthetic-demo"`，并要求顶层字段 `answer` 与 `sources`；`/input/demo.pdf` 为实际待解析文件。

```text
python "/skills/weekly-skill/scripts/parse_pdf.py" --input "/input/demo.pdf" --output "/app/work/parsed" --ocr auto --ocr-lang eng
```

示意输出仅展示接口，尖括号内容必须由实际运行替换：

```json
{
  "case_id": "synthetic-demo",
  "status": "partial",
  "answer": "<根据实际 demo.pdf 和 task.md 生成；此处不是答案>",
  "sources": [],
  "uncertainty": [
    {
      "item": "示意：尚未执行解析",
      "reason": "这是接口示例而非正式案例运行",
      "pages": [],
      "effect": "不能据此形成科研结论"
    }
  ],
  "artifacts": [],
  "change_records": []
}
```

## 6. 写回前检查

1. 重新读取原始 `case.json`、`task.md` 和最终 `result.json`，逐键对照 `output_contract`。
2. 检查所有必填字段、状态值、文件扩展名和嵌套位置；确认 `case_id` 与当前案例完全一致。
3. 逐一打开关键证据所在区块，核对引文、页码、坐标与答案；逐一确认 `artifacts` 路径存在且哈希对应最终版本。
4. 检查未报告项与失败页没有被写成事实，关键表格和公式已视觉核验或明确标为未核验。
5. 最终回复只概述交付状态、主要产物和仍存在的限制，不虚构平台分数、隐藏案例表现或基准提升。


## 从引文查回页面区块

运行 `python scripts/find_evidence.py --document /app/work/parsed/document.json --quote 'known excerpt' --limit 12`，返回文件哈希、PDF 物理页码、区块 ID、行 ID、文字来源和边界框。可用 `--first-page` 与 `--last-page` 限定范围。查询允许折叠空白和忽略大小写，只匹配同一块内的连续文字。重名、混栏、OCR、跨块引文或表格值仍须对照渲染页。优先保存查到的确切来源行，再判断其是否支持答案。

表格坐标按引擎的实际行序导出，保留缺位单元格。同一区域的两个结果不一致时，`fallback_review_candidate` 保存另一结果，按原页裁定。不同区域的表使用各自的页内 ID。
