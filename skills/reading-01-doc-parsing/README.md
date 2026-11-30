# 阅读 01｜文献文档解析（`paper-layout-reader`）

> 面向科研 PDF 的多栏阅读顺序还原、章节与署名识别、表格行列与坐标提取、公式字形保留以及证据溯源校验；以极简可控脚本协助 Agent 实现 **提得全、排得对、拆得清、核得回**。

---

## 一、目录与核心组件说明

| 路径 | 职责与说明 |
|---|---|
| [SKILL.md](SKILL.md) | 技能本体：任务触发场景、五步标准流程、账本字段规范、异常处置及可复跑样例 |
| [workflow.md](workflow.md) | 操作速查：五步 CLI 速查参数、`sources` 溯源模板与局部裁图复核清单 |
| `scripts/case_run.py` | 赛题流程封装：支持 `prepare`（生成保底 `result.json` 草稿并批量调用 `parse_pdf.py`）与 `verify`（校对 `case_id`、必填字段、SHA-256 摘要、`bbox` 与逐字 `quote`） |
| `scripts/parse_pdf.py` | 单文档解析主入口：优先 `pdfplumber`（自动扣除 `CropBox`/`MediaBox` 偏移并提取 `glyph_runs`）、回退 Poppler `pdftotext -bbox-layout`，生成 `document.json`、`reading.md` 及可选 `pNNN-source.png`/`pNNN-order.png` |
| `scripts/layout.py` | 版面恢复与结构聚类：基于水平留白识别栏沟，在跨栏标题/通栏表/空隙处分带排序；聚合段落、识别表头/单元格候选（`aligned_tables`）与公式编号配对 |
| `scripts/evidence.py` | 轻量证据检索引擎：按关键词、物理页或 ID 查询块与单元格，输出表头上下文（`table_context`）并支持 `--crop` 原图裁剪 |
| `examples/make_fixture.py` & `examples/check_fixture.py` | 原创双栏/表格/下标公式合成 PDF 生成与真值校验器（仅作回归自测） |

---

## 二、运行环境与依赖

- **Python 版本**：**Python 3.10+**（纯 Poppler 解析仅依赖 Python 标准库）。
- **核心 PDF 与图像依赖**：
  - `pdfplumber`（主路径，已在 `0.11.9` 实测通过）与 `pillow`（裁图与编号叠图）：`python -m pip install pdfplumber==0.11.9 pillow`
  - 系统工具：`poppler-utils`（`pdftotext` 实测 `26.11` 与 `pdftoppm`）、可选 `tesseract`（5.x CLI，用于扫描/缺字页 200 DPI OCR）。
- **合成示例可选依赖**：`reportlab`（运行 `examples/make_fixture.py` 生成测试 PDF）与可选 `pypdf`（`check_fixture.py` 的原始文字流基线对比），**正式案例执行不需要这两项**。

---

## 三、快速自检命令（外部工作目录执行，避免污染代码目录）

```sh
python -B examples/make_fixture.py /tmp/r01_example
python -B scripts/parse_pdf.py /tmp/r01_example/thermal-drift.pdf --out /tmp/r01_example/parsed --preview
python -B examples/check_fixture.py /tmp/r01_example/parsed --example-dir /tmp/r01_example
python -B scripts/evidence.py /tmp/r01_example/parsed/document.json --id p001-t01-r2c3
```

---

## 四、适用边界与注意事项

1. 本技能完全离线运行，不访问外部文献数据库；所有页码均为 **1-based 物理 PDF 页号**，坐标为 **左上角原点 PDF 点坐标 `[左, 上, 右, 下]`**。
2. `verify` 负责校验字段完整性与引用出处逐字精确性；**复杂多层表头归属、跨页续表列对齐、无文字层矢量公式符号与图例归因**仍须借助 `evidence.py --crop` 或 `--preview` 叠图做最终视觉确认。
3. 评测交付时严禁在技能目录内留存 `__pycache__`、测试产出物或预制答案。
