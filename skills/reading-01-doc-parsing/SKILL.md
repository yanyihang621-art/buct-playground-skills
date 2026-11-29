---
name: reading-01-doc-parsing
description: Parse scientific papers into editable, source-linked text, sections, footnotes, tables and equations. Use when reconstructing multi-column PDFs, checking cross-page cells or answering questions from PDF, DOCX, Markdown and other structured research materials.
---

# 科研文献解析与原文核对

阅读原题的 `/input/case.json` 与 `/input/task.md`。确认目标材料、问题、交付文件及每个合同字段的类型。你的工作是从材料中取到答案，把段落、数值和解释对应到可复查的位置；脚本负责定位、结构恢复与一致性检查。

## 1. 建立可续用的原文索引

```sh
S=/skills/weekly-skill
[ -f "$S/scripts/prepare.py" ] || S=/app/submission
W=/app/work/r01
python3 -B "$S/scripts/prepare.py" --input /input --case /input/case.json --work "$W" --out /app/output
cat "$W/case_brief.md" "$W/answer_template.json"
```

每次运行使用该案例自己的工作、输出目录。简报给出文件与 paper_id 的对应、题目和异常。按要求查看 `reader/paper_*.md` 中相关章节。需要全文时，检查从标题、摘要到附录、参考文献的边界，以及脚注、题注、续表和跨栏跨页文字。可编辑全文和表格是交付的一部分。prepare 的早期结果供中断时恢复。

## 2. 从指定材料作答与复核

```sh
python3 -B "$S/scripts/find.py" --work "$W" --tables
python3 -B "$S/scripts/find.py" --work "$W" --paper paper_1 --footnotes
python3 -B "$S/scripts/find.py" --work "$W" --paper paper_1 --page 2 --raw
```

对表格使用 `--cells --table "<原表号>" --row "<行标签>" --column "<完整列路径>" --readback`。比较模型或实验参数时先确定所属论文、数据集、列的层级和单位。PDF 读回使用单元格所在原页的矩形，检查返回的原文。遇到公式、图像表或 OCR 不确定区域，打开导出的裁剪，或用 `--render-page N --out-png <工作路径>` 回看原页。结构化文件使用其原生行、段落或字段定位。

把实质答案写入 `$W/answer.json` 的 `fields`。每项答案使用 `evidence["/字段"]` 记录材料标识、锚点、逐字引文；多篇时用 `paper_N:块ID`。数字和公式先核对直接读数、小数点、上下标、数量级及大小写单位。将核过的表格单元格写入 `table_checks`，包含 paper_id、table、row、column、value。需要差值或比值时，在 `derived_values` 写明对应字段、算式、计算结果及各操作数的原文证据。多页接续需回看两端。

遇到缺页、加密文件、未报告指标或相互冲突的来源，在 `missing_information` 写明字段、原因、查过的页或锚点，交付其他可确定的部分。原文为破折号时保留原义。若任务另要求指定文件或定制表格，用原合同给出的名称、字段与单位交付，并打开生成文件复查。

## 3. 发布并核对产物

```sh
python3 -B "$S/scripts/finalize.py" --case /input/case.json --work "$W" --out /app/output --strict
```

打开 `/app/output/result.json` 及 `parsed_report.md`，按题目逐项核对答案与链接。若遇 `must_fix`，按其字段、论文与锚点回查源文件并改稿；有证据支持多少就交付多少。报告可查看引文、表格读回结果及人工复核位置。闭合合同的主文件只保留允许的键，完整核验另存 `parse_manifest.json`。Harbor 预算为 900 秒、64 次模型请求、每次响应最多 16,384 tokens。尽早完成要求的字段并增量保存。

本地示例和旧版单 PDF 入口见 [README.md](README.md)。
