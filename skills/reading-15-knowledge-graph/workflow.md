# Provenance-Scoped Literature Graph Quick Workflow (`阅读15`)

本文件为 `SKILL.md` 的配套快速操作参考，提供命令行调用、`graph.json` 最小结构模板与提交前核对清单。

---

## 1. CLI 快速调用

```bash
python3 /skills/weekly-skill/scripts/query_graph.py /app/work/graph.json --out /app/work/queries.json
```

> 若 Skill 安装在其他目录，请替换为对应目录下的 `scripts/query_graph.py`；切勿修改脚本源码。

- **输入**：`/app/work/graph.json`（含 `sources`、`nodes`、`edges`、`queries`）
- **输出文件**：`/app/work/queries.json`（含每条查询的结果状态与详情、`source_coverage`）
- **标准输出**：JSON 摘要（`sources`、`nodes`、`edges`、`queries` 计数与 `source_coverage`）

---

## 2. `graph.json` 骨架模板（覆盖三类查询）

```json
{
  "sources": [
    {
      "id": "<source_id_1>",
      "passages": {
        "<paragraph_id>": "<exact passage text>"
      }
    }
  ],
  "nodes": [
    {
      "id": "<node_id_concept>",
      "label": "<canonical label>",
      "scope": "concept",
      "aliases": ["<alias present in quote>"],
      "evidence": [
        {"source_id": "<source_id_1>", "paragraph_id": "<paragraph_id>", "quote": "<exact quote>"}
      ]
    },
    {
      "id": "<node_id_instance>",
      "label": "<instance label>",
      "scope": "<source_id_1>",
      "evidence": [
        {"source_id": "<source_id_1>", "paragraph_id": "<paragraph_id>", "quote": "<exact quote>"}
      ]
    }
  ],
  "edges": [
    {
      "id": "<edge_id>",
      "subject": "<node_id>",
      "predicate": "<relation_name>",
      "object": "<node_id>",
      "source_id": "<source_id_1>",
      "conditions": "<condition string>",
      "evidence": [
        {"source_id": "<source_id_1>", "paragraph_id": "<paragraph_id>", "quote": "<exact quote>"}
      ]
    }
  ],
  "queries": [
    {"id": "q1", "lookup": {"term": "<alias or label>"}},
    {"id": "q2", "filters": {"predicate": "<relation_name>", "conditions": "<condition string>"}},
    {
      "id": "q3",
      "start": "<node_id or term>",
      "allow_cross_source": true,
      "path": [
        {"direction": "out", "filters": {"predicate": "<p1>"}},
        {"direction": "out", "filters": {"predicate": "<p2>"}}
      ]
    }
  ]
}
```

---

## 3. 提交前自检清单

1. **ID 与作用域唯一合法**：没有任何 `source_id` 为 `"concept"`；所有节点 `id`、边 `id`、查询 `id` 全局唯一；所有 `scope != "concept"` 的实例节点仅引用同源 `source_id` 段落证据。
2. **证据与别名真值核验**：所有 `quote` 在指定 `sources[source_id].passages[paragraph_id]` 中原文存在（数字与小数/单位边界完整）；每个 `alias` 在该节点自己的 `quote` 中出现。
3. **条件与有向性正确**：边的 `subject`/`predicate`/`object` 方向与实验限定条件 `conditions` 如实反映原文。
4. **查询覆盖完整**：至少包含 3 条查询，合理覆盖 `lookup`、`filters`（仅限 `subject`/`object`/`predicate`/`source_id`/`conditions`）与两步 `path`（跨文献时设置 `allow_cross_source: true` 且中间节点为 `scope: "concept"`）。
5. **工具闭环运行成功**：`query_graph.py` 退出码为 `0`，`/app/work/queries.json` 已生成，`source_coverage` 与 `no_match`/`ambiguous` 状态已同步写入 `/app/output/result.json`。
