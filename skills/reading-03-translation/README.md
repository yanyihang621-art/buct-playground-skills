# 阅读 03 · 文献翻译 (`reading-03-translation`)

本 Skill 面向科研文献（PDF / DOCX / Markdown / JSON / XML / HTML / TeX / CSV）的英译中与双语对照交付。通过布局还原、自动跳过不可译元素与纯数值表格单元格、术语加锁、数值/公式/引文/否定/谦抑词保护以及 8 项确定性 QA 校验，生成双语 Markdown/HTML、纯中文稿、术语表、证据溯源和紧凑 `result.json`。完整三步命令见 [SKILL.md](SKILL.md)。

## 运行环境与入口脚本

- **本地验证环境**：Python 3.13.9、PyMuPDF、Pillow、PyYAML、pdfplumber、pypdf（Harbor 镜像按内置依赖运行，统一使用 `PYTHONDONTWRITEBYTECODE=1` / `python3 -B`）。
- **标准三步 CLI**：
  1. `scripts/prepare.py`：解析多源材料、识别版面阅读顺序（双栏 XY-cut、去断词连字符、隔离页眉页脚与插图内文字）、切分翻译单元、提取文档级锁定术语与自定义术语，生成 `/app/work/r03/case_brief.md`、`answer_template.json`，并写入早期检查点 `/app/output/result.json`。
  2. `scripts/read_batch.py`：按批次读取可译段落（默认每批 20 段，自动跳过作者列表、参考文献、纯公式和纯数值单元格），附带前后跨窗语境、`must_preserve` 约束清单与命中锁定术语。
  3. `scripts/finalize.py`：合并 `/app/work/r03/drafts/*.json`（及可选 `answer.json`）或 `--translations-json`，还原占位符、生成 `translation/{bilingual.md,bilingual.html,zh_only.md,bilingual_doc.json,glossary.json,qa_report.json}`，执行 8 项确定性校验并输出精简版 `/app/output/result.json`。

## 质量保障要点

1. **高信噪比切分**：默认 `max_chars=1400` 保持整段学术逻辑连贯；自动隔离插图标签（`figure_text`）与出版脚注（`publication_notice`），纯数值/代码表格单元格标为 `auto_verbatim` 不打扰译者。
2. **自然学术中文校验**：允许中文自然合句断句、逗号连接以及中文化交叉引用（`Table 2` -> `表 2`、`Fig. 1` -> `图 1`、`Section 3` -> `第 3 节`）与数值格式等价（`.5` == `0.5`、`1,000` == `1000`），避免硬阻塞自然译文；对真实漏句、否定遗漏、数值篡改与锁定术语漂移精准报错。
3. **跨学科术语防误锁**：`terminology_seed.yaml` 中的单字高频普通词仅在文档出现 >= 2 个同领域锚点术语时才自动锁定，防止催化/生物术语在机器学习等论文上误锁；案例 `custom_glossary` 始终无条件优先锁定。
4. **状态诚实分离**：`parse_status`（`ok|partial|unverifiable|refused`）与 `case_status`（`complete|incomplete|partial|refused`）严格由文档质量、作用域完成度和 7 项 QA 检验计算得出。

## 可复跑最小示例与自测

示例文件位于 [`examples/`](examples/)（合成样例，仅作接口演示）：

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/prepare.py --input examples --case examples/example_case.json --work /tmp/r03_ex/work --out /tmp/r03_ex/out
PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/read_batch.py --work /tmp/r03_ex/work --start 0 --count 20
PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/finalize.py --input examples --case examples/example_case.json --work /tmp/r03_ex/work --out /tmp/r03_ex/out --translations-json examples/example_draft.json --strict
```

合成回归测试覆盖：双栏/跨页/复杂表格、加密/扫描/乱码 PDF、长段切分边界、术语防误锁、数值等价与引用中文化、中文逗号合句容忍，以及漏句/错位/照抄/捏造数值/确定化谦抑词等负例。本地验证指标见 [benchmarks/validator_benchmark.md](benchmarks/validator_benchmark.md)：

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/self_test.py --out-dir ../reading03-test-output --compare-baseline
```
