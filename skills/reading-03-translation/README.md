# 阅读 03 · 文献翻译

将论文或指定范围译成可编辑的逐段双语稿。支持 PDF、Markdown、TXT、DOCX 和含原文的 JSON。PDF 保留页码与版面定位，结构化文本保留段落或字段定位。三个运行步骤和 Harbor 路径见 [SKILL.md](SKILL.md)。

## 在本地运行

需要 Python 3.10+。处理 PDF 依赖 PyMuPDF、pdfplumber 与 pypdf，词库使用 PyYAML，扫描件可使用 Pillow、pytesseract 及系统 Tesseract（安装相应源语言识别数据）。本地验证使用 PyMuPDF 1.27.2.3、pdfplumber 0.11.10、pypdf 6.13.2、Pillow 12.2.0、PyYAML 6.0.3。可用 `python -m pip install pymupdf pdfplumber pypdf pillow pyyaml pytesseract` 安装 Python 依赖，Harbor 使用镜像预装环境。本例用一行合成原文演示术语、数字、草稿和合同。

```sh
python3 -B scripts/prepare.py --input examples --case examples/example_case.json --work /tmp/r03-demo/work --out /tmp/r03-demo/out
python3 -B scripts/read_batch.py --work /tmp/r03-demo/work --start 0
python3 -B scripts/finalize.py --input examples --case examples/example_case.json --work /tmp/r03-demo/work --out /tmp/r03-demo/out --translations-json examples/example_draft.json --strict
```

[示例输入](examples/example_case.json) · [译者草稿](examples/example_draft.json) · [示例输出](examples/example_result.json)

在仅装有 Poppler 的环境中，脚本可用 `pdftotext` 读取 PDF 文字层。此模式提供 PDF 的物理页码及页内文本位置。多栏阅读顺序、公式排版和图表需要对原页复核，缺少文字层的页面会单独标出。

## 换一篇论文

将原材料和 `case.json` 放在输入目录，使用 `target_file` 指向论文。可用 `translation_scope` 限定章节、页码或原段号，自然语言任务放入同目录 `task.md`。每个案例使用独立的工作、输出目录。

案例词表可写作 `{"custom_glossary":{"upper layer":"上层"}}`，也可提供含 `source_term` 和 `target_zh` 的条目数组，或在 `entries` 中给出数组。空词表可省略或填 `null`。外部词表可通过 `glossary_file` 或有词表角色的输入文件提供。个别条目缺失译名时，核验报告会给出词表来源和条目序号，其余有效译名仍然生效。

每个待译段都有稳定 ID。草稿记录 `segment_id`、`target_text`，按需补充逐句译文、译法依据及不确定标记。大窗受预计源文及译文长度约束。跨页段的证据保留多个位置，费用与时间取决于材料和模型。扫描全文、严重损坏的公式，以及技术名词释义存在多种可能的场合需要人工回看。

`result.json` 按案例合同输出字段。通常 `translation/bilingual.md` 供阅读，`glossary.json` 区分指定译名和候选译名，`qa_report.json` 指出可定位的问题；三者位于同一交付子目录。需单语稿、HTML 或完整 JSON 时在案例中声明。完整解析索引及详细核验数据保存在工作目录。原始单命令入口仍可运行：

```sh
python3 -B scripts/build_translation_result.py --input examples --case examples/example_case.json --work-dir /tmp/r03-legacy/work --result-out /tmp/r03-legacy/out/result.json --translations-json examples/example_draft.json --summary
```

## 验证与维护

```sh
python3 -B scripts/self_test.py --out-dir /tmp/r03-selftest --compare-baseline
python3 -B scripts/semantic_regression.py --out-dir /tmp/r03-semantics
```

词表条目维护在 [terminology_seed.yaml](schemas/terminology_seed.yaml)。解读升降分、真实论文的对照范围及可重复的质量测试见 [本地验证](benchmarks/validator_benchmark.md)。示例为合成输入，大会固定案例由平台评测。
