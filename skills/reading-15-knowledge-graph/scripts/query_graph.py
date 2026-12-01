"""Validate evidence-anchored literature graphs and run scoped lookup, filter, and two-hop path queries."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import unicodedata


ALLOWED_FILTER_FIELDS = {"subject", "object", "predicate", "source_id", "conditions"}
STEP_ENDPOINTS = {"out": ("subject", "object"), "in": ("object", "subject")}
ROUTE_LIMIT = 100


def require_nonempty_text(raw_value):
    """Ensure nonempty string input and normalize via NFC with collapsed internal spaces."""
    if not isinstance(raw_value, str) or not raw_value.strip():
        raise ValueError("expected nonempty text")
    return " ".join(unicodedata.normalize("NFC", raw_value).split())


def index_unique_records(record_list):
    """Map an iterable of ID-bearing dicts into an insertion-ordered lookup dict."""
    indexed = {}
    for item in record_list:
        rec_id = require_nonempty_text(item["id"])
        if rec_id in indexed:
            raise ValueError(f"duplicate ID: {rec_id}")
        indexed[rec_id] = item
    return indexed


def _is_ascii_word_char(ch):
    return ("A" <= ch <= "Z") or ("a" <= ch <= "z") or ("0" <= ch <= "9") or ch == "_"


def _is_ascii_digit(ch):
    return "0" <= ch <= "9"


def _quote_boundaries_valid(passage_text, quote_str, start_pos, end_pos):
    if _is_ascii_word_char(quote_str[0]) and start_pos > 0 and _is_ascii_word_char(passage_text[start_pos - 1]):
        return False
    if _is_ascii_word_char(quote_str[-1]) and end_pos < len(passage_text) and _is_ascii_word_char(passage_text[end_pos]):
        return False
    if quote_str[0].isascii() and _is_ascii_digit(quote_str[0]) and start_pos > 0:
        prev_ch = passage_text[start_pos - 1]
        if prev_ch in "+−-":
            return False
        if start_pos >= 2 and _is_ascii_digit(passage_text[start_pos - 2]) and prev_ch in ".,":
            return False
    if quote_str[-1].isascii() and _is_ascii_digit(quote_str[-1]) and end_pos + 1 < len(passage_text):
        if passage_text[end_pos] in ".," and _is_ascii_digit(passage_text[end_pos + 1]):
            return False
    return True


def verify_quote_in_passage(passage_text, quote_str):
    """Check whether quote_str occurs in passage_text with valid identifier and digit boundaries."""
    cursor = 0
    quote_len = len(quote_str)
    while True:
        hit = passage_text.find(quote_str, cursor)
        if hit == -1:
            return False
        if _quote_boundaries_valid(passage_text, quote_str, hit, hit + quote_len):
            return True
        cursor = hit + 1


def collect_verified_sources(element, source_index):
    """Validate non-empty evidence entries for a node or edge and return supporting source IDs."""
    evidence_rows = element["evidence"]
    if not evidence_rows:
        raise ValueError(f"{element['id']}: missing evidence")
    supporting_sources = set()
    for ev_item in evidence_rows:
        src_id = require_nonempty_text(ev_item["source_id"])
        para_id = require_nonempty_text(ev_item["paragraph_id"])
        source_rec = source_index.get(src_id)
        passage_text = source_rec["passages"].get(para_id) if source_rec else None
        if passage_text is None or not verify_quote_in_passage(
            require_nonempty_text(passage_text),
            require_nonempty_text(ev_item["quote"]),
        ):
            raise ValueError(f"{element['id']}: quote does not match {src_id}/{para_id}")
        supporting_sources.add(src_id)
    return supporting_sources


def normalize_edge_filters(query_id, raw_filters):
    """Validate and normalize a query's edge filter specification."""
    if not isinstance(raw_filters, dict) or not raw_filters or set(raw_filters) - ALLOWED_FILTER_FIELDS:
        raise ValueError(f"{query_id}: supply recognized, nonempty filters")
    return {field_name: require_nonempty_text(field_val) for field_name, field_val in raw_filters.items()}


def edge_satisfies_filters(edge_rec, normalized_filters):
    """Return True when all requested filter fields match normalized string values on the edge."""
    for field_name, target_val in normalized_filters.items():
        actual_val = edge_rec.get(field_name)
        if not isinstance(actual_val, str) or not actual_val.strip() or require_nonempty_text(actual_val) != target_val:
            return False
    return True


def run_node_lookup(query_id, lookup_spec, node_index, source_index, node_source_map):
    """Resolve entity label/alias lookup optionally restricted to one paper source."""
    if not isinstance(lookup_spec, dict) or set(lookup_spec) - {"term", "source_id"}:
        raise ValueError(f"{query_id}: lookup expects a term and optional source_id")
    search_term = require_nonempty_text(lookup_spec["term"])
    folded_term = search_term.casefold()
    src_filter = require_nonempty_text(lookup_spec["source_id"]) if "source_id" in lookup_spec else None
    if src_filter is not None and src_filter not in source_index:
        raise ValueError(f"{query_id}: unknown lookup source")

    matched_nodes = []
    for node_id, node_rec in node_index.items():
        if src_filter and src_filter not in node_source_map[node_id]:
            continue
        scoped_evidence = [
            ev for ev in node_rec["evidence"] if not src_filter or require_nonempty_text(ev["source_id"]) == src_filter
        ]
        alias_backed = any(
            require_nonempty_text(alias_str).casefold() == folded_term
            and any(
                verify_quote_in_passage(require_nonempty_text(ev["quote"]).casefold(), folded_term)
                for ev in scoped_evidence
            )
            for alias_str in node_rec.get("aliases", [])
        )
        if require_nonempty_text(node_rec["label"]).casefold() == folded_term or alias_backed:
            matched_nodes.append(node_rec)

    outcome = "matched" if len(matched_nodes) == 1 else "ambiguous" if matched_nodes else "no_match"
    return {"id": query_id, "lookup": lookup_spec, "status": outcome, "nodes": matched_nodes, "edges": []}


def run_two_hop_path_query(query_id, query_spec, edge_index, node_index):
    """Execute a bounded two-edge traversal bridging papers solely via concept-scoped midpoints."""
    start_id = require_nonempty_text(query_spec["start"])
    allow_cross = query_spec.get("allow_cross_source", False)
    if start_id not in node_index or type(allow_cross) is not bool or "filters" in query_spec:
        raise ValueError(f"{query_id}: provide a valid start, a Boolean allow_cross_source and per-step filters")

    raw_steps = query_spec["path"]
    if not isinstance(raw_steps, list) or len(raw_steps) != 2:
        raise ValueError(f"{query_id}: a path has exactly two steps")

    parsed_steps = []
    for step_spec in raw_steps:
        direction = require_nonempty_text(step_spec["direction"])
        if direction not in STEP_ENDPOINTS:
            raise ValueError(f"{query_id}: direction must be out or in")
        parsed_steps.append(
            {"direction": direction, "filters": normalize_edge_filters(query_id, step_spec["filters"])}
        )

    (hop1_in, hop1_out), (hop2_in, hop2_out) = (STEP_ENDPOINTS[s["direction"]] for s in parsed_steps)

    def allows_bridge(mid_node_id):
        return allow_cross and require_nonempty_text(node_index[mid_node_id]["scope"]) == "concept"

    # Pre-index both step-1 edges anchored at start_id and step-2 buckets keyed by (midpoint, isolation scope).
    hop1_candidates = []
    hop2_buckets = defaultdict(list)
    step1_filters = parsed_steps[0]["filters"]
    step2_filters = parsed_steps[1]["filters"]
    for edge_id, edge_rec in edge_index.items():
        if require_nonempty_text(edge_rec[hop1_in]) == start_id and edge_satisfies_filters(edge_rec, step1_filters):
            hop1_candidates.append((edge_id, edge_rec))
        if edge_satisfies_filters(edge_rec, step2_filters):
            mid_id = require_nonempty_text(edge_rec[hop2_in])
            edge_src = require_nonempty_text(edge_rec["source_id"])
            bucket_scope = None if allows_bridge(mid_id) else edge_src
            hop2_buckets[(mid_id, bucket_scope)].append((edge_id, edge_rec))

    discovered_routes = []
    for e1_id, e1_rec in hop1_candidates:
        mid_id = require_nonempty_text(e1_rec[hop1_out])
        e1_src = require_nonempty_text(e1_rec["source_id"])
        lookup_key = (mid_id, None if allows_bridge(mid_id) else e1_src)
        for e2_id, e2_rec in hop2_buckets.get(lookup_key, ()):
            if e1_id == e2_id:
                continue
            discovered_routes.append(
                {
                    "node_ids": [start_id, mid_id, require_nonempty_text(e2_rec[hop2_out])],
                    "edge_ids": [e1_id, e2_id],
                    "source_ids": [e1_src, require_nonempty_text(e2_rec["source_id"])],
                }
            )
            if len(discovered_routes) > ROUTE_LIMIT:
                break
        if len(discovered_routes) > ROUTE_LIMIT:
            break

    is_truncated = len(discovered_routes) > ROUTE_LIMIT
    kept_routes = discovered_routes[:ROUTE_LIMIT]
    unique_edge_ids = list(dict.fromkeys(eid for route in kept_routes for eid in route["edge_ids"]))
    unique_node_ids = list(dict.fromkeys(nid for route in kept_routes for nid in route["node_ids"]))
    return {
        "id": query_id,
        "start": start_id,
        "path": parsed_steps,
        "allow_cross_source": allow_cross,
        "status": "matched" if kept_routes else "no_match",
        "truncated": is_truncated,
        "routes": kept_routes,
        "edges": [edge_index[eid] for eid in unique_edge_ids],
        "nodes": [node_index[nid] for nid in unique_node_ids],
    }


def _validate_nodes_and_edges(source_index, node_index, edge_index):
    node_source_map = {}
    for node_id, node_rec in node_index.items():
        require_nonempty_text(node_rec["label"])
        if "aliases" in node_rec and (
            not isinstance(node_rec["aliases"], list)
            or any(not isinstance(alias, str) or not alias.strip() for alias in node_rec["aliases"])
        ):
            raise ValueError(f"{node_id}: aliases must be a list of nonempty strings")
        node_scope = require_nonempty_text(node_rec["scope"])
        supported_by = collect_verified_sources(node_rec, source_index)
        if node_scope != "concept" and supported_by != {node_scope}:
            raise ValueError(f"{node_id}: instance evidence must match its source scope")
        node_source_map[node_id] = supported_by

    for edge_id, edge_rec in edge_index.items():
        edge_src = require_nonempty_text(edge_rec["source_id"])
        require_nonempty_text(edge_rec["predicate"])
        if collect_verified_sources(edge_rec, source_index) != {edge_src}:
            raise ValueError(f"{edge_id}: edge evidence must match its source scope")
        for endpoint_role in ("subject", "object"):
            endpoint_id = require_nonempty_text(edge_rec[endpoint_role])
            if endpoint_id not in node_source_map or edge_src not in node_source_map[endpoint_id]:
                raise ValueError(f"{edge_id}: node {endpoint_id} lacks evidence in source {edge_src}")

    return node_source_map


def evaluate_literature_graph(graph_payload):
    """Validate a literature graph, execute all registered queries, and compute source coverage."""
    source_index = index_unique_records(graph_payload["sources"])
    node_index = index_unique_records(graph_payload["nodes"])
    edge_index = index_unique_records(graph_payload["edges"])
    query_index = index_unique_records(graph_payload["queries"])

    if not source_index or "concept" in source_index or not node_index or not query_index:
        raise ValueError("sources, nodes and queries are required; concept is reserved for node scope")

    node_source_map = _validate_nodes_and_edges(source_index, node_index, edge_index)

    query_outputs = []
    for query_id, query_spec in query_index.items():
        if "lookup" in query_spec:
            if set(query_spec) != {"id", "lookup"}:
                raise ValueError(f"{query_id}: a node lookup is a separate query")
            query_outputs.append(
                run_node_lookup(query_id, query_spec["lookup"], node_index, source_index, node_source_map)
            )
            continue
        if "path" in query_spec:
            query_outputs.append(run_two_hop_path_query(query_id, query_spec, edge_index, node_index))
            continue

        normalized_filters = normalize_edge_filters(query_id, query_spec["filters"])
        matched_edges = [
            edge_rec for edge_rec in edge_index.values() if edge_satisfies_filters(edge_rec, normalized_filters)
        ]
        matched_node_ids = dict.fromkeys(
            require_nonempty_text(edge_rec[role])
            for edge_rec in matched_edges
            for role in ("subject", "object")
        )
        query_outputs.append(
            {
                "id": query_id,
                "filters": normalized_filters,
                "status": "matched" if matched_edges else "no_match",
                "edges": matched_edges,
                "nodes": [node_index[nid] for nid in matched_node_ids],
            }
        )

    source_coverage = {}
    for src_id in source_index:
        source_coverage[src_id] = {
            "node_ids": [nid for nid, srcs in node_source_map.items() if src_id in srcs],
            "edge_ids": [eid for eid, edge in edge_index.items() if require_nonempty_text(edge["source_id"]) == src_id],
            "matching_query_ids": [
                q_res["id"]
                for q_res in query_outputs
                if any(require_nonempty_text(edge["source_id"]) == src_id for edge in q_res["edges"])
            ],
        }

    return {
        "sources": len(source_index),
        "nodes": len(node_index),
        "edges": len(edge_index),
        "queries": query_outputs,
        "source_coverage": source_coverage,
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("graph", type=Path)
    cli.add_argument("--out", required=True, type=Path)
    parsed_args = cli.parse_args()
    try:
        if parsed_args.graph.resolve() == parsed_args.out.resolve():
            raise ValueError("input and output paths must differ")
        graph_data = json.loads(parsed_args.graph.read_text(encoding="utf-8-sig"))
        query_report = evaluate_literature_graph(graph_data)
        parsed_args.out.parent.mkdir(parents=True, exist_ok=True)
        parsed_args.out.write_text(
            json.dumps(query_report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        summary = {k: (len(v) if k == "queries" else v) for k, v in query_report.items()}
        print(json.dumps(summary))
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
