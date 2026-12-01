---
name: evidence-linked-paper-notes
description: 从科研论文构建按原文章节对齐的结构化笔记或文献卡片，确保每项研究发现、定量数值、成立条件与局限都有精确可回查的原文段落锚点与逐字引文，并通过确定性脚本核验引文匹配与数值边界。支持 JATS XML（含表格行与脚注）、Markdown、纯文本与可检索 PDF（pdftotext 或 pypdf 物理页回退）。适用场景：科研文献阅读笔记、结构化论文卡片、章节对齐摘要、带出处依据的定量问答与文献综述前整理（含 evidence-linked paper notes、section-aligned reading、literature summary），即使任务未明确提到脚本名。不适用于纯全文机器翻译或 LaTeX 排版编译。
---

# 证据关联的科研阅读笔记（`evidence-linked-paper-notes`）

> 围绕“文献总结与结构化笔记”实现**对得上**（保留原文章节与论证顺序）、**留得住**（方法、数据、对比组、单位与成立条件）、**找得回**（来源 ID、锚点 ID 与逐字引文）与**用得上**（脚本核验后交付对齐 `output_contract` 的结构化 `result.json`）。

## 运行环境与入口定位

- **先读合同与材料**：在 Harbor 环境下，优先通读 `/input/case.json`、配套 `task.md` 与实际输入文件，明确 `case_id`、目标范围与 `output_contract` 声明的 JSON 键名、类型及附属产物要求。中间文件存放于 `/app/work`，最终成品 `result.json` 与要求交付物存于 `/app/output`。独立使用时按实际传入文献和指定输出路径运行。
- **核心脚本与配套文档**：脚本基于 **Python 3.9+** 运行；处理 PDF 时优先调用系统 `pdftotext`，未安装时回退至 `pypdf` 按物理页提字（若出现回退提示，务必对照渲染页复查多栏分栏顺序、公式与表格）。操作速查见 [workflow.md](workflow.md)，环境与限制说明见 [README.md](README.md)。

---

## 第一步：建立来源索引与版面勘察

动笔整理前先建立位置索引，为每个段落、表行或脚注分配稳定锚点（`p0001`、原文路径与章节树），避免页码偏移或跨版本混淆：

1. **辨识文献与版本边界**：核对论文题名、版本、源文件清单与任务覆盖范围，保持各来源身份独立；同一论文的不同文件格式（如 XML 与 PDF）视作同一来源的不同表征。
2. **生成位置索引**：JATS XML、Markdown、纯文本或可检索 PDF 均优先保留原出版商段落 ID、物理 PDF 页号及带编号的图表标签。在技能目录或 `/skills/weekly-skill` 下执行：

   ```sh
   python3 scripts/evidence.py index /input/paper.xml --source-id paper --out /app/work/paper.index.json
   ```

   - 输入为多篇文献时分别导出为不同 `--source-id` 的索引文件。
   - **索引机制说明**：JATS XML（`.xml`/`.nxml`）会同时索引正文段落、标题、图表题注、脚注（`JATS footnote ...`）及按表行展开的独立行锚点（`..., row N`）；PDF 会标注物理页码及提字位置；`Markdown`（`.md`）按 `#` 标题层级记录章节与行范围。
3. **检查索引告警与异常页**：通读索引确认章节顺序是否完整，严格保留论文真实标题树与原节序。遇到疑似分栏混乱、公式断行、图表题注错位、单位模糊或表格单元格跨列，回到源文件对应页面核实；扫描页需调用可用 PDF 渲染器或 OCR 逐段对照原页图像确认，并明确记下无法读取的页码或文件；结构化 JSON 材料直接使用其原始段落 ID 或字段路径与原文逐字对照。

---

## 第二步：构建结构化笔记与证据绑定

### 1. 字段结构与核心要素
优先严格对齐 `case.json` 的 `output_contract`；当调用方未限定输出模式时，采用下列文献卡片通用保底字段组织输出：

| 保底字段 | 内容与编写规范 |
|---|---|
| `research_question` | 研究拟解决的核心问题与假设边界 |
| `data` | 研究对象/样本/数据集、规模、时间点与纳入排除范围 |
| `method` | 实验设计、干预/模型条件、基线或对照组（Comparator）及评估指标 |
| `findings` | 主要定量/定性发现，完整保留**数值、符号、比较关系、物理单位、条件与不确定区间** |
| `conclusion` | 作者结论与主要机制解释 |
| `limitations` | 原文局限性、适用前提或外部有效性边界 |
| `sections` | 严格按原文真实章节先后组织的逐节笔记清单 |

- **事实分层与来源归属**：保持源标题与唯一标识符；明确区分**实测结果**、**作者解释**、**读者自身推算**与**文中转述的既有文献结果**（转述前人工作须写清其引文出处）。

### 2. 原子主张与最小证据绑定规范
- **一卡一论断**：每条实质性论断独立成条，绑定来源标识（`source_id`）、精确位置（`locator`：JATS 段落 ID、章节+段号、物理 PDF 页与块号、图号或表单元格）及最短充分逐字引文（`quote`）。
- **跨段联合支撑与边界诚实**：若单条论断的条件与结论分居两处（例如正文给结果、另一段或表注给条件），**同时引用两处**并注明各自支撑的语义部分。遇材料缺失、数据冲突或页面不可读，使用合同规定的 `status` 与 `uncertainty` 字段详述缺口及人工复查建议；**仅当材料清晰可读且确认已检索全篇未见事实时**，才可标注 `not_reported`。

---

## 第三步：核验引文、数值符号与交付终检（`check`）

撰写最终交付前，将所有已核对主张整理为临时 JSON 数组 `/app/work/evidence.json`（每项含唯一 `id`、`claim` 文本及 `evidence` 列表；每条引用含索引中的 `source_id`、`anchor_id` 与该锚点块内逐字连续出现的 `quote`；跨文件主张可传入多个索引）：

```sh
python3 scripts/evidence.py check /app/work/evidence.json /app/work/paper.index.json
```

### 校验机制与人工复核红线
脚本返回退出码 `0`（`status: "pass"`）前须修清缺失锚点、改写引号导致的 `quote_mismatch` 及未出现在对应引文中的数值；同时须明确**脚本核验不替代语义人工复核**，重点排查以下四类易错边界：

1. **全值与边界防串**：确保完整印出符号、小数点与单位——例如引文只包含 `15 mg` 或 `0.5 mg` 时，不能支撑 `5 mg` 的主张（脚本会自动拦截纯数字边界截断，仍须核查前后单位一致性）。
2. **比较算符方向不可反转**：原文 `p < 0.05` 绝不能改写为 `p > 0.05`（脚本按文本等价处理 `≤` 与 `<=` 等符号拼写，但语义方向、定性措辞与范围限定必须回读整段原文）。
3. **JATS XML 表格行锚点与表头/脚注联动**：在 JATS 索引中，表内数据请引用**行级锚点**（包含原表位置与 1-based 行序号）。当某格数值的单位、统计口径或人群范围由表头行或表格脚注（`table-wrap-foot` / `fn`）决定时，**分别引用行锚点、表头行与原脚注 ID**，归属前先核实正文或表格中的呼应角标（callout）。
4. **交付合同终检**：对照 `/input/case.json` 复核最终 `/app/output/result.json` 的 `case_id`、`output_contract` 全字段名/类型、有效 `evidence` 与诚实的 `partial`/`incomplete` 状态说明。

---

## 最小可复跑示例（合成样例，仅作接口演示）

假设存在一份合成 Markdown 文献 `paper.md`（实际运行请替换为真实输入），包含 `Results` 章节及正文句：`At 25 °C, the test recorded a 12% decrease after 5 min.`

1. 运行建索引命令：
   ```sh
   python3 scripts/evidence.py index paper.md --source-id paper --out /app/work/paper.index.json
   ```
2. 根据索引返回的锚点 `p0001` 编写 `/app/work/evidence.json` 并核验：
   ```json
   [
     {
       "id": "F1",
       "claim": "A 12% decrease was recorded after 5 min at 25 °C.",
       "evidence": [
         {
           "source_id": "paper",
           "anchor_id": "p0001",
           "quote": "At 25 °C, the test recorded a 12% decrease after 5 min."
         }
       ]
     }
   ]
   ```
   ```sh
   python3 scripts/evidence.py check /app/work/evidence.json /app/work/paper.index.json
   ```
   核验输出为 `{"status": "pass", "claims": 1, "valid_citations": 1, "failures": []}`（退出码 `0`）。
