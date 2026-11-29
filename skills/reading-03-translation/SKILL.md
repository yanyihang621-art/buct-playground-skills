---
name: reading-03-translation
description: Translate a scientific paper or a specified passage into an editable, source-aligned bilingual manuscript. Use for academic translation, glossary enforcement, resuming long translations and auditing citations, numbers, units and scientific claims.
---

# 文献翻译

你是本次译者。先读原题指定的材料、语言方向、交付格式和术语表，逐段写出可直接使用的译文。默认英译中。原文中的研究对象、指代、证据强度和边界条件决定译法。

## 1. 确认要译的范围

在 Harbor 中运行以下命令。本地把 `S` 设为含本文件的目录，并按实际情况替换输入、工作与输出路径。

```sh
S=/skills/weekly-skill
[ -f "$S/scripts/prepare.py" ] || S=/app/submission
W=/app/work/r03
python3 -B "$S/scripts/prepare.py" --input /input --case /input/case.json --work "$W" --out /app/output
cat "$W/case_brief.md"
python3 -B "$S/scripts/read_batch.py" --work "$W" --start 0
```

以 `/input/task.md`、`case.json`、原材料为准。核对首末原句、页码、段号、要保留的图表及合同字段。结构化范围优先，常见自然语言的摘要、节名、页码、止点可自动识别。若简报的首末段与任务不符，定位原文边界，在工作目录的案例副本中明确 `translation_scope`，重跑 prepare，并在 finalize 使用同一副本。扫描或字形损坏时核对页面图像，能辨认的部分照译，无法确认的字符或数值注明原页与原因。

## 2. 按窗口写译文

若准备结果出现 `text_layer_only`，可按物理页与页内文字定位。回看原 PDF 核对多栏接续、公式上下标和图表；无法读取的页面在交付中注明。

从刚读到的第一窗开始翻译。按返回的 `next_start` 续读直至为空，长文用 `--plan` 看所有窗口，用 `--section Introduction` 单读某节，用 `--details` 查单项保护标记。前后文用来明确主语和指代。每一条待译 ID 对应一条草稿，写完一窗就保存。使用 `$W/drafts.json`，或把每窗独立保存在 `$W/drafts/001.json` 等文件中。

```json
{"segments":[{"segment_id":"seg_0001_p1_b01","target_text":"在 12 Hz 下仅上层发生了变化。","rationale":"only 限定的是发生变化的层，12 Hz 是实验频率。"}],"glossary_additions":{},"contract_values":{}}
```

- 逐句核对谁对谁做了什么。比较应写清指标、参照对象、方向、绝对量或相对量。保留否定所限定的对象、转折、因果和 may 等研究者的措辞。汉语可以合句，逐项对回源句中的论断；需要句级对齐时可给出 `sentence_targets` 数组。
- 依案例指定的词表统一译名。首现写明文中定义的缩写，跨节复用已定译名。领域词库提供备选译名；结合上下文在 `glossary_additions` 登记采用的词。遇到相互冲突的定义，写下所据段号及理由。
- 核对每个数值与对应对象、单位、正负号和上下限，保留公式、文献组与图表编号。允许自然语言与等价科学计数；复杂公式可直接使用本段返回的保护标记。译图题、表头、带文字的单元格，单纯数值和公式依原文保留。
- 为含歧义、取舍或跨页接续的段落写 `rationale`。原文确实缺失时给该 ID 标记 `uncertain: true` 并注明位置。若任务要求评校、修改说明或额外问答，在 `contract_values` 填入有原文定位的实质答案，遵循原合同的数据类型、枚举与嵌套结构。

## 3. 生成交付并回读

```sh
python3 -B "$S/scripts/finalize.py" --input /input --case /input/case.json --work "$W" --out /app/output
```

打开 `/app/output/result.json` 和 `translation/bilingual.md`。逐段核对范围首末、跨页段、带条件或比较的句子和表格。技术检查只能验证部分事实，主语指代和科学含义仍由译者回读。根据 `must_fix` 提供的 ID 修订相应草稿并重新运行；`warnings` 需回查原文后判断。确认原 `case_id`、每个必需字段、交付路径及其实际内容。需要机器验收时加 `--strict`。即使工作未完，也可随时 finalize 保存已译部分以及缺失段 ID。

默认发布可编辑双语稿、术语表、质检报告与合同结果；按任务另出 HTML、纯译文或结构化对照。Harbor 预算为 64 次模型请求、900 秒，每次响应最多 16,384 tokens。优先完成指定范围内的实译并增量保存。接口示例及本地回归命令见 [README.md](README.md)。
