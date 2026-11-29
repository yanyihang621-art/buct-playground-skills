# 阅读 01 · 文献文档解析

从科研材料恢复可编辑全文、层级、脚注、表格与公式，再用段落或单元格证据完成题目问答。可解析带文字层的 PDF，扫描件在有 OCR 引擎时尝试识别。另支持 Markdown/TXT、DOCX、CSV、JSON、HTML、XML 和 TeX。请在预装依赖的比赛镜像中按 [SKILL.md](SKILL.md) 运行。

## 最小示例

需要 Python 3.10+。本地用 `python -m pip install pymupdf pdfplumber pypdf pillow numpy` 安装核心依赖。扫描回退使用系统 Tesseract 及对应语言数据。以下示例使用合成 Markdown 论文。源表给出了温度设定值和选择性，未报告温度的不确定度。

```sh
python3 -B scripts/prepare.py --input examples --case examples/example_case.json --work /tmp/r01/work --out /tmp/r01/out
python3 -B scripts/find.py --work /tmp/r01/work --cells --table "Table 1" --row "Cu-ZnO/Al2O3" --column "Selectivity"
python3 -B scripts/finalize.py --case examples/example_case.json --work /tmp/r01/work --out /tmp/r01/out --answers examples/example_answer.json --strict
```

[示例材料](examples/example_paper.md) · [输入合同](examples/example_case.json) · [带证据的回答](examples/example_answer.json) · [示例输出节选](examples/example_result.json)

## 数据、定位与故障处理

- `prepare.py` 在工作目录建立分论文的阅读索引和答案模板。一个 PDF 的第 2 页与另一个 PDF 的第 2 页分别定位。页码从 1 开始，印刷页码另存；PDF 矩形按左、上、右、下排列。非 PDF 使用原生来源定位。
- `find.py` 可查看分页原文、章节、脚注、表格与公式。表格检查保留表号、行、列路径、原始值和读回依据；跨页表头和空白单元格需与原页核对。
- `finalize.py` 交付主结果、可读报告和逐篇的全文及表格。闭合合同保留独立核验清单。扫描模糊、图像表和加密附件的状态及可检查位置见报告。源文件未报告的精度、误差或数值保持未知。
- 原有单篇 PDF 入口 `scripts/parse_case.py` 和按页查询入口 `scripts/query_parsed.py` 保留，可以运行 `--help` 查看参数。新入口使用同一套解析基础，并适配多篇问答和交付合同。

## 复核

```sh
python3 -B scripts/self_test.py --out-dir /tmp/reading01-test --compare-baseline
```

真实论文和异常材料的同输入对照及边界见 [本地验收记录](benchmarks/validator_benchmark.md)。
