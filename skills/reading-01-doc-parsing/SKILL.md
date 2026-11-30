---
name: paper-layout-reader
description: 科研 PDF 文献文档解析、双栏/多栏阅读顺序恢复、表格结构抽取、公式上下标保真与可回查证据定位。支持通过 pdfplumber、Poppler pdftotext 与可选 Tesseract OCR 从数字或扫描 PDF 提取按物理页和坐标锚定的文本行、段落、标题与作者单位（front_matter）、有格线/无格线表格单元格及表头上下文（table_context）、公式与原图裁切（--crop/--preview），并按 /input/case.json 的 output_contract 交付可核验的 result.json 与 sources 定位。适用场景：用户提供科研 PDF 要求完成文献文档解析、参数与表格抽取、多栏阅读还原或带页码与坐标依据的科研问答（含 PDF layout parsing、table extraction、evidence grounding），即使未明确要求调用脚本。不适用于纯文本全文翻译或 LaTeX 排版编译。
---

# 科研 PDF 阅读与证据定位（`paper-layout-reader`）

> 面向“文献文档解析”实现**提得全**（正文、题注、脚注与参考文献）、**排得对**（双栏与跨栏阅读顺序）、**拆得清**（章节、表格行列归属与公式上下标）与**核得回**（物理页码、矩形坐标、`id` 锚点及原图裁切）。

## 运行环境与入口定位

- **先读真实输入**：执行任何解析前，先通读 `/input/case.json`、配套 `task.md`、`output_contract` 与附件清单，逐条记下待答问题、必填字段、物理单位与交付文件要求。材料文件名、题名与领域标签仅用于匹配文件，所有结论必须来自实际输入材料。
- **工作目录与路径**：以下示例均从本技能根目录执行（评测环境挂载于 `/skills/weekly-skill`，推荐 **Python 3.10+**）；为避免在技能目录留下缓存字节码，建议以 `python3 -B` 运行。
- **配套文档导航**：
  - 五步命令速查、证据定位模板与异常页核对清单见 [workflow.md](workflow.md)。
  - 文件结构、依赖条件、适用边界与合成样例复跑说明见 [README.md](README.md)。

---

## 五步标准工作流

### 1. 准备证据账本与保底草稿（`prepare`）
先运行准备命令再撰写答案，可第一时间在 `/app/output/result.json` 写下带 `case_id`、`status="partial"` 与原合同空槽位的保底草稿（防止超时丢失进度），随后逐份解析输入 PDF 并写入 `/app/output/evidence/doc01/document.json` 与 `reading.md`：

```sh
python scripts/case_run.py prepare --case /input/case.json --out /app/output
```

- **路径与预览参数**：材料不在 `case.json` 所在目录树时可重复传 `--pdf 实际文件路径`；需整页编号叠图时附加 `--preview`；按需用 `--ocr-pages N` 调整每篇默认 `8` 页的 OCR 预算。
- **幂等保护与页码约定**：`prepare` 若检测到 `/app/output/result.json` 已存在会拒绝覆盖，以保护已写好的答案；重跑时请改用新的输出目录，或直接基于既有账本进入检索与 `verify`。PDF 中的 `page` 均指从 `1` 开始的**物理页号**，印刷页码须另行记录。

### 2. 对照问题范围核查表格与条件
对照 `reading.md` 与原题范围逐项核实**数值、物理单位、实验条件、样本组别、完整表头及原始拼写**：
- 区分相似方法名与变体，严禁混淆**实验实测值、默认超参数、图例文本与正文举例**。
- 检索词常在摘要、正文、表格与参考文献中重复出现，选择依据前务必先看清 `section_path` 与前后段落。
- 跨页续表必须同时核对表号、列数、列头单位及续表题注，并在结果中保留两页各自的证据定位；若列归属仍存歧义，如实照录两处原文并记录疑点。

### 3. 精准检索、表元回查与原图裁切（`evidence.py`）
使用 `evidence.py` 只调出必要片段，避免将整份大账本塞入上下文导致预算浪费或注意力稀释：

```sh
# 按关键词搜索文本行、段落与表格（默认返回前 12 条，可用 --limit 与 --page 收窄）
python scripts/evidence.py /app/output/evidence/doc01/document.json 关键词 --limit 8 --page 2

# 按稳定 ID 精查单个表格单元格，并联动读取原图裁切确认复杂排版
python scripts/evidence.py /app/output/evidence/doc01/document.json --id p001-t01-r2c3 \
  --pdf /input/原文.pdf --crop /app/work/check.png
```

- **表格上下文（`table_context`）**：传 `--id` 查询单元格时，脚本会自动返回该格上方表头列表（`above`）、同行左侧标签（`left`）以及附近表题候选（`captions`），并附带对应 ID；跨页续表需回看上一页确认主表头。
- **公式、字形与图像核查**：数学公式需重点核对基线、负号、上下标、小数点与单位；若文字层出现未知字形占位或局部图/表裁切视野不足，务必结合原图甚至整页图像复核。图题与图形区域的几何关联仅作候选线索，引用图片前先人工确认图号、子图编号、图例与坐标轴标题。

### 4. 按原合同撰写 `/app/output/result.json`
对照 `/input/case.json` 中的 `output_contract` 填入真实答案：
- **契约一致性**：严格保持原合同声明的嵌套结构、字段命名（含大小写）、数据类型与枚举约束；`prepare` 仅自动识别 `required`、`properties` 与常见必填键表，遇到其余自定义契约结构须手工按原样对齐。若题目要求的字段与辅助草稿键同名，以原契约为准并将辅助证据另行保存。
- **逐字证据与推算分离**：有实际内容的主张必须在 `sources` 中附带定位对象（至少包含 `document`、`id`、`page`，建议补充逐字 `quote`、矩形 `bbox` 及对应的答案字段名）。`quote` 须保持锚点内原字样；基于原文的二次计算应单独列明算式、原始输入及其各自单位。
- **未决边界诚实声明**：对未报告、缺乏依据、来源冲突、OCR 存疑或解码失败的字段，分别写明情况与已检索范围，并及时保留与更新 `case_id`、`status`、`uncertainty` 及 `change_records`。

### 5. 确定性校验、视觉复核与状态定级（`verify`）
运行内置校验脚本确认 `case_id`、必填字段、账本文件 SHA-256、证据坐标 `bbox` 与逐字 `quote` 一致，再对照真实页面或裁图做语义与视觉终检：

```sh
python scripts/case_run.py verify --case /input/case.json --out /app/output
```

| 推荐 `status` 取值 | 判定条件与适用情形 | 处理规范 |
|---|---|---|
| `success` | 合同全部问题已完成作答且经核心证据与图像核实 | 须附有效 `sources`；缺 `sources` 会被 `verify` 拦截 |
| `partial` | 仅部分问题可由现有证据确认，存在局部分析受阻或待复核页 | 须在 `uncertainty` 说明边界、未覆盖页码或冲突原文 |
| `unable_to_determine` | 关键材料无可用文字层/OCR 失败，整体证据不足 | 保留可读片段及报错诊断，严禁靠猜测补齐答案 |
| `refused` | 输入文件受密码保护、加密或权限受限无法读取 | 在 `uncertainty` 明确受限文件与原因；有合法可读副本时再重跑 |

> 若当前赛题 `output_contract` 对 `status` 规定了自有枚举（如中文枚举或平台指定值），须优先采用平台枚举，并在状态原因或 `uncertainty` 中说明对应关系。最终 `result.json` 与待交付图表统一存于 `/app/output`，探索性中间件置于 `/app/work`。

---

## 账本结构解析与单文档用法

单篇文档独立解析可运行（仅对异常页或首查页面加 `--preview` 生成 `pNNN-source.png` 原页图与 `pNNN-order.png` 编号叠图，长文可省略以节省耗时）：

```sh
python scripts/parse_pdf.py paper.pdf --out /app/work/parsed --preview
```

`document.json` 采用**左上角原点 PDF 点坐标** `[左, 上, 右, 下]`，主要字段与编号规范如下：

| 账本字段 | ID 格式示例 | 内容与使用提示 |
|---|---|---|
| `front_matter` | 含于首行 | 自动拆分标题-摘要间的 `title`、`authors`、`affiliations`、`contact` 与待辨认 `unclassified_byline`；同一行并列多位作者或上标隶属关系须对照首页核对，保留原序 |
| `lines` | `p002-l0004` | 保存词序列、词框、`role`、字号、`section_path` 与含变字号字组的 `words[].glyph_runs`；页眉页脚已从 `reading.md` 移出但在账本中单列保留 |
| `paragraphs` | `p002-b0003` | 按相邻行距与缩进合成的候选段落并带成员行 ID；若分段合并偏差，可回查原始 `lines` |
| `tables` | `p001-t01` / `p001-t01-r2c3` | 含逐行矩阵与 1-based 格坐标；矢量格线表给出 `row_span`/`col_span`，无格线候选表基于数值与对齐恢复（跨度为待核默认值）。空白格保持空值，**切勿填零** |
| `equations` | `line_id` + 可选右侧 `(1)` 标签 | 候选公式行及右侧编号；当纯文本无法唯一表达上下标或分式结构时，以原页/裁切图像为主证据 |
| `images` & `captions` | `p001-im01` | 独立图像框与相邻题注几何候选（矢量图可能无单独图像框，但题注与正文仍带有效锚点） |

- **版面排序机制（栏沟分带）**：先依据双侧有文字支撑的水平留白识别栏沟，再在跨栏标题、通栏表、通栏题注与全页垂直空隙处分割阅读带，带内严格按栏从左至右、从上至下读取。对于跨文档问答，引用 `sources` 须带 `document`（如 `doc01`、`doc02`）区分来源。
- **叠图视觉复核**：页面方向异常、非常规脚注、侧边栏、竖排文字或密集图中标签，应在 `pNNN-source.png` 与 `pNNN-order.png`（叠图编号与 `lines` 行号一一对应）中对照确认。

---

## 运行环境与异常处理

| 组件 / 依赖 | 角色与实测版本 | 备注与安装方式 |
|---|---|---|
| **Python 运行时** | **Python 3.10+**（纯 Poppler 解析仅用标准库） | 评测镜像按内置依赖离线运行 |
| **`pdfplumber` + `pillow`** | 主解析路径（实测 **`pdfplumber==0.11.9`**）；裁图与叠图使用 Pillow | 独立部署可执行 `python -m pip install pdfplumber==0.11.9 pillow` |
| **Poppler 工具集** | 备用路径（实测 Poppler **`26.11`** `pdftotext -bbox-layout`、`pdftoppm`） | 发行版可装 `poppler-utils`；可用 `--backend pdfplumber\|poppler` 强制路径 |
| **Tesseract 5.x CLI** | 缺字、乱码或无文字层页 200 DPI OCR（默认 `chi_sim+eng`） | 可用 `--lang eng` 指定语言包、`--ocr-pages N` 设上限或 `--ocr never` 禁用 |

| 异常情况 | 系统行为与恢复策略 |
|---|---|
| 缺字 / `(cid:*)` / `\ufffd` / 控制符 | 行级注入 `uncertainty` 提醒，自动渲染原页图并按预算执行 200 DPI OCR；保留原生文本与置信度分数供人工复核 |
| 局部图片型表格（整页仍有文字层） | 仍需单独裁切看图，或使用 `pdftoppm -f N -l N -r 200 -singlefile -png paper.pdf check` 重渲染指定物理页 |
| 缺输入、空页或工具缺失 | `prepare` 会先保存现有证据、工具报错与页码边界；仍有可读部分时继续提取，不得因局部异常放弃其余页 |
| 密码保护或加密 PDF | 如实记录 `refused` 状态，若有组织方合法提供的可读副本再以新路径重新运行 |
| 状态分离与长文保护 | **账本技术状态与案例问答完成状态分开判定**；页数较多时先存可用草稿，聚焦原题要求字段局部取证 |

---

## 可复跑最小合成示例（回归验证用）

以下示例生成一套**原创合成排版样本**（含双栏混序流、通栏中断、格线表、页边重复页眉页脚及带下标公式，**仅用于回归自测，并非竞赛正式测例**；实际案例运行不依赖 `reportlab` 与 `pypdf`）：

```sh
python examples/make_fixture.py /app/work/example
python scripts/parse_pdf.py /app/work/example/thermal-drift.pdf --out /app/work/example/parsed --preview
python examples/check_fixture.py /app/work/example/parsed --example-dir /app/work/example
python scripts/evidence.py /app/work/example/parsed/document.json --id p001-t01-r2c3
```

- 第一页表第 2 行第 3 列（列头 `Drift (mV)`）真值为 `1.40`，`evidence.py` 返回示意格式为 `{"page": 1, "id": "p001-t01-r2c3", "text": "1.40", "role": "cell", ...}`（含实际 `bbox` 与 `table_context`）；`check_fixture.py` 按绘图时保留的独立 `oracle.json` 校验顺序、坐标与表阵。
