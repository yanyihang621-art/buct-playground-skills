# 操作速查：文献解析五步流与核验清单

> 本文件为 [SKILL.md](SKILL.md) 的操作速查补充；完整边界约定、异常处理参数与字段枚举请参阅主文档。

## 一、快速启动命令流（评测路径 `/skills/weekly-skill`）

```sh
SKILL=/skills/weekly-skill
mkdir -p /app/work /app/output

# 1. 准备保底草稿并提取每篇输入 PDF 的位置账本（evidence/doc01/document.json & reading.md）
python3 -B "$SKILL/scripts/case_run.py" prepare --case /input/case.json --out /app/output

# 2. 按任务关键词或特定页定位段落与表格单元（避免全量读入账本）
python3 -B "$SKILL/scripts/evidence.py" /app/output/evidence/doc01/document.json "关键词" --limit 8

# 3. 精查目标单元格及其上方列头/左侧行标签/表题，并裁出局部原图复核
python3 -B "$SKILL/scripts/evidence.py" /app/output/evidence/doc01/document.json --id p001-t01-r2c3 \
  --pdf /input/原文.pdf --crop /app/work/cell_check.png

# 4. 完成 /app/output/result.json 撰写后执行确定性一致性校验
python3 -B "$SKILL/scripts/case_run.py" verify --case /input/case.json --out /app/output
```

## 二、常见可选参数对照

- **指定异地或补充 PDF**：`case_run.py prepare --case /input/case.json --pdf /extra/supp.pdf --out /app/output`（可重复传 `--pdf`）。
- **整页可视化叠图**：给 `prepare` 或 `parse_pdf.py` 增加 `--preview`，导出 `pNNN-source.png` 与 `pNNN-order.png`。
- **切换解析或 OCR 策略**：单文档调试可使用 `python3 -B "$SKILL/scripts/parse_pdf.py" paper.pdf --out /app/work/parsed --backend pdfplumber|poppler --ocr auto|never --ocr-pages 8 --lang chi_sim+eng`。
- **局部高清渲染**：无字层或复杂公式页可运行 `pdftoppm -f N -l N -r 200 -singlefile -png paper.pdf /app/work/page_N`。

## 三、`/app/output/result.json` 与 `sources` 结构模板

`prepare` 生成的草稿保留原 `case_id`、`output_contract` 顶层字段及 `documents` 摘要账本。补全答案时遵循以下要点：

```json
{
  "case_id": "<保持与 /input/case.json 一致>",
  "status": "success",
  "target_metric": "1.40 mV",
  "sources": [
    {
      "document": "doc01",
      "id": "p001-t01-r2c3",
      "page": 1,
      "bbox": [399.0, 224.0, 560.0, 249.0],
      "quote": "1.40",
      "field": "target_metric"
    }
  ],
  "uncertainty": [],
  "change_records": [
    {"action": "prepare evidence", "input_count": 1},
    {"action": "populate verified answer and cell citation"}
  ],
  "documents": []
}
```

- `sources[].id`、`document`、`page`、`bbox` 与 `quote` 会被 `case_run.py verify` 直接回查 `evidence/docNN/document.json`：坐标偏差或非连续改写引文均会报错。
- 若存在数值推导，请将计算公式、输入数值、各自来源 ID 与单位写入对应字段或说明中；未报告项须列出已排查章节与页码，不可留白冒充“无数据”。
- 若合同设为封闭模式（`additionalProperties: false`），先确保 `result.json` 仅包含合同允许字段，其余辅助定位证据可保留于 `/app/output/evidence/` 或 `/app/work/`。
