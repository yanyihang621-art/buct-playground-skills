#!/usr/bin/env python3
"""graph_validate.py — 图谱机器校验：schema/证据回查/词表/对齐/冲突。

用法: python3 graph_validate.py graph.json <语料目录(含各文全文txt)> --vocab references/relations.csv --out report.json

graph.json: {"nodes":[{"id","name","type","aliases":[],"source_doc","evidence_quote","loc"}],
             "edges":[{"id","subject","predicate","object","qualifier","source_doc",
                        "evidence_quote","evidence_type":"direct|indirect","confidence"}]}
检查:
  schema        必填字段与类型枚举（node.type ∈ 受控实体类型；edge.evidence_type ∈ direct/indirect）;
  verbatim      evidence_quote 逐字命中其 source_doc 对应文本（空白归一）;
  relation      predicate 在受控词表内；
  entity_real   节点 name 或 alias 须出现在其 source_doc 文本中（防模型凭常识补全）;
  direction     subject/object 均须存在于节点表（引用完整性）;
  conflict      同一 (subject,predicate) 在不同文档中 object 矛盾 → 冲突清单（不擅自裁决）;
  merge_check   规范化名归一后多节点同形 → 合并候选（附依据）。
"""
import argparse
import json
import os
import re
from collections import Counter, defaultdict

ENTITY_TYPES = {"researcher", "method", "material", "task", "dataset", "metric", "conclusion", "concept", "tool", "institution"}


def norm_name(raw_name):
    """Normalize entity names or aliases by folding case and stripping non-word characters."""
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", (raw_name or "").lower())


def load_corpus(corpus_root):
    """Load and whitespace-normalize all .txt/.md source documents keyed by filename stem."""
    corpus_texts = {}
    if not os.path.isdir(corpus_root):
        return corpus_texts
    for dir_path, _, filenames in os.walk(corpus_root):
        for file_name in filenames:
            if file_name.lower().endswith((".txt", ".md")):
                full_path = os.path.join(dir_path, file_name)
                with open(full_path, encoding="utf-8", errors="replace") as doc_handle:
                    corpus_texts[os.path.splitext(file_name)[0]] = " ".join(doc_handle.read().split())
    return corpus_texts


def main():
    """Parse CLI arguments, execute eight-category graph validation, and save the report JSON."""
    cli = argparse.ArgumentParser()
    cli.add_argument("graph_json")
    cli.add_argument("corpus_dir")
    cli.add_argument("--vocab", required=True)
    cli.add_argument("--out", required=True)
    parsed_args = cli.parse_args()

    with open(parsed_args.graph_json, encoding="utf-8") as graph_handle:
        graph_doc = json.load(graph_handle)
    corpus_texts = load_corpus(parsed_args.corpus_dir)
    with open(parsed_args.vocab, encoding="utf-8") as vocab_handle:
        relation_vocab = {line.split(",")[0].strip().lower() for line in vocab_handle if line.strip()}

    nodes = graph_doc.get("nodes", [])
    edges = graph_doc.get("edges", [])
    issues = []
    node_ids = set()
    normalized_map = defaultdict(list)

    for node in nodes:
        node_id = node.get("id")
        node_ids.add(node_id)
        if not node_id or not node.get("name") or not node.get("type"):
            issues.append({"kind": "schema", "node": node_id, "detail": "节点缺 id/name/type"})
        elif node["type"] not in ENTITY_TYPES:
            issues.append({"kind": "schema", "node": node_id, "detail": f"type {node['type']} 不在受控类型 {sorted(ENTITY_TYPES)}"})

        normalized_map[norm_name(node.get("name"))].append(node_id)
        for alias in node.get("aliases", []):
            normalized_map[norm_name(alias)].append(node_id)

        # entity_real: confirm the entity or an alias literally appears in its cited source text
        doc_key = node.get("source_doc")
        source_text = corpus_texts.get(doc_key)
        if source_text is not None:
            candidate_names = [node.get("name", "")] + node.get("aliases", [])
            if not any(cand and norm_name(cand) in norm_name(source_text) for cand in candidate_names):
                issues.append({"kind": "entity_real", "node": node_id,
                               "detail": f"名称与别名均未在 {doc_key} 中出现，疑似常识补全"})
        # verbatim node evidence（弱校验：节点证据可空）
        normalized_quote = " ".join((node.get("evidence_quote") or "").split())
        if normalized_quote and source_text is not None and normalized_quote not in source_text:
            issues.append({"kind": "verbatim", "node": node_id, "detail": "节点证据片段非逐字子串"})

    pair_objects = defaultdict(set)
    for edge in edges:
        edge_id = edge.get("id", "?")
        for endpoint_role in ("subject", "object"):
            if edge.get(endpoint_role) not in node_ids:
                issues.append({"kind": "direction", "edge": edge_id,
                               "detail": f"{endpoint_role}={edge.get(endpoint_role)} 不在节点表"})

        predicate_key = (edge.get("predicate") or "").lower()
        if predicate_key not in relation_vocab:
            issues.append({"kind": "relation", "edge": edge_id,
                           "detail": f"predicate「{edge.get('predicate')}」不在受控词表"})
        if edge.get("evidence_type") not in ("direct", "indirect"):
            issues.append({"kind": "schema", "edge": edge_id, "detail": "evidence_type 须为 direct/indirect"})

        doc_key = edge.get("source_doc")
        source_text = corpus_texts.get(doc_key)
        normalized_quote = " ".join((edge.get("evidence_quote") or "").split())
        if not normalized_quote:
            issues.append({"kind": "verbatim", "edge": edge_id, "detail": "边证据为空"})
        elif source_text is None:
            issues.append({"kind": "verbatim", "edge": edge_id, "detail": f"source_doc {doc_key} 不在语料目录，无法回查"})
        elif normalized_quote not in source_text:
            issues.append({"kind": "verbatim", "edge": edge_id,
                           "detail": "边证据片段非逐字子串，禁止改写原文"})

        if edge.get("subject") and edge.get("object"):
            pair_objects[(edge["subject"], predicate_key)].add((edge["object"], doc_key))

    # conflict: same (subject, predicate), multiple objects from different docs
    conflicts = []
    for (subj_id, predicate_key), obj_records in pair_objects.items():
        object_sources = defaultdict(set)
        for obj_id, doc_key in obj_records:
            object_sources[obj_id].add(doc_key)
        if len(object_sources) > 1:
            conflicts.append({"subject": subj_id, "predicate": predicate_key,
                              "objects": sorted(object_sources.keys()),
                              "note": "不同文献给出不同对象，列入冲突清单，不擅自裁决"})
    if conflicts:
        issues.append({"kind": "conflict", "detail": f"{len(conflicts)} 组 (subject,predicate) 存在跨文献冲突", "items": conflicts})

    # merge_candidate: multiple nodes collapsing to the same normalized name/alias
    merge_candidates = [{"normalized": norm_key, "node_ids": mapped_ids, "basis": "规范化名归一相同"}
                        for norm_key, mapped_ids in normalized_map.items() if norm_key and len(set(mapped_ids)) > 1]
    if merge_candidates:
        issues.append({"kind": "merge_candidate", "detail": f"{len(merge_candidates)} 组合并候选", "items": merge_candidates[:20]})

    validation_report = {
        "nodes": len(nodes),
        "edges": len(edges),
        "by_kind": dict(Counter(item["kind"] for item in issues)),
        "issues": issues,
        "pass_rate": round(max(0.0, 1 - sum(1 for item in issues if item["kind"] in ("verbatim", "relation", "direction", "entity_real")) / max(1, len(edges))), 3),
        "needs_human": [item for item in issues if item["kind"] in ("verbatim", "relation", "entity_real", "conflict")],
    }
    _write(parsed_args.out, validation_report)
    print(f"nodes={len(nodes)} edges={len(edges)} issue_kinds={validation_report['by_kind']} pass={validation_report['pass_rate']}")


def _write(dest_path, payload):
    """Ensure parent directory exists and serialize JSON with UTF-8 encoding."""
    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    with open(dest_path, "w", encoding="utf-8") as out_handle:
        json.dump(payload, out_handle, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
