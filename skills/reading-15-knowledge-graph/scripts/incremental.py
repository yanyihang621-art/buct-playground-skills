#!/usr/bin/env python3
"""incremental.py — 增量更新：新论文图谱并入既有图谱，保留既有编号。

用法: python3 incremental.py base_graph.json new_graph.json --out merged.json --report merge_report.json

规则:
  - 新节点 id 冲突时自动重编（N001→Nxxx），既有节点 id 永不改变;
  - 对齐：name 或 alias 规范化相同 → 合并为新节点的 alias，edge 端点重指（merge 记录依据）;
  - 冲突：同 (subject,predicate) 不同 object 且来自不同文档 → 保留双边，标 conflict，不裁决;
  - 输出 added_nodes/added_edges/merged_nodes/conflicts 四类清单。
"""
import argparse
import json
import os
import re


def norm(raw_name):
    """Normalize an entity name or alias by lowercasing and removing punctuation/spaces."""
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", (raw_name or "").lower())


def main():
    """Merge an incoming graph fragment into a base graph while preserving existing IDs and recording conflicts."""
    cli = argparse.ArgumentParser()
    cli.add_argument("base_graph")
    cli.add_argument("new_graph")
    cli.add_argument("--out", required=True)
    cli.add_argument("--report", required=True)
    parsed_args = cli.parse_args()

    with open(parsed_args.base_graph, encoding="utf-8") as base_handle:
        base_graph = json.load(base_handle)
    with open(parsed_args.new_graph, encoding="utf-8") as new_handle:
        incoming_graph = json.load(new_handle)

    nodes = [dict(node, aliases=list(node.get("aliases", []))) for node in base_graph["nodes"]]
    edges = [dict(edge) for edge in base_graph["edges"]]
    occupied_ids = {node["id"] for node in nodes} | {edge.get("id") for edge in edges}
    normalized_index = {}
    for node in nodes:
        normalized_index.setdefault(norm(node.get("name")), node["id"])
        for alias in node.get("aliases", []):
            normalized_index.setdefault(norm(alias), node["id"])

    added_nodes, merged_records, added_edges, conflicts = [], [], [], []

    def allocate_fresh_id(prefix):
        counter = 1
        while f"{prefix}{counter:03d}" in occupied_ids:
            counter += 1
        fresh_val = f"{prefix}{counter:03d}"
        occupied_ids.add(fresh_val)
        return fresh_val

    node_id_map = {}
    for node in incoming_graph.get("nodes", []):
        matched_id = normalized_index.get(norm(node.get("name")))
        if not matched_id:
            for alias in node.get("aliases", []):
                if norm(alias) in normalized_index:
                    matched_id = normalized_index[norm(alias)]
                    break
        if matched_id:
            target_node = next(existing for existing in nodes if existing["id"] == matched_id)
            prior_aliases = set(target_node.get("aliases", []))
            for alias in node.get("aliases", []):
                if alias not in target_node["aliases"]:
                    target_node["aliases"].append(alias)
            gained_aliases = set(target_node["aliases"]) - prior_aliases
            if gained_aliases:
                merged_records.append({
                    "kept": matched_id,
                    "incoming": node["id"],
                    "aliases_added": sorted(gained_aliases),
                    "basis": "规范化名归一相同（name/alias）",
                })
            node_id_map[node["id"]] = matched_id
        else:
            assigned_id = node["id"] if node["id"] not in occupied_ids else allocate_fresh_id("N")
            occupied_ids.add(assigned_id)
            copied_node = dict(node, id=assigned_id)
            nodes.append(copied_node)
            normalized_index.setdefault(norm(node.get("name")), assigned_id)
            for alias in node.get("aliases", []):
                normalized_index.setdefault(norm(alias), assigned_id)
            node_id_map[node["id"]] = assigned_id
            added_nodes.append(assigned_id)

    # Index existing (subject, predicate) pairs to track duplicate vs conflicting objects
    pair_registry = {}
    for edge in edges:
        pair_registry.setdefault((edge["subject"], edge["predicate"]), []).append((edge["object"], edge.get("source_doc")))

    for edge in incoming_graph.get("edges", []):
        subj_id = node_id_map.get(edge["subject"], edge["subject"])
        obj_id = node_id_map.get(edge["object"], edge["object"])
        merged_edge = dict(edge, subject=subj_id, object=obj_id)
        if merged_edge.get("id") in occupied_ids or not merged_edge.get("id"):
            merged_edge["id"] = allocate_fresh_id("E")
        occupied_ids.add(merged_edge["id"])

        pair_entries = pair_registry.setdefault((subj_id, merged_edge["predicate"]), [])
        if any(existing_obj == obj_id for existing_obj, _ in pair_entries):
            continue  # 同对象已存在（同文档或已对齐），跳过
        if pair_entries and all(existing_obj != obj_id for existing_obj, _ in pair_entries):
            conflicts.append({
                "subject": subj_id,
                "predicate": merged_edge["predicate"],
                "existing": [existing_obj for existing_obj, _ in pair_entries],
                "incoming": obj_id,
                "incoming_doc": merged_edge.get("source_doc"),
                "resolution": "双边保留，标 conflict，不裁决",
            })
        pair_entries.append((obj_id, merged_edge.get("source_doc")))
        edges.append(merged_edge)
        added_edges.append(merged_edge["id"])

    merged_graph = {"name": base_graph.get("name", "kg"), "nodes": nodes, "edges": edges}
    merge_report = {
        "added_nodes": added_nodes,
        "added_edges": added_edges,
        "merged_nodes": merged_records,
        "conflicts": conflicts,
        "totals": {"nodes": len(nodes), "edges": len(edges)},
    }
    for dest_path, payload_obj in ((parsed_args.out, merged_graph), (parsed_args.report, merge_report)):
        os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
        with open(dest_path, "w", encoding="utf-8") as out_handle:
            json.dump(payload_obj, out_handle, ensure_ascii=False, indent=1)
    print(f"added n={len(added_nodes)} e={len(added_edges)} merged={len(merged_records)} conflicts={len(conflicts)}")


if __name__ == "__main__":
    main()
