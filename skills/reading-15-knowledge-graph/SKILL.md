---
name: provenance-scoped-literature-graph
description: Build an evidence-backed scientific literature knowledge graph and execute provenance-scoped entity lookups, single-edge filters, and two-hop path queries across papers. Trigger whenever extracting scientific entities or relations from literature, disambiguating aliases and homonyms, isolating paper-specific experiments from shared concepts, auditing cross-paper paths, or producing graph.json, queries.json, and result.json with query_graph.py.
---

# Provenance-Scoped Literature Knowledge Graph (文献知识图谱构建与溯源查询)

本 Skill 用于将单篇或多篇科研文献整理为**可溯源、可检索、条件受控**的知识图谱，并通过 `scripts/query_graph.py` 校验图谱证据、隔离单篇实验实例与跨文献共享概念，输出面向科研问答与综述分析的可审计结果。

> **核心原则**：图谱中的每一个实体、别名、关系、条件与查询答案都必须能回溯到 `/input` 原始文献片段；严禁凭借常识脑补未在原文出现的数值、条件、机制或跨文献因果，也严禁修改或绕过 `scripts/query_graph.py` 的校验逻辑。

---

## 一、什么时候触发本 Skill

当任务涉及以下任意场景时触发本 Skill：
- 从 `/input/case.json`、`corpus-manifest.json` 或多篇论文原文构建 `/app/work/graph.json` 与 `/app/output/result.json`
- 需要区分**共享科研概念（`scope: "concept"`）**与**特定论文实验实例（`scope: "<source_id>"`）**
- 需要对材料名称、化学缩写、大小写变体或同名异义词做**实体对齐与消歧**
- 需要用 `scripts/query_graph.py` 执行**实体检索（lookup）**、**单跳条件过滤（filters）**与**受控两跳路径查询（path）**
- 需要输出各文献覆盖度 `source_coverage`、原文段落定位与真实缺失项（`no_match` / `ambiguous`）

---

## 二、四大核心质量标准（评测对齐准则）

### 1. 抽得准：基于原文的真实科研实体与论断
- **只抽取原文明确陈述的对象**：材料、化合物、方法、工艺参数、表征手段、性能指标、机理与结论均须有原文依据，不补全未提及的实验背景或默认属性。
- **强制证据锚定**：每个节点（`nodes[]`）与每条边（`edges[]`）都必须包含非空 `evidence[]`，每条证据含 `source_id`、`paragraph_id`、`quote`（原文精确连续摘录）。
- **数值与单位边界严格匹配**：`query_graph.py` 在校验 `quote` 时对数字做独立边界检查（例如引用中写 `15 mg` 或 `0.5 mg`，不会误判匹配 `5 mg`），不得截断小数点、前后数字或单位。

### 2. 连得对：关系类型、有向性与适用条件一致
- **严守有向三元组语义**：每条边表示为 `(subject, predicate, object)`，明确主语（施动者/测试对象/样品）与客体（目标性质/基底/产物），不可颠倒因果、催化主体或表征对象。
- **保留适用条件与争议口径**：温度、压力、溶剂、浓度、pH、扫描速率、测试气氛或样品批次等限定信息必须保留在 `edges[].conditions`（规范化非空字符串）与对应 `evidence[].quote` 中，且有原文支撑；不得把局部条件下的实验结论泛化为无条件结论。
- **单条边归属单一文献**：每条边必须声明 `source_id`，且只能引用该 `source_id` 内的段落证据，禁止把两篇论文的句子拼在同一条边上伪造直接关系。

### 3. 对得齐：别名、缩写、同形词消歧与作用域隔离
- **别名必须有原文出处**：可将全称、缩写、化学式或大小写变体放入 `nodes[].aliases`，但 `query_graph.py` 只会为在节点自身 `evidence[].quote` 中真实出现的 `label` 与 `aliases` 建检索索引；禁止凭记忆塞入原文未出现的别名。
- **同名异义与异构体保持分离**：相同缩写或术语在不同文献中若指向不同物质、材料形态或物理量，应保留为独立节点（或标注不同 `scope`），由检索阶段返回 `matched` 或显式 `ambiguous`，不得强行合并。
- **严格隔离实验实例与共享概念**：
  - `"concept"` 为保留作用域名称，**绝对不可**作为 `sources[].id`。
  - 特定论文中的某批次样品、特定测定数据节点，其 `scope` 必须设为该论文的 `source_id`，且所有 `evidence[].source_id` 必须与该 `scope` 一致。
  - 可被多篇文献共同讨论的通用材料、标准反应、物理概念或测试方法节点，方可设为 `scope: "concept"`。

### 4. 查得到、回得去：可执行查询、覆盖度与缺口透明
- **构建真实可验证查询**：在 `graph.json` 的 `queries[]` 中设计至少 3 条与研究问题对应的有效查询（每条 `id` 唯一），综合运用节点检索、单边条件过滤与两跳路径查询。
- **跨文献跳转受共享概念约束**：两跳路径查询（`path` 长度固定为 2）默认 `allow_cross_source: false`；只有显式设置 `allow_cross_source: true` 且中间桥接节点为 `scope: "concept"` 时，才允许从一篇文献的边跳转到另一篇文献的边。
- **完整保留查询反馈与原文回溯**：保留 `query_graph.py` 生成的 `source_coverage`（各文献覆盖到的 `node_ids`、`edge_ids`、`matching_query_ids`）、`matched` / `ambiguous` / `no_match` 状态及每条路径的 `evidence` 定位，如实暴露文献未覆盖的缺口。

---

## 三、标准工作流（从 `/input` 到 `/app/output/result.json`）

1. **读取任务与语料清单**
   - 检查 `/input/case.json`、`corpus-manifest.json` 及全部文献全文。
   - 提取每篇文献稳定的 `source_id` 与段落映射 `passages`（`paragraph_id -> 原文段落文本`），确认无任何文献使用 `"concept"` 作为 `source_id`。

2. **构建 `/app/work/graph.json`**
   - **`sources`**：数组，每项含 `id` 与 `passages`（字典）。
   - **`nodes`**：数组，每项含 `id`、`label`、`scope`（特定 `source_id` 或 `"concept"`）、可选 `aliases`、`evidence`（`[{source_id, paragraph_id, quote}]`）。
   - **`edges`**：数组，每项含 `id`、`subject`、`predicate`、`object`、`source_id`、可选 `conditions`（非空条件字符串，例如 `"temperature = 25 C"`）、`evidence`。
   - **`queries`**：数组，每项含唯一 `id`，且为以下三类之一：
     - **节点检索**：`{"id": "...", "lookup": {"term": "<名称或别名>", "source_id": "<可选，限定论文>"}}`
     - **单边过滤**：`{"id": "...", "filters": {<字段: 值>}}`，支持字段限于 `subject`、`object`、`predicate`、`source_id`、`conditions`（每个字段值均须为非空字符串，按 NFC 归一化与单空格折叠精确匹配）。
     - **两跳路径查询**：`{"id": "...", "start": "<节点id或名称>", "allow_cross_source": false, "path": [<步1>, <步2>]}`，其中每步含 `"direction": "out" | "in"` 与 `"filters": {...}`（步数必须严格为 2，单次最多返回 `MAX_ROUTES = 100` 条，超出时输出 `"truncated": true`）。

3. **运行官方图谱校验与查询脚本**
   ```bash
   python3 /skills/weekly-skill/scripts/query_graph.py /app/work/graph.json --out /app/work/queries.json
   ```
   （若当前环境 Skill 安装在其他路径，按实际路径调用 `scripts/query_graph.py`，不得改动脚本本身。）
   - 脚本成功退出后，检查 `/app/work/queries.json` 与标准输出中的 `sources`、`nodes`、`edges`、`queries` 计数及 `source_coverage`。
   - 若脚本报错退出（如未知 `source_id`/`node_id`、实例节点与证据来源不一致、`"concept"` 误用为 `source_id`、引号摘录在对应段落中匹配失败、`path` 步数非 2 或使用非法过滤字段），必须回到 `/input` 原文核对并修正 `graph.json` 后重跑。

4. **汇总交付 `/app/output/result.json`**
   - 基于 `/app/work/graph.json` 与 `/app/work/queries.json` 生成最终 `/app/output/result.json`，确保实体、关系、条件、查询答案、`source_coverage`、原文定位（`source_id`、`paragraph_id`、`quote`）与 `no_match` / `ambiguous` 缺口说明完全一致。

---

## 四、最小示例（仅用于说明 `graph.json` 合法结构）

> 注意：以下 `studies_material` 示例仅用于演示 `scope`、`aliases`、`conditions` 与三类 `queries` 的字段结构；实际解题时**必须**全部替换成从当前 `/input` 文献中抽取的真实实体、段落与引用。

```json
{
  "sources": [
    {
      "id": "paper-a",
      "passages": {
        "p1": "Catalyst Alpha (CA-1) reduced nitrate at 25 C with 92% conversion."
      }
    },
    {
      "id": "paper-b",
      "passages": {
        "p2": "CA-1 relies on copper active sites under neutral pH."
      }
    }
  ],
  "nodes": [
    {
      "id": "n-ca1",
      "label": "Catalyst Alpha",
      "scope": "concept",
      "aliases": ["CA-1"],
      "evidence": [
        {"source_id": "paper-a", "paragraph_id": "p1", "quote": "Catalyst Alpha (CA-1)"},
        {"source_id": "paper-b", "paragraph_id": "p2", "quote": "CA-1"}
      ]
    },
    {
      "id": "n-nitrate-a",
      "label": "nitrate",
      "scope": "paper-a",
      "evidence": [
        {"source_id": "paper-a", "paragraph_id": "p1", "quote": "reduced nitrate at 25 C"}
      ]
    },
    {
      "id": "n-cu",
      "label": "copper active sites",
      "scope": "paper-b",
      "evidence": [
        {"source_id": "paper-b", "paragraph_id": "p2", "quote": "copper active sites under neutral pH"}
      ]
    }
  ],
  "edges": [
    {
      "id": "e1",
      "subject": "n-ca1",
      "predicate": "reduces",
      "object": "n-nitrate-a",
      "source_id": "paper-a",
      "conditions": "temperature = 25 C",
      "evidence": [
        {"source_id": "paper-a", "paragraph_id": "p1", "quote": "Catalyst Alpha (CA-1) reduced nitrate at 25 C with 92% conversion."}
      ]
    },
    {
      "id": "e2",
      "subject": "n-ca1",
      "predicate": "uses_site",
      "object": "n-cu",
      "source_id": "paper-b",
      "conditions": "pH = neutral",
      "evidence": [
        {"source_id": "paper-b", "paragraph_id": "p2", "quote": "CA-1 relies on copper active sites under neutral pH."}
      ]
    }
  ],
  "queries": [
    {
      "id": "q-lookup",
      "lookup": {"term": "CA-1"}
    },
    {
      "id": "q-filter",
      "filters": {"predicate": "reduces", "conditions": "temperature = 25 C"}
    },
    {
      "id": "q-two-hop",
      "start": "n-nitrate-a",
      "allow_cross_source": true,
      "path": [
        {"direction": "in", "filters": {"predicate": "reduces"}},
        {"direction": "out", "filters": {"predicate": "uses_site"}}
      ]
    }
  ]
}
```

---

## 五、硬性边界与红线

- **禁止脑补与凑边**：原文未提供的关系、条件或参数，宁可在查询中返回 `no_match` 并在输出中如实记录文献缺口，也不得虚构节点、边或摘录。
- **禁止修改核心脚本**：`scripts/query_graph.py` 为确定性校验与查询引擎，不得修改、绕过或弱化其中任何校验规则。
- **禁止越界跨文合并**：`scope` 为具体 `source_id` 的实验实例节点不得引用其他文献的 `evidence`，且不能作为跨文献两跳路径的桥接中继。
- **禁止脱离工作流交付**：必须基于已执行并零报错退出的 `query_graph.py` 产物生成 `/app/output/result.json`，不得手写伪造 `queries.json` 或 `source_coverage`。
