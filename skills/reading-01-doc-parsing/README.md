# reading-01-doc-parsing — 科研文献文档解析 Skill

面向 **玻尔产品周赛 · 北化分站赛（第一期）｜阅读01：文献文档解析** 的 Agent-First 确定性解析与核验 Skill。围绕科研 PDF 与多格式补充材料的 **提得全、排得对、拆得清、核得回** 四大核心指标设计。

## 1. 目录结构

```text
reading-01-doc-parsing/
├── SKILL.md                              # Agent 执行工作流、7 项校验与异常恢复规范
├── GITHUB_URL.txt                        # 公开 GitHub 仓库位置声明
├── README.md                             # 模块文档、依赖、CLI 说明与已知限制
├── benchmarks/
│   └── validator_benchmark.md            # 本地合成集与公开论文回归观测（非官方成绩）
├── schemas/
│   └── parsed_document.schema.json       # 解析产物输出 JSON Schema
├── examples/
│   ├── example_case.json                 # 最小输入样例（标注仅作示例）
│   ├── example_answer.json               # 最小证据作答样例（标注仅作示例）
│   └── example_result.json               # 最小交付结果样例（标注仅作示例）
└── scripts/
    ├── __init__.py
    ├── prepare.py                        # 一键多格式摄取、阅读稿生成、case_brief 与早检查点
    ├── find.py                           # 低 Token 切片检索、--cells --readback 与页面渲染
    ├── finalize.py                       # 7 项确定性校验、精简 result.json 与报告发布
    ├── pdf_utils.py                      # 词表感知去连字符、TeX 数学控制符清理、Symbol 解码
    ├── diagnose_pdf.py                   # 预检诊断（加密/扫描/乱码/页码错乱，排除 TeX 数学字体误报）
    ├── layout_order.py                   # XY-Cut 多栏排序、出版商页脚/边注隔离、跨栏跨页续接
    ├── extract_tables.py                 # 格线+三线表多层表头、按阅读栏序排序、跨页合并、图片表裁剪
    ├── extract_formulas.py               # 方程编号聚类、上下标/希腊字母保真、2D 公式裁图
    ├── structure_parser.py               # 题名/作者/多段摘要、章节树、插图内部标签隔离、文献条目
    ├── ocr_pipeline.py                   # 300 DPI 预处理与 Tesseract TSV 坐标回映
    ├── ingest_source.py / structured_sources.py  # PDF/DOCX/MD/TXT/HTML/TeX/CSV/JSON/XML/BIB 统一摄取
    ├── evidence.py                       # 逐字引文校验、跨块续接匹配、数字/SI 单位/否定推测核验
    ├── output_contract.py                # JSON Schema ($ref/oneOf/anyOf/enum/closed) 校验器
    ├── parse_pdf.py / parse_case.py / query_parsed.py / build_result.py / validate_output.py
    └── self_test.py                      # 合成 PDF 回归 + 负向故障注入 + 裸抽取基线对照
```

## 2. 依赖与兼容性

- **Python**: 3.10+（实测 Python 3.13.9）
- **核心库**: `PyMuPDF` (`fitz`)、`pdfplumber`、`pypdf`、`Pillow` (`PIL`)、`numpy`
- **可选系统工具**: `tesseract`、`pdftotext`、`pdftoppm`、`pdfinfo`
- **无硬编码路径**: 全部脚本基于 `Path(__file__).resolve().parent` 与命令行参数运行，兼容 `/skills/weekly-skill`、`/app/submission` 与本地任意路径。

## 3. 核心 CLI 用法

```bash
# 1. 解析材料并立即写出早检查点 + case_brief.md + reader/*.md
PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/prepare.py \
  --input /input --case /input/case.json --work /app/work/r01 --out /app/output

# 2. 按章节/表格/单元格(--readback)/关键词/原页检索
python3 -B scripts/find.py --work /app/work/r01 --tables
python3 -B scripts/find.py --work /app/work/r01 --cells --table "Table 2" --row "BERT" --column "Test / F1" --readback

# 3. 7 项校验并发布精简 result.json + parsed_report.md + parsed/
python3 -B scripts/finalize.py --case /input/case.json --work /app/work/r01 --out /app/output
```

## 4. 状态分离与 7 项校验机制

- `parse_status` (`ok | partial | unverifiable | refused`) 与 `case_status` (`complete | incomplete | partial | blocked | refused`) 严格解耦：文档可读但答案未填时固定为 `case_status="incomplete"`，绝不虚报完成。
- `finalize.py` 执行 7 项确定性校验：契约合规、坐标锚点合法性、逐字引文核验、数值与 SI 单位溯源、表格四元组原件 `--readback`、文档全结构完整性（含 `independent_pypdf_recall`）、状态与不确定性一致性。
- 对 `additionalProperties: false` 的封闭契约，`/app/output/result.json` 严格只保留声明字段，完整诊断与结构写入 `/app/output/parse_manifest.json`。

## 5. 本地自测复现

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/self_test.py --out-dir ../reading01_test --compare-baseline
```

详见 [benchmarks/validator_benchmark.md](benchmarks/validator_benchmark.md)。

## 6. 已知限制

1. 纯无框线且无水平三线的空白对齐表不作猜测拆表，以免误拆多栏正文。
2. 无 `tesseract` 环境下遇到纯图像扫描件或栅格图片表，脚本会输出 300 DPI 裁剪 PNG 并如实标注 `ocr_unavailable` / `image_based_table`，需视觉模型或人工复核。
3. 复杂多行矩阵/分式公式会生成 `crops/eq_*.png` 提示视觉核对。
