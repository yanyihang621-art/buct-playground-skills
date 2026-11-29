# 阅读 10｜文献总结与结构化笔记（`reading-10-structured-notes`）

> 将文献理解交还给正在精读原文的 Agent；脚本专注**多格式版面解析、内联表格还原、跨页续接引文核验、AST 算式验算、单位/否定/推测护栏、术语归一化与契约无损投影**。

## 1. 演进与实测优化轨迹（v1 → v5）

- **v1（`104110`，65.67 分）与 v2（`113257`，57.67 分）**：v2 引入重型规则骨架与多轮 JSON Pointer 审计协议，在 64 次请求 / 900 秒预算下耗尽轮次并残留机械模板痕迹（平台评语：*"Partial credit — push your agent for a more complete, genuinely-derived solution."*）。
- **v3（`122235`，73.33 分，前阶段最高）与 v4（`122316`，62.67 分）对比复盘**：v4 虽补全了多格式与表格内联，但存在四项退步——`prepare.py` 移除了标准输出 `--- TASK ---` 增加文件跳转轮次、`finalize.py` 将次要笔记引文偏差强行降级主交付 `status="partial"`、`evidence.py` 单字母单位触发 `10k`/`5 m` 误报、以及 `SKILL.md` 单行压缩模板降低指令遵循率。
- **v5 核心升级（引入 `skill-creator` 闭环优化）**：
  1. **一次调用拿全上下文**：`prepare.py` 标准输出直接返回未过载的 `--- TASK ---`、`--- OUTPUT CONTRACT ---` 与带 `[tables=...]` 索引的章节大纲，常规案例省去 3–4 轮冗余读文件；同时保留完整 `work/case_brief.md` 与 `work/answer_template.json` 兜底。
  2. **AST 安全算式验算（`verify_derived_values`）**：对 `answer.json` 的 `derived_values` 执行纯 AST 四则运算求值与原值 `inputs` 逐字引文落地核查，及时发现计算偏差与无据数字。
  3. **主次分离的状态保护与零误报单位校验**：移除 `k`/`m`/`s` 等易混淆单字母单位（保留大写开尔文 `K`、`kHz`/`MPa`/`°C` 等明确单位）；将 `not_reported` 纳入否定边界词；仅当契约报错或主答案/推导引文未核验时降级 `partial`，绝不因次要笔记瑕疵覆盖合法 `"success"`。
  4. **术语别名一致性与完整 Markdown 渲染**：自动检测未合并的缩写/同义术语重复（`duplicate_knowledge_term`），在 `notes_index.json` 生成标准化倒排表 `normalized_terms`；修复 `notes.md` 长字典字段截断问题。

## 2. `skill-creator` A/B 对照与基准验证结果

使用 `.agents/skills/skill-creator` 在 3 个覆盖真实长 PDF 封闭契约、多格式跨篇冲突、加密边界对抗的案例上执行 `with_skill (v5)` vs `old_skill (v4)` 平行对照评测（见工作区外的独立评测集）：

| 评测维度 | `old_skill` (v4) | `with_skill` (v5) | 实测变化 / 说明 |
|---|---|---|---|
| **断言总通过率** (`benchmark.json`) | **86.7%** (13/15) | **100.0%** (15/15) | **+13.3%**（v5 补齐 `derived_checks` AST 算式验证） |
| **平均工具调用次数** | 24.0 次 (22 / 28 / 22) | **16.3 次** (16 / 15 / 18) | **-32.1%**（`prepare.py` 直出任务与精简 `SKILL.md`） |
| **平均端到端耗时** | 205.3s | **198.7s** | 耗时略降 6.7s，零运行错误 |
| **Eval 1 盲测对比** (`comparator.md`) | 8.6 / 10 (4/5 断言) | **8.7 / 10** (5/5 断言) | 胜出点：18/18 算式验证、167 vs 137 精确引文、13 vs 3 词条索引 |
| **本地 `self_test.py`** | 7 组 | **12 组全过 (`all_passed: true`)** | 覆盖 5 项故障注入与 5 项 v5 回归守护 |

## 3. 快速执行流程

```bash
export PYTHONDONTWRITEBYTECODE=1
S=/skills/weekly-skill
[ -f "$S/scripts/prepare.py" ] || S=/app/submission

# 1) 解析输入并直接查看 TASK / OUTPUT CONTRACT / 章节与表格大纲
python3 "$S/scripts/prepare.py" --input /input --case /input/case.json --work /app/work/r10 --out /app/output

# 2) 按原大纲精读 reader/*.md，或定向查看指定章节/表格/原页
python3 "$S/scripts/find.py" --work /app/work/r10 --section sec_1
python3 "$S/scripts/find.py" --work /app/work/r10 --tables
python3 "$S/scripts/find.py" --work /app/work/r10 --page 8 --raw

# 3) 写入 work/answer.json 与 work/notes.json（可分片 notes_1.json...）后核验交付
python3 "$S/scripts/finalize.py" --case /input/case.json --work /app/work/r10 --out /app/output
```

## 4. 锚点、字典、校验码与可复用资源

- **锚点格式**：单篇 `p3_b04`、`tab_1`、`fig_2`、`eq_1`、`docx_para:5`；多篇 `paper_2:p3_b04`。`notes.md` 中展示为 `[p.3 tab_1]`。
- **可复用资源**：
  - 笔记模板：[templates/paper_note_template.md](templates/paper_note_template.md)
  - 字段字典与 Schema：[schemas/field_dictionary.yaml](schemas/field_dictionary.yaml)、[schemas/notes.schema.json](schemas/notes.schema.json)、[schemas/answer.schema.json](schemas/answer.schema.json)
  - 最小示例（非正式案例）：[examples/example_case.json](examples/example_case.json)、[examples/example_paper.md](examples/example_paper.md)、[examples/example_notes.json](examples/example_notes.json)、[examples/example_answer.json](examples/example_answer.json)
- **校验码说明**（见 `scripts/evidence.py` & `scripts/finalize.py`）：
  - 引文匹配：`exact` / `relocated` / `fuzzy`（≥ 0.90）/ `unverified`（记入 `must_fix`）/ `too_short`
  - 事实验算：`derived_checks`（`verified` / `mismatch` / `input_ungrounded`）、`derived_value_mismatch`、`derived_input_not_in_evidence`
  - 事实与结构告警：`unit_mismatch`、`number_not_in_evidence`、`negation_dropped`、`hedge_dropped`、`duplicate_knowledge_term`、`section_order_mismatch`、`missing_major_sections`

## 5. 依赖、限制与自测命令

- **运行环境**：Python ≥ 3.10；`PyMuPDF (fitz)`（推荐）、`pdfplumber`、`pypdf`、`python-docx`、`Pillow`（缺失时自动降级，契约/算式/RDF/HTML/TeX/CSV/JATS 校验均基于标准库零依赖运行）。
- **Known Limits**：无 Tesseract 时扫描件无法本地 OCR，脚本自动保存高分辨率截图并标记 `ocr_unavailable`；复杂多行 2D 公式需结合 `--render-page` 辅助确认。
- **自测与静态合规检查**：
  ```bash
  export PYTHONDONTWRITEBYTECODE=1
  python3 scripts/self_test.py --out-dir /tmp/reading10-selftest --write-benchmark
  python3 ../../.agents/skills/skill-creator/scripts/quick_validate.py .
  ```
  完整测试实录见 [benchmarks/validator_benchmark.md](benchmarks/validator_benchmark.md)。版本：`v5.0.0` · BUCT Product Arena Team · MIT / CC-BY-4.0。
