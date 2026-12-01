# 输出格式与最小接口示例

本文件约定 Skill 的中间数据格式、最终交付文件及核验口径。文中所列示例均为**合成接口示例，不是平台正式案例结果，也不代表任何真实论文结论**。原任务的 `output_contract` 始终具有最高优先级。

## 1. 原文单位 `units.jsonl`

每行一个 UTF-8 JSON 对象。普通正文按句拆分，标题、公式、表格或参考条目可作为单个单位。主要字段如下：

| 字段 | 类型 | 含义 |
|---|---|---|
| `unit_id` | string | 全局唯一句级 ID，如 `P0007-S02` |
| `paragraph_id` | string | 段落 ID，如 `P0007`；同段句子共用该 ID |
| `sentence_index` | integer | 段内句序，从 1 开始 |
| `pages` | integer array | PDF 输入为物理页码；纯文本输入为换页符划分的逻辑页码，跨页段可有多个页码 |
| `source_type` | string | `pdf` 或 `text`，决定页码定位口径 |
| `section` | string | 最近识别到的章节候选；未知时为 `Unknown` |
| `kind` | string | `title`、`heading`、`body`、`caption`、`table`、`formula`、`reference`、`running_header`、`page_footer` 或 `other` |
| `source` | string | 用于翻译的规范化原文，不含目标语言译文 |
| `normalization` | string array | 断词、换行等规范化记录；无则为空数组 |
| `status` | string | 提取后固定为 `pending` |
| `target` | string | 提取后为空字符串 |
| `term_ids` | string array | 提取后为空数组 |
| `translation_note` | string | 提取后为空字符串 |
| `relation_checked` | boolean | 提取后为 `false` |
| `uncertainty` | string | 未决问题；无则为空字符串 |
| `exclusion_reason` | string | 排除理由；未排除则为空字符串 |

`pages.json` 是逐页原始提取结果，用于回查规范化前的换行和跨页位置。`manifest.json` 的 `source_sha256` 用于确认所处理材料，`status`、`exit_code` 和 `handoff` 用于判断提取是否成功及如何接管。脚本只进行机械分段，章节与类型是候选标签，Agent 必须对影响翻译范围的标签进行核查。

无可用文字时提取脚本返回 2；缺失输入、解析失败或参数错误返回 3。脚本尽量把这些失败写入 `manifest.json`，而不是只输出控制台错误。空纯文本的接管动作是提供非空 UTF-8 原文；扫描 PDF 才进入渲染/OCR 分支。

## 2. 译文 `translation.jsonl`

从范围内原文单位复制而来，每行仍对应一个 `unit_id`。不得更改 `unit_id`、`paragraph_id`、`pages`、`source_type` 或 `source`；确需修正分段时，应先修正范围单位并记录变更，再重新生成译文文件，不能只在译文文件中静默改原文。

允许的状态：

| 状态 | 使用条件 | 必需说明 |
|---|---|---|
| `translated` | 已完整翻译 | 非空 `target`、非空 `translation_note` |
| `preserved` | 公式、参考条目等按任务要求原样保留 | `target` 必须与 `source` 完全相同，并说明保留依据 |
| `uncertain` | 已给译文但存在真实未决问题 | 非空 `uncertainty`，且 `target` 含 `⟦UNCERTAIN: 具体原因⟧` |
| `untranslated` | 当前无法翻译 | `target` 含 `⟦UNTRANSLATED: 具体原因⟧`，并说明人工接管位置 |
| `excluded` | 页眉页脚或任务明确排除的内容 | 非空 `exclusion_reason`；不得用于逃避范围内难译内容 |
| `pending` | 尚未处理 | 最终交付前必须处理；仅用于中间保存 |

`translation_note` 应提供可检查的译法依据，例如“采用术语 T003；保留 only if 的必要条件；which 回指上一名词短语”。不要求为普通句写长篇翻译评论，但“已翻译”“无误”不构成依据。

`relation_checked` 是人工语义核对声明，只有在实际检查否定、限定、因果、让步、条件和情态后才能设为 `true`。脚本会在原文出现相关标记而字段未确认时报告错误，但字段为真也不自动证明语义正确。

## 3. 术语表 `glossary.csv`

使用带表头的 UTF-8 CSV，列顺序如下：

```csv
term_id,source,target,source_variants,forbidden_targets,basis
```

- `term_id`：稳定且唯一，建议使用 `T001`、`T002`；
- `source`：原文首选术语；
- `target`：全篇锁定译名，区分大小写；
- `source_variants`：原文复数、缩写或拼写变体，以 `|` 分隔；
- `forbidden_targets`：本任务明确禁用的旧译名或误译，以 `|` 分隔；无则留空；
- `basis`：用户指定、原文定义位置、权威来源或待核说明。

术语变体只用于识别原文，不代表允许多个目标译名。改变 `target` 后，必须回填所有相关译文并重跑审计。

## 4. 自动审计口径

`audit_translation.py` 使用 Python 标准库，无第三方依赖：

```sh
python "$SKILL_DIR/scripts/audit_translation.py" \
  --units "/app/work/scope_units.jsonl" \
  --translations "/app/work/translation.jsonl" \
  --glossary "/app/work/glossary.csv" \
  --out "/app/work/audit.json"
```

审计包括：

1. 单位缺失、重复、未知 ID 和源文/定位字段被改动；
2. 空译文、状态与标记不匹配、保留条目被改动、排除或不确定性未说明；
3. 数字及科学计数法、百分比、常见数量单位、方括号数字引用、DOI/URL、LaTeX 数学片段和图表/公式编号的保留；
4. 原文术语及变体对应的锁定译名、`term_ids` 回填和禁用译名；
5. 否定、限定、因果、让步、条件和情态触发词的 `relation_checked` 确认。

输出含 `passed`、`complete`、状态计数、错误、警告、逐单位问题及 `summary.metrics`。发现错误时退出码为 1；使用 `--require-complete` 且仍有 `pending`、`untranslated` 或 `uncertain` 时退出码为 2。退出码非零不是可忽略警告，必须查看实际 JSON 和 stderr。

指标口径如下：结构完成率以非 `excluded` 单位为分母，仅统计 `translated` 与 `preserved`；术语符合率以“源单位—命中术语条目”检查次数为分母；数字、单位、引用、公式、DOI/URL 和标签保留率以实际含相应源要素的单位为分母；关系核对率以含触发词且需要翻译的单位为分母。无适用要素时指标为 `null`，不得解释为 100%。`metric_counts` 给出相应通过数和总数。上述比率用于同口径复核，不自动生成基础 Agent 对照结论，也不等于语义准确率。

自动标签检查当前面向英文源标签及中/英文目标标签；其他目标语言需人工核对。数字或标记通过不等于句意通过；合理的中文表达变化也可能产生需要人工判断的警告。

## 5. 双语 Markdown

```sh
python "$SKILL_DIR/scripts/render_bilingual.py" \
  --units "/app/work/scope_units.jsonl" \
  --translations "/app/work/translation.jsonl" \
  --glossary "/app/work/glossary.csv" \
  --audit "/app/work/audit.json" \
  --case-id "synthetic-demo" \
  --source-name "synthetic.txt" \
  --out "/app/output/bilingual.md"
```

文档按段落组织，每行同时给出句级 ID、原文、译文、术语和译法依据，并附术语表、审计摘要与不确定性。Markdown 表格中的换行以 `<br>` 保留；这不改变结构化 JSONL 中的真实换行。

## 6. `result.json` 与变更记录

平台结果文件必须包含原 `output_contract` 的所有字段和实际 `case_id`。若契约另含 `status`、`sources`、`uncertainty` 或产物字段，应按其定义填写；不要假定可以任意增加字段。若契约允许附加信息，推荐记录：

- 主译文或契约指定的产物路径；
- 实际来源文件名、SHA-256、页码和单位 ID；
- 完成状态及范围统计；
- 未报告、不可辨、材料冲突和待核译名；
- 真实发生的提取修正、术语变更和审计修复。

`change_records.jsonl` 每行记录一次实际变更，推荐字段为 `sequence`、`unit_id`、`field`、`before`、`after`、`reason`。无需虚构时间戳；顺序号必须真实递增。若某项契约字段禁止附加内容，则把变更记录保存在独立产物中，不破坏 schema。

## 7. 最小合成接口示例

**输入（合成文本，非正式案例）：**

```text
Abstract

The demo device retains 95% of its capacity after 10 cycles, but only if the temperature remains at 25 °C [1].
```

**调用：** 将上述内容保存为 `synthetic.txt`，先运行以下命令，再建立含 `capacity retention` / `容量保持率` 的术语表，复制单位并填写译文，最后运行第 4、5 节所示审计和双语渲染命令。

```sh
python "$SKILL_DIR/scripts/prepare_source.py" \
  --source "/app/work/synthetic.txt" \
  --out "/app/work/source"
```

**示意单位译文（合成）：**

```json
{"unit_id":"P0002-S01","paragraph_id":"P0002","sentence_index":1,"pages":[1],"source_type":"text","section":"Abstract","kind":"body","source":"The demo device retains 95% of its capacity after 10 cycles, but only if the temperature remains at 25 °C [1].","normalization":[],"status":"translated","target":"该演示器件在 10 次循环后仍保持其容量的 95%，但仅当温度维持在 25 °C 时成立 [1]。","term_ids":[],"translation_note":"直译；保留 but 的转折与 only if 的必要条件；数字、单位和引用 [1] 原样保留。","relation_checked":true,"uncertainty":"","exclusion_reason":""}
```

此例只演示接口。真实任务必须实际读取论文、建立真实术语表并覆盖任务要求的全部范围。


## 用完整范围复核保留率

特征保留率的分母覆盖范围内容中全部未排除的适用源句（含待译及缺失句）。已依任务要求原样保留的条目仅校验原文一致性，不计入术语翻译与逻辑关系人工确认的分母。发布对照数据时，须保证原文范围、排除规则、术语表及脚本版本口径完全一致，并同时给出各项的通过数与分母。
