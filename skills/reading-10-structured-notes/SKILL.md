---
name: reading-10-structured-notes
description: 科研文献精读、按原章节结构化笔记、论文卡片、术语词汇表、跨文献对比与可核验问答。触发场景：用户提供论文 PDF/DOCX/JATS/Markdown/HTML/LaTeX/CSV 或科研病例材料，要求做文献总结、章节对齐笔记、paper card、跨篇对比、数值推导核算或带页码/段锚点/逐字引文支撑的结构化问答（即使未直接说“结构化笔记”）。不用于纯全文翻译或 LaTeX 编译排版。
---

# 文献总结与结构化笔记（reading-10-structured-notes）

目标：**用 ≤ 14 次工具调用**完成原文精读、结构化笔记与契约问答交付。版面解析、表格内联、引文定位、算式核算与契约校验由脚本确定性完成，让你把推理预算集中在理解论文逻辑、比较实验条件与核对数值证据上，而不是耗费轮次在格式化或重复读文件上。

## 五步执行流程

1. **一次解析拿全上下文**（第 1 步即写保底 `/app/output/result.json`）
   ```bash
   export PYTHONDONTWRITEBYTECODE=1
   S=/skills/weekly-skill
   [ -f "$S/scripts/prepare.py" ] || S=/app/submission
   python3 "$S/scripts/prepare.py" --input /input --case /input/case.json --work /app/work/r10 --out /app/output
   ```
   - `prepare.py` 的标准输出已直接给出**任务说明（`--- TASK ---`）**、**输出契约树（`--- OUTPUT CONTRACT ---`）**与**带图表索引的章节大纲（`--- PAPERS ---`）**。
   - **按需读取备份文件**：仅当 stdout 提示 `...(truncated)` 或你需要核对深层嵌套 Schema 默认值时，再读取 `/app/work/r10/case_brief.md` 与 `/app/work/r10/answer_template.json`；常规案例无需额外浪费轮次。

2. **按原大纲精读正文与内联表格**
   - 直接阅读 `/app/work/r10/reader/paper_*.md`（表格已按原阅读顺序内联至所属章节），或用 `find.py` 定向查节/查表/查页：
     ```bash
     python3 "$S/scripts/find.py" --work /app/work/r10 --section sec_3
     python3 "$S/scripts/find.py" --work /app/work/r10 --tables
     python3 "$S/scripts/find.py" --work /app/work/r10 "Table 3|limitation|significant"
     python3 "$S/scripts/find.py" --work /app/work/r10 --page 8 --raw
     ```
   - **为什么先看大纲与表头**：把表头单位、比较基线、训练预算与脚注条件一并读全，能避免把特定条件下的数值误写成普遍结论。若遇到图像型表格、扫描页或复杂二维公式，用 `--render-page N --out-png /app/work/r10/pN.png` 或查看 `ingested/papers/paper_*/crops/` 核对原页图像；仍不可读时诚实记录，切勿猜测。

3. **优先完成契约答案，再写结构化笔记**
   - 先写 `/app/work/r10/answer.json`（优先保障主交付与 `output_contract` 字段精准对齐，封闭契约 `additionalProperties: false` 严禁多写未声明键），再写 `/app/work/r10/notes.json`（长论文可拆分为 `notes_1.json`、`notes_2.json`，按文件名自动合并，防单次输出超 16K tokens）。
   - 引文 `quote` 必须逐字复制自 `reader` 或 `find.py`（跨页断词连字符保留原跨页全文即可由脚本自动匹配），锚点写 `p3_b04`、`tab_1`（多篇写 `paper_2:p3_b04`）。

4. **确定性核验与导出**（最多修正 2 轮）
   ```bash
   python3 "$S/scripts/finalize.py" --case /input/case.json --work /app/work/r10 --out /app/output
   ```
   - 优先清零 `blocking` 类 `MUST_FIX`（契约字段/类型错、`answer.json` 或 `derived_values` 中的 `unverified_quote`），其次核查 `WARNINGS`（`derived_value_mismatch`、`derived_input_not_in_evidence`、`unit_mismatch`、`number_not_in_evidence`、`negation_dropped`、`hedge_dropped`、`duplicate_knowledge_term`、`section_order_mismatch`、`missing_major_sections`）。
   - 若因扫描件、加密或材料缺失导致任务关键项无法作答，将 `status` 如实设为 `"partial"` 或 `"unable"` 并在 `uncertainties` 写明已排查范围。

5. **最终自查与预算护栏**
   - 检查 `/app/output/result.json`、`/app/output/notes.md` 与 `/app/output/evidence_check.json`，确认子问题、数值单位、比较组与出处锚点一一对齐。
   - 当工具调用接近 40 次或耗时超过 600 秒时，立即停止新检索并运行 `finalize.py` 交付已有依据的 `partial` 结果。

## 写作与证据原则

- **对得上（章节保序）**：`sections` 严格保持论文原始章节层级与论证承接（`links_to_next`），不套用通用八股模板重排结构，让笔记可与原文并排对照。
- **留得住（条件与情态）**：完整保留温度/预算/数据集等成立条件、否定词（`not`/`no`/`未`/`无显著差异`）与推测情态（`may`/`suggest`/`可能`）；文献自身实验与综述引述他人工作（`cited_prior_work`）分开归属。
- **算得准（原值与推导分离）**：差值、比值、提升幅度写入 `derived_values`（给出 `formula` 与原值 `inputs`），由 `finalize.py` 做 AST 算术验算与原值入证核对，杜绝手算心算失误。
- **找得回与术语归一**：Paper Card、知识点、答案字段均绑定最小充分逐字引文与锚点；同一概念的缩写与全称（如 `LN` 与 `Layer Normalization`）合并入同一 `knowledge` 条目的 `aliases` 中，避免词表重复或定义冲突。
- **诚实边界**：未报告项写 `not_reported` 并注明已检索章节（如 `["sec_4", "tab_2"]`）；跨篇或同篇数值冲突同时保留双方条目；绝不编造缺失 DOI、年份或不可读内容。

## 输入 JSON 格式模板

### `/app/work/r10/answer.json`
```json
{
  "fields": {
    "<严格对应 output_contract 声明的顶层字段>": "..."
  },
  "status": "success",
  "status_reason": "已完成全文精读、契约字段填报与逐字引文绑定",
  "evidence": {
    "/field_name": [
      {"anchor": "tab_1", "quote": "逐字复制自 reader 的表格行或原句"}
    ]
  },
  "uncertainties": [
    {"item": "未报告超参数 X", "reason": "not_reported", "checked": ["sec_3", "tab_1"]}
  ],
  "derived_values": [
    {
      "field": "/delta",
      "value": "-0.021",
      "formula": "0.277 - 0.298",
      "inputs": [
        {"anchor": "tab_1", "quote": "baseline 0.298"},
        {"anchor": "tab_1", "quote": "ours 0.277"}
      ]
    }
  ]
}
```

### `/app/work/r10/notes.json`
```json
{
  "language": "zh",
  "papers": [
    {
      "paper_id": "paper_1",
      "bibliography": {"title": "", "authors": [], "year": "", "venue": "", "identifier": ""},
      "sections": [
        {
          "section_id": "sec_1",
          "title": "1 Introduction",
          "role": "motivation|background|method|experiment|result|discussion|conclusion|appendix",
          "summary": "按原章节顺序阐明本节目的、做法与发现",
          "points": [
            {
              "text": "保留对比基线、数值单位、否定与推测语气的具体论断",
              "type": "claim|method|condition|result|limitation|definition|cited_prior_work",
              "evidence": [{"anchor": "p1_b09", "quote": "逐字复制自 reader 的原句"}]
            }
          ],
          "links_to_next": "与下一节的逻辑承接"
        }
      ],
      "card": {
        "research_question": {"text": "", "evidence": []},
        "data_materials": {"text": "", "evidence": []},
        "method": {"text": "", "evidence": []},
        "conditions": [{"text": "", "evidence": []}],
        "key_findings": [
          {"text": "", "metric": "", "value": "", "comparator": "", "condition": "", "evidence": []}
        ],
        "conclusions": {"text": "", "evidence": []},
        "limitations": [{"text": "", "source": "author_stated|reader_inferred", "evidence": []}],
        "not_reported": [{"item": "未报告项", "searched": ["sec_4", "tab_2"]}]
      },
      "knowledge": [
        {
          "term": "标准术语",
          "kind": "concept|variable|method|dataset|metric|result",
          "definition": "简洁准确的定义",
          "aliases": ["缩写或同义词"],
          "evidence": [{"anchor": "p1_b05", "quote": "..."}]
        }
      ]
    }
  ],
  "comparison": [
    {"dimension": "对比维度", "values": {"paper_1": "...", "paper_2": "..."}}
  ]
}
```

## 异常处理

| 场景 | 处置方式 |
|---|---|
| 加密 / 损坏 PDF | `prepare.py` 自动输出诚实 `unable` 骨架，直接报告原因，绝不猜测内容 |
| 扫描件无 OCR / 复杂公式 | 用 `--render-page N` 或 `crops/` 辅助排查；仍不可读则在 `uncertainties` 记 `ocr_unavailable` 并标 `partial` |
| 多篇 / 混合格式输入 | 支持 PDF/DOCX/JATS/HTML/TeX/CSV/BIB/JSON/MD；生成 `paper_1..N` 与 `comparison.md`，锚点用 `paper_k:<anchor>` |
