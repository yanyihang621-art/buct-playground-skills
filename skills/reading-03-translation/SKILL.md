---
name: paper-translation-ledger
description: 将科研文献（PDF、DOCX、JATS XML、Markdown 或纯文本）的指定范围翻译为流畅可读的目标语连续稿与可逐段回查的双语对照稿，并提供原文定位、术语表锁定、公式/引文/数值与单位保护、长文分批续译、语义漂移核验、Word/Markdown 原版式回填与预览及 TMX 整段复用。凡涉及学术论文翻译、指定章节或页码翻译、双语段落对照、术语一致性校对、译文质量核验或可编辑译稿交付时，均应优先调用本 Skill。
---

# 科研文献逐段翻译与核验

交付既可直接阅读、又能逐段回查原文证据的科研译文：先产出连续的目标语阅读稿，再附可逐段定位的双语对照稿、术语依据与核验记录。

开始前，先读取 `/input/case.json`、`task.md` 及其指向的实际源材料，确认翻译方向、纳入与排除范围（同一篇论文可能只要求摘要、指定页码、表注或若干段落）、目标格式与 `output_contract`，并在工作区先记录范围边界。原文决定科学事实，用户指定的术语表决定首选译名；不要依据文件名或标签臆测材料内容。

- **路径约定**：平台将本 Skill 安装在 `/skills/weekly-skill`（下文以 `$S` 指代）；中间工作目录使用 `/app/work/translation`（下文以 `$W` 指代）；最终成品与核验记录交付至 `/app/output`。
- **运行依赖**：脚本仅依赖 Python 3.9+ 标准库；仅 PDF 输入另需 Poppler `pdftotext`（优先）或 Python 包 `pdfminer.six`（优先使用镜像预装版本，离线无提取工具时可改用材料自带文本或经版面核实的手录清单）；Word 版式预览需 LibreOffice 或 Microsoft Word（配合 `pdftoppm` 渲染单页 PNG）。无需额外模型 API 密钥，翻译由调用本 Skill 的 Agent 完成。
- **配套文档**：简明命令与核查清单见 [操作速查](workflow.md)；长文分批与翻译记忆实操见 [整段复用练习](examples/reuse.md)。

## 1. 准备原文清单与来源定位

先用 `inventory.py` 从原始材料生成可编辑的段落清单，把所有原文片段与精确来源坐标固定下来，避免长文跨页、跨栏或多次改稿后发生漏段、重复或错位。

```sh
S=/skills/weekly-skill
W=/app/work/translation
mkdir -p "$W" /app/output
# 将源文件路径、case_id、目标语言与页码替换为当前案例的实际值；仅在任务限定单份 PDF 页码时加 --pages。
python3 "$S/scripts/inventory.py" /input/paper.pdf --case-id CASE_ID --target zh-CN --pages 3:5 --out "$W/source.json"
```

- **多格式支持与定位约定**：支持单份或多份 PDF、DOCX、JATS XML（`.xml`/`.jats`/`.nxml`）、Markdown 与纯文本输入，多篇材料自动通过文件 SHA-256 区分。PDF 记录从 1 开始的物理页号及左上角原点点坐标（印刷页码可另行注明）；纯文本与 Markdown 保留闭区间行号；DOCX 保留 XML 部件名与段号；JATS XML 按出版方阅读顺序与原行列读取（范围包含参考文献时可加 `--references`）。
- **版面复核与段号整理**：脚本生成的只是候选清单，每条含 `id`、`kind`、`source`、`locator`。请对照渲染页图检查双栏先后、页眉页脚、标题、脚注、表头、图注、公式与参考文献；复查移除的是重复页眉而非正文首行，并核对起止段及中间每次换页。跨页或跨栏的同一段可合为一条，在 `locator.parts` 中按序记录各片段页号、区块与原文；PDF 行末断字须经页图核实后方可拼接，并在修改记录中说明。按标题、段落、表头与每条注释分别编号；长段可用 `p04-a.s01` 等句号 ID 细分并保留父段关系。
- **Word 表格、注释与原生公式**：DOCX 表格按来源记录中的 `part/table/row/cell`（原 XML 物理单元格序号）核对表头、数据与译文，合并单元格须回看原表；正文注脚通过 `note_refs` 与 `footnotes.xml`/`endnotes.xml` 中的 `note_id` 配对，按题目范围纳入交付。Word 原生 Office Math 中的分数、根式与上下标会转为可锁定的行内数学标记 `\(...\)`，普通字体上下标也会保留（如 `m²`、`CO₂`）；若遇到无法自动解析的 Office Math 结构或内嵌图表、文本框，脚本会在该段留下 `source_issue`，请打开原稿或渲染版核对补录，保留公式编号与限定条件。图片型公式可按“原图保留 + 编号 + 位置”交付。
- **扫描件与异常诚实标注**：无文字层或模糊页面先用 `pdftoppm -f N -l N -r 250 -png` 渲染，再按实际语种选择 OCR 语言包，数字、希腊字母与上下标务必回看原图核实。切勿猜译缺失或看不清的内容：材料缺失标 `missing_input`，原文未报告标 `not_reported`，可见但无法辨认标 `unreadable`，程序异常标 `execution_error`，并保留具体定位与 `source_issue`。

## 2. 锁定术语、事实绑定与小数规范

在动笔翻译前把术语表、数值归属与小数格式写入清单，让 `ledger.py` 自动生成保护标记与确定性校验基准，从而在全篇强制执行术语一致，并及早拦下数值对调或公式丢失。

- **建立术语表（`glossary`）**：先通读标题、摘要、首次定义、符号表和图注，优先收录跨节复现术语、歧义词、缩写及作者自定义名称。清单顶层的 `glossary` 为数组，例如 `{"source":"drift","target":"漂移","aliases":["Drift"],"basis":"方法第 2 段的仪器定义"}`。别名区分大小写；仅限特定义项使用的条目填 `only_ids` 限定段号。缩写在目标语首次出现时展开，后文使用统一简称；需要不同首现形式时按 ID 限定。术语表与校对依据随最终作品交付。
- **预先写入多对象绑定（`bindings`）**：同一句包含多个对象或组别时，须**先**根据原文在该段写入关键绑定关系再翻译，例如 `"bindings": [{"label":"对照组","value":"3.0","side":"after"}]`。其中 `value` 是原文数字字串，`label` 是预定的目标语译名且在该段内唯一，`side` 取 `before` 或 `after` 指定预期数字出现在译名哪侧。校验器会在同一分句内查找最近数字，能及时捕获两组数值对调；遇到多值区间、嵌套修饰、否定对象或同标签多次出现时，宜拆分为句级条目或改用人工复核说明。严禁由脚本推算并补写原文未报告的数量。
- **声明跨语种小数符号（`decimal_forms`）**：译文需切换小数分隔符（如英文小数点改写为法文小数逗号）时，在对应原段添加 `decimal_forms`，例如 `[{"source":"0.90","target":"0,90","source_decimal":".","target_decimal":","}]`；若同一数值在该段出现多次，用 `start` 指定原字符起点。此项仅用于原文正文中的数量或统计量，校验时会同步核对正负号、全部有效数字、末位零与指数；公式、文献号、标识符和版本号一律按原件保留。

```sh
python3 "$S/scripts/ledger.py" prepare "$W/source.json" --out "$W/run"
```

对未改动的同一份清单重跑 `prepare` 可保留已有 `draft.json` 续译；若源文或术语表有变动，请新建输出目录重新生成账本，按未变的原文、定位与锁定表迁移已校对草稿，并回查标题、图注、表头与正文中的全部术语使用处。

## 3. 逐段翻译、长文分批与记忆复用

- **逐段填写 `draft.json`**：阅读 `ledger.json` 中的 `source`、`masked` 及 `locks` 替换明细，在 `draft.json` 中逐 ID 填写 `translation`。直接翻译连接词、主谓关系与修饰语，按目标语学术表达习惯移动完整保护标记 `⟦...⟧`，确保每个标记恰好保留一次。保护标记会自动回填标准译名、数量单位、数值比、行内 LaTeX、上下标符号、DOI 与数字引文；对未自动识别的公式、作者-年份引文、变量下标及“图 2b”等编号，须逐字比对原件，必要时加入局部专用词条。目标语习惯允许调整数字书写时仍优先保留原式，单位换算写入独立注释。
- **长文分批续译（`batches.py`）**：长文建议按小节或约 8–15 段分批处理，把同一材料内相邻上下文和统一术语表带入工作表，只填写本批 ID 并逐批保存：
  ```sh
  python3 "$S/scripts/batches.py" prepare "$W/run" --out "$W/batches" --words 500 --context 1
  # 编辑 batch-001.json 中 segments 的 translation、review 与 uncertainty 后合回：
  python3 "$S/scripts/batches.py" merge "$W/run" "$W/batches/batch-001.json"
  ```
  不同批次可分别合回；若合回时发现某段已有更新修改，脚本会拒绝覆盖并提示先调和两版。全部合回后，须对完整项目重新运行 `audit` 核查跨段指代、图题与术语统一。
- **跨项目整段复用（`memory.py`）**：多篇材料重复出现完全相同的段落时，可用 TMX 1.4 复用已通过审计的整段译文（详细练习见 [整段复用练习](examples/reuse.md)）：
  ```sh
  python3 "$S/scripts/memory.py" export "$W/reviewed" "$W/reviewed.tmx" --from-lang en --to-lang fr
  python3 "$S/scripts/memory.py" suggest "$W/run" "$W/reviewed.tmx" --from-lang en --to-lang fr
  ```
  先查阅生成的 `memory-review.json`，经确认术语领域与使用场景适用后再追加 `--apply` 写入草稿。只有原文完全相同、候选译法唯一且保护符可无歧义恢复的空段才会进入草稿；已有非空译文始终保留。复用段落的 `review` 会置空，须结合新上下文复核并重跑 `audit`。

## 4. 逐句语义核验与账本审计

- **高风险语句人工反核**：机器校验无法代替语义等价判断。对含逻辑限定、多组数据、比较关系或正式决议的句子，从译文独立提取“谁 / 何条件 / 发生什么 / 数值 / 比较对象 / 断言强度”，再逐项对照原句，并把具体核对依据写入该段的 `review`（例如：“未达到显著性修饰组间差异；原文未断言两组等价”）。重点核对：
  - **否定、限定与逻辑强度**：核查英语 `not necessarily`、`cannot exclude`、`only if`、`respectively`，以及充分/必要条件、因果与让步关系、代词先行词与比较方向；
  - **决议语气与时间边界**：翻译建议、正式决议或时间条件时，逐句确认谁在提议、采纳、决定、请求还是鼓励，以及某一年份是否包含在期限边界内（自动校验覆盖中英法常见表述，其他语种须同样逐句人工核对）；
  - **表格与科学符号**：JATS 与 Word 表格按原行列逐项核对比较符、量级、负指数、分子分母、上下标及符号大小写，保留缩写、数字与作者原有数学符号；
  - **歧义与逐字引文**：若存在两种可行译法，在 `uncertainty` 中列出候选译法及对应原文证据；遇到题目要求保留的逐字异语引文，在该段补填 `verbatim_reason`。

```sh
python3 "$S/scripts/ledger.py" audit --out "$W/run"
```

审计会生成目标语连续稿 `translation.md`、逐段双语稿 `bilingual.md` / `bilingual.json` 与核验报告 `audit.json`。退出码含义：`0` 表示现有规则全部通过；`2` 表示仍有待复核项且已保存部分双语结果；`1` 表示输入或文件错误。审计覆盖源清单覆盖率、保护标记数量、数字多重集、对象数值绑定、不等号方向、日期边界、决议动词、逻辑条件及高风险审阅标记；但即便标记全通过，若译文新增了原文没有的因果关系或改变了断言力度，仍必须修正。只有确实回查过的内容才可写入复核说明。

## 5. 原版式导出、预览与契约交付

- **Word 原版式回填与渲染预览（DOCX 原件）**：在 `audit` 通过且未再改动账本后，按原件散列回填可编辑 Word 译稿；需要原译逐段对照时改用 `--mode parallel`。若原稿含具语义的局部强调（如加粗、斜体），可用 `--styles styles.json` 映射原译短语，例如 `{"d1-0001":[{"source":"原文中加粗的短语","target":"同义译文"}]}`。随后生成真实版式 PDF/PNG 预览，并打开包含公式、量纲、表头或脚注的页面逐项复查：
  ```sh
  python3 "$S/scripts/publish_word.py" /input/article.docx --ledger-dir "$W/run" --mode target --out /app/output/translated.docx
  python3 "$S/scripts/render_word.py" /app/output/translated.docx --out /app/output/proof --page 1
  ```
- **Markdown / 纯文本原位导出**：原件为 `.md` 或 `.txt` 且需保留原行结构时，可在 `audit` 后运行 `python3 "$S/scripts/publish_text.py" /input/article.md --ledger-dir "$W/run" --out /app/output/translated.md`（同步校验 Markdown 标题层级与表格结构并写出 `.audit.json`）。
- **编写并验证 `/app/output/result.json`**：将最终连续译稿、双语对照稿、术语表与核验记录复制到 `/app/output`，并**实际生成** `/app/output/result.json`。须严格按照原 `output_contract` 的全部字段、类型、语种与粒度填入译文、术语、证据与未决项（要求内联结果时填入实际内容），保留原 `case_id`、诚实状态、来源定位与修改记录，并按需补充译法依据、图注、表头及修改差异。可直接用 `case_output.py --map` 绑定成品文件（示例见 [操作速查](workflow.md)），完成后执行契约与一致性检查：
  ```sh
  python3 "$S/scripts/check_result.py" --case /input/case.json --result /app/output/result.json --ledger-dir "$W/run"
  ```
- **及早落盘与诚实边界**：长任务应在首批译完后尽早落盘诚实的部分结果，再增量完成其余范围。契约为自然语言或含嵌套结构时须逐项人工核对；原论文未提供或缺失时，诚实报告缺失原因与受影响范围。正式实验的对照结果、耗时与分数均以平台实跑为准。

## 6. 可复现示例

在空输出目录运行随附的原创仪器测量双段示例（以下为接口演示与故障诊断样例，不冒充正式案例或基准分数）：

```sh
python3 "$S/examples/demo.py" --out /app/work/demo-run
```

示例输入为 “Only the calibrated sensors reached 12.0 mV …” 等两段测量文字，示意译文为 “只有已校准传感器达到12.0 mV……”；脚本会自动注入漏译、数值对调、公式丢失、重复引文、缺失语义复核与多余数字 6 项故障以验证拦截能力，并最终恢复干净的双语输出。可查看 `demo-run/bilingual.md`、`demo-run/translation.md`、`demo-run/audit.json` 及各段 `locator`。维护迭代时，请将新遇到的边界样例补充验证后重跑该命令。Skill 版本：1.0。
