#!/usr/bin/env python3
"""query_graph.py — 图谱查询：按实体/关系/文档取子图，全部结果带证据。

用法: python3 query_graph.py graph.json <查询文件 queries.json> --out answers.json

queries.json: [{"id","question","type":"entity|relation|document|path2","param":"..."}]
  entity    param=实体名或id → 其一跳邻居子图（入+出），每边带证据与置信度;
  relation  param=关系词 → 该关系类型的全部边（示例至多 20 条）;
  document  param=文档名 → 该文档贡献的全部节点与边;
  path2     param="A::B" → A 到 B 的两跳路径（A→X→B），每段带证据;
无法回答的查询如实标 answerable:false + 原因（实体不存在/无路径/关系无实例）。
"""
import argparse
import json
import os


def neighbors(graph_doc, query_key):
    """Resolve an entity by ID, name, or alias and return its 1-hop incoming/outgoing subgraphs."""
    node_ids = {node["id"] for node in graph_doc["nodes"]}
    name_index = {}
    for node in graph_doc["nodes"]:
        name_index.setdefault(node["name"], node["id"])  # 先出现者优先（重复节点是待合并状态，validate 会列出）
        for alias in node.get("aliases", []):
            name_index.setdefault(alias, node["id"])
    target_id = query_key if query_key in node_ids else name_index.get(query_key)
    if not target_id:
        return None
    outgoing = [edge for edge in graph_doc["edges"] if edge["subject"] == target_id]
    incoming = [edge for edge in graph_doc["edges"] if edge["object"] == target_id]
    return {
        "entity": target_id,
        "out": [
            {
                "predicate": edge["predicate"],
                "to": edge["object"],
                "evidence": (edge.get("evidence_quote") or "")[:120],
                "source": edge.get("source_doc"),
                "confidence": edge.get("confidence"),
            }
            for edge in outgoing
        ],
        "in": [
            {
                "predicate": edge["predicate"],
                "from": edge["subject"],
                "evidence": (edge.get("evidence_quote") or "")[:120],
                "source": edge.get("source_doc"),
                "confidence": edge.get("confidence"),
            }
            for edge in incoming
        ],
    }


def main():
    """Execute entity, relation, document, and path2 graph queries and write structured answers."""
    cli = argparse.ArgumentParser()
    cli.add_argument("graph_json")
    cli.add_argument("queries_json")
    cli.add_argument("--out", required=True)
    parsed_args = cli.parse_args()

    with open(parsed_args.graph_json, encoding="utf-8") as graph_handle:
        graph_doc = json.load(graph_handle)
    with open(parsed_args.queries_json, encoding="utf-8") as queries_handle:
        query_list = json.load(queries_handle)

    answers = []
    for query_item in query_list:
        query_type, query_param = query_item.get("type"), query_item.get("param", "")
        answer_record = {"id": query_item.get("id"), "question": query_item.get("question"), "type": query_type}

        if query_type == "entity":
            neighbor_data = neighbors(graph_doc, query_param)
            if not neighbor_data:
                answer_record.update(answerable=False, reason=f"实体「{query_param}」不在图谱中（含别名检索）")
            else:
                answer_record.update(answerable=True, **neighbor_data)
        elif query_type == "relation":
            matched_edges = [edge for edge in graph_doc["edges"] if edge.get("predicate") == query_param][:20]
            answer_record.update(
                answerable=bool(matched_edges),
                reason=None if matched_edges else f"关系「{query_param}」无实例",
                edges=[
                    {field: edge.get(field) for field in ("subject", "predicate", "object", "source_doc", "confidence")}
                    for edge in matched_edges
                ],
            )
        elif query_type == "document":
            doc_node_ids = [node["id"] for node in graph_doc["nodes"] if node.get("source_doc") == query_param]
            doc_edges = [edge for edge in graph_doc["edges"] if edge.get("source_doc") == query_param]
            answer_record.update(
                answerable=bool(doc_node_ids or doc_edges),
                nodes=len(doc_node_ids),
                edges=len(doc_edges),
                reason=None if (doc_node_ids or doc_edges) else f"文档「{query_param}」无贡献记录",
                edge_list=[
                    {field: edge.get(field) for field in ("id", "subject", "predicate", "object")}
                    for edge in doc_edges[:30]
                ],
            )
        elif query_type == "path2":
            start_key, _, end_key = query_param.partition("::")
            start_sub, end_sub = neighbors(graph_doc, start_key), neighbors(graph_doc, end_key)
            if not start_sub or not end_sub:
                answer_record.update(answerable=False, reason="路径端点实体不存在")
            else:
                bridge_ids = {item["to"] for item in start_sub["out"]} & {item["from"] for item in end_sub["in"]}
                paths = []
                for mid_id in bridge_ids:
                    hop1_edge = next(
                        edge
                        for edge in graph_doc["edges"]
                        if edge["subject"] == start_sub["entity"] and edge["object"] == mid_id
                    )
                    hop2_edge = next(
                        edge
                        for edge in graph_doc["edges"]
                        if edge["subject"] == mid_id and edge["object"] == end_sub["entity"]
                    )
                    paths.append({
                        "via": mid_id,
                        "step1": {
                            "predicate": hop1_edge["predicate"],
                            "evidence": (hop1_edge.get("evidence_quote") or "")[:120],
                        },
                        "step2": {
                            "predicate": hop2_edge["predicate"],
                            "evidence": (hop2_edge.get("evidence_quote") or "")[:120],
                        },
                    })
                answer_record.update(
                    answerable=bool(paths),
                    reason=None if paths else "两跳内无路径",
                    paths=paths[:10],
                )
        else:
            answer_record.update(answerable=False, reason=f"未知查询类型 {query_type}")
        answers.append(answer_record)

    query_result = {
        "answers": answers,
        "stats": {"total": len(answers), "answerable": sum(1 for item in answers if item.get("answerable"))},
    }
    _write(parsed_args.out, query_result)
    print(f"queries={query_result['stats']['total']} answerable={query_result['stats']['answerable']}")


def _write(dest_path, payload):
    """Ensure parent directory exists and write JSON output in UTF-8."""
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    with open(dest_path, "w", encoding="utf-8") as out_handle:
        json.dump(payload, out_handle, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
