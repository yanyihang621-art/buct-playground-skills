#!/usr/bin/env python3
"""Validate, index, export, and query an evidence-bound literature graph using stdlib only."""

import argparse
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import deque
from pathlib import Path

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
PREDICATE_RE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
SOURCE_KEYS = ("source_id", "paper_id", "document_id")
PARAGRAPH_KEYS = ("paragraph_id", "paragraphId", "paragraphID", "jats_paragraph_id", "jats_id", "pid")
TEXT_KEYS = ("text", "paragraph_text", "raw_text", "content", "body", "paragraph", "markdown")
CLAIM_MODES = {"direct", "secondary_report", "hypothesis", "negative"}
EVIDENCE_STRENGTHS = {"direct", "indirect"}
ALIGNMENT_DECISIONS = {"merged", "kept_separate", "undetermined"}
CONFLICT_KINDS = {"contradiction", "condition_difference", "homonym", "unresolved"}
CHANGE_ACTIONS = {"initial_build", "retained", "added", "removed", "merged", "kept_separate", "conflict_recorded"}
QUERY_TYPES = {"search_nodes", "neighbors", "paths", "find_relations"}


class ToolError(Exception):
    """Domain-level error carrying user-facing diagnostics for clean CLI reporting."""


def norm(value):
    """Normalize whitespace and fold case for query matching only (never quote checks)."""
    return " ".join(str(value).split()).casefold()


def quote_norm(value):
    """Collapse internal whitespace while preserving original letter case for exact quote validation."""
    return " ".join(str(value).split())


def load_json(path):
    """Read and decode a UTF-8 JSON file with descriptive ToolError diagnostics."""
    src_path = Path(path)
    try:
        with src_path.open("r", encoding="utf-8") as in_fh:
            return json.load(in_fh)
    except FileNotFoundError as exc:
        raise ToolError("Input file not found: %s" % src_path) from exc
    except UnicodeDecodeError as exc:
        raise ToolError("Input is not valid UTF-8: %s" % src_path) from exc
    except json.JSONDecodeError as exc:
        raise ToolError("Invalid JSON in %s at line %s column %s: %s" % (src_path, exc.lineno, exc.colno, exc.msg)) from exc
    except OSError as exc:
        raise ToolError("Cannot read input file %s: %s" % (src_path, exc)) from exc


def write_json(path, data):
    """Write formatted UTF-8 JSON with Unix LF line endings and trailing newline."""
    dst_path = Path(path)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    with dst_path.open("w", encoding="utf-8", newline="\n") as out_fh:
        json.dump(data, out_fh, ensure_ascii=False, indent=2)
        out_fh.write("\n")


def write_text_lf(path, text):
    """Write UTF-8 plain text ensuring LF line endings and creating parent directories."""
    dst_path = Path(path)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    with dst_path.open("w", encoding="utf-8", newline="\n") as out_fh:
        out_fh.write(text)


def scalar_string(value):
    """Return a stripped nonempty string for scalar string/integer values, else None."""
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        cleaned = str(value).strip()
        return cleaned or None
    return None


def discover_source(obj, inherited, default_source):
    """Infer an authoritative source identifier from the current dict or enclosing context."""
    if not isinstance(obj, dict):
        return inherited or default_source
    for src_key in SOURCE_KEYS:
        found = scalar_string(obj.get(src_key))
        if found:
            return found
    if any(container_key in obj for container_key in ("paragraphs", "sections", "items", "children")):
        doi_str = scalar_string(obj.get("doi"))
        if doi_str:
            return doi_str
    return inherited or default_source


def collect_paragraphs(obj, default_source, origin, records, inherited=None, parent_key=None):
    """Recursively harvest indexed (source_id, paragraph_id, text) records from nested JSON inputs."""
    if isinstance(obj, list):
        for child_entry in obj:
            collect_paragraphs(child_entry, default_source, origin, records, inherited, parent_key)
        return
    if not isinstance(obj, dict):
        return

    resolved_src = discover_source(obj, inherited, default_source)
    raw_text = None
    for txt_key in TEXT_KEYS:
        if isinstance(obj.get(txt_key), str) and obj[txt_key].strip():
            raw_text = obj[txt_key]
            break

    para_id = None
    for id_key in PARAGRAPH_KEYS:
        para_id = scalar_string(obj.get(id_key))
        if para_id:
            break
    if not para_id and raw_text is not None and parent_key in {"paragraphs", "items", "segments", "children", "body"}:
        para_id = scalar_string(obj.get("id"))

    if raw_text is not None and para_id:
        records.append({
            "source_id": resolved_src,
            "paragraph_id": para_id,
            "text": raw_text,
            "origin_file": origin,
        })

    for field_key, field_val in obj.items():
        if field_key in TEXT_KEYS and isinstance(field_val, str):
            continue
        if field_key in SOURCE_KEYS or field_key in PARAGRAPH_KEYS:
            continue
        collect_paragraphs(field_val, default_source, origin, records, resolved_src, field_key)


def material_files(input_dir):
    """Locate primary/secondary JSON materials or fall back to aggregate material.json."""
    base_dir = Path(input_dir)
    if not base_dir.is_dir():
        raise ToolError("Input directory not found: %s" % base_dir)
    primary_hits = sorted(base_dir.rglob("primary-material.json"))
    secondary_hits = sorted(base_dir.rglob("secondary-material.json"))
    chosen_files = primary_hits[:1] + secondary_hits[:1]
    warn_list = []
    if chosen_files:
        if not primary_hits:
            warn_list.append("primary-material.json was not found; the indexed corpus may be incomplete.")
        if not secondary_hits:
            warn_list.append("secondary-material.json was not found; the indexed corpus may be incomplete.")
        return chosen_files, warn_list
    fallback_hits = sorted(base_dir.rglob("material.json"))
    if fallback_hits:
        warn_list.append("Using material.json because separate primary/secondary files were unavailable; verify independent source IDs.")
        return fallback_hits[:1], warn_list
    raise ToolError("No primary-material.json, secondary-material.json, or material.json found under %s" % base_dir)


def command_index(args):
    """Execute the `index` subcommand and emit material-index.json plus status summary."""
    source_paths, warn_list = material_files(args.input_dir)
    raw_records = []
    material_meta = []
    failed_inputs = []

    for src_file in source_paths:
        origin_name = src_file.name
        prev_total = len(raw_records)
        try:
            payload = load_json(src_file)
            fallback_src = (
                "primary"
                if src_file.name.startswith("primary-")
                else "secondary"
                if src_file.name.startswith("secondary-")
                else "material"
            )
            collect_paragraphs(payload, fallback_src, origin_name, raw_records)
            material_meta.append({"file": origin_name, "sha256": hashlib.sha256(src_file.read_bytes()).hexdigest()})
            if len(raw_records) == prev_total:
                warn_list.append(
                    "No indexable paragraphs were recovered from %s; preserve this source as unavailable or partial."
                    % origin_name
                )
        except (ToolError, OSError) as exc:
            err_msg = str(exc)
            failed_inputs.append({"file": origin_name, "error": err_msg})
            material_meta.append({"file": origin_name, "error": err_msg})
            warn_list.append("Could not index %s; other readable papers were retained. Error: %s" % (origin_name, err_msg))

    para_list = []
    seen_fingerprints = set()
    err_list = []
    loc_registry = {}
    for rec_item in raw_records:
        para_key = (rec_item["source_id"], rec_item["paragraph_id"])
        fingerprint = para_key + (quote_norm(rec_item["text"]),)
        if fingerprint in seen_fingerprints:
            continue
        seen_fingerprints.add(fingerprint)
        if para_key in loc_registry and quote_norm(loc_registry[para_key]["text"]) != quote_norm(rec_item["text"]):
            err_list.append("Conflicting text for %s paragraph %s across indexed inputs." % para_key)
            continue
        loc_registry[para_key] = rec_item
        para_list.append(rec_item)

    if not para_list:
        err_list.append("No paragraphs with both a paragraph ID and text were recovered; inspect original materials manually.")
    src_ids = sorted({rec_item["source_id"] for rec_item in para_list})
    if len(src_ids) < 2:
        warn_list.append(
            "Fewer than two independent source IDs were recovered; the two-paper task cannot be marked complete without a documented resolution."
        )

    is_incomplete = len(source_paths) < 2 or bool(failed_inputs) or len(src_ids) < 2 or not para_list
    index_doc = {
        "schema_version": "1.0",
        "paragraphs": para_list,
        "materials": material_meta,
        "source_ids": src_ids,
        "paragraph_count": len(para_list),
        "expected_independent_sources": 2,
        "incomplete": is_incomplete,
        "failed_materials": failed_inputs,
        "warnings": warn_list,
        "errors": err_list,
    }
    write_json(path=args.output, data=index_doc)
    stdout_summary = {
        "output": str(args.output),
        "paragraph_count": len(para_list),
        "source_ids": src_ids,
        "incomplete": is_incomplete,
        "warnings": len(warn_list),
        "errors": len(err_list),
    }
    print(json.dumps(stdout_summary, ensure_ascii=False))
    return 2 if err_list else 0


def md_cell(value):
    """Sanitize a cell value for single-line Markdown table rendering."""
    if value is None:
        return ""
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False)
    return " ".join(value.split()).replace("|", "\\|")


def evidence_label(items, include_quote=True):
    """Format a semicolon-separated string summarizing evidence locators and optional quotes."""
    chunks = []
    for ev_item in items:
        entry_str = "%s:%s" % (ev_item.get("source_id", "?"), ev_item.get("paragraph_id", "?"))
        if include_quote:
            entry_str += ' "%s"' % ev_item.get("quote", "")
        chunks.append(entry_str)
    return "; ".join(chunks)


def query_subgraph(graph, node_ids, edge_ids):
    """Slice nodes and edges belonging to the supplied ID collections."""
    node_set = set(node_ids)
    edge_set = set(edge_ids)
    return {
        "nodes": [node_obj for node_obj in graph["nodes"] if node_obj["id"] in node_set],
        "edges": [edge_obj for edge_obj in graph["edges"] if edge_obj["id"] in edge_set],
    }


def edge_has_source(edge, source_id):
    """Check whether any evidence entry on an edge cites source_id (or true if unfiltered)."""
    return not source_id or any(ev_item.get("source_id") == source_id for ev_item in edge["evidence"])


def resolve_node(graph, anchor):
    """Resolve an anchor by exact ID, normalized label/alias, or normalized substring fallback."""
    id_matches = [node_obj for node_obj in graph["nodes"] if node_obj["id"] == anchor]
    if id_matches:
        return id_matches, None
    folded_term = norm(anchor)
    surface_matches = [
        node_obj
        for node_obj in graph["nodes"]
        if folded_term in {norm(node_obj["label"])} | {norm(alias) for alias in node_obj["aliases"]}
    ]
    if surface_matches:
        return surface_matches, None
    partial_matches = [
        node_obj
        for node_obj in graph["nodes"]
        if any(folded_term in norm(surface) for surface in [node_obj["label"]] + node_obj["aliases"])
    ]
    return partial_matches, None


def base_query_result(query):
    """Construct the initial query result envelope marked executed with default no_result status."""
    return {
        "id": query["id"],
        "question": query["question"],
        "type": query["type"],
        "executed": True,
        "status": "no_result",
        "matches": [],
        "subgraph": {"nodes": [], "edges": []},
        "uncertainty": None,
    }


def unresolved_anchor(result, candidates, role):
    """Populate ambiguous or missing-anchor status details for neighbor and path queries."""
    if candidates:
        result["status"] = "ambiguous"
        result["matches"] = [node_obj["id"] for node_obj in candidates]
        result["subgraph"] = query_subgraph(
            graph={"nodes": candidates, "edges": []},
            node_ids=[node_obj["id"] for node_obj in candidates],
            edge_ids=[],
        )
        result["uncertainty"] = "The %s anchor matches multiple nodes; adjudicate them in source context." % role
    else:
        result["uncertainty"] = "The %s anchor was not found. This is not evidence of scientific absence." % role
    return result


def execute_query(graph, query):
    """Run one configured graph query (search_nodes, neighbors, find_relations, or paths)."""
    q_res = base_query_result(query)
    query_kind = query["type"]

    if query_kind == "search_nodes":
        folded_term = norm(query["text"])
        src_filter = query.get("source_id")
        type_filter = query.get("node_type")
        matched_nodes = []
        for node_obj in graph["nodes"]:
            surface_list = [node_obj["id"], node_obj["label"]] + node_obj["aliases"]
            if not any(folded_term in norm(surface) for surface in surface_list):
                continue
            if type_filter and node_obj["type"] != type_filter:
                continue
            if src_filter and not any(ev["source_id"] == src_filter for ev in node_obj["evidence"]):
                continue
            matched_nodes.append(node_obj)
        q_res["matches"] = [node_obj["id"] for node_obj in matched_nodes]
        q_res["subgraph"] = query_subgraph(graph=graph, node_ids=q_res["matches"], edge_ids=[])
        if matched_nodes:
            q_res["status"] = "answered"
        else:
            q_res["uncertainty"] = "No node matched the requested filters; absence from the graph is not proof of absence from the literature."
        return q_res

    if query_kind == "neighbors":
        cand_nodes, _ = resolve_node(graph, query["node"])
        if len(cand_nodes) != 1:
            return unresolved_anchor(q_res, cand_nodes, "neighbor")
        anchor_id = cand_nodes[0]["id"]
        dir_filter = query.get("direction", "both")
        pred_filter = query.get("predicate")
        src_filter = query.get("source_id")
        matched_edges = []
        for edge_obj in graph["edges"]:
            dir_matched = (
                (dir_filter in {"out", "both"} and edge_obj["subject"] == anchor_id)
                or (dir_filter in {"in", "both"} and edge_obj["object"] == anchor_id)
            )
            if not dir_matched:
                continue
            if pred_filter and edge_obj["predicate"] != pred_filter:
                continue
            if not edge_has_source(edge_obj, src_filter):
                continue
            matched_edges.append(edge_obj)
        sub_node_ids = {anchor_id}
        for edge_obj in matched_edges:
            sub_node_ids.update((edge_obj["subject"], edge_obj["object"]))
        q_res["matches"] = [edge_obj["id"] for edge_obj in matched_edges]
        q_res["subgraph"] = query_subgraph(graph=graph, node_ids=sub_node_ids, edge_ids=q_res["matches"])
        if matched_edges:
            q_res["status"] = "answered"
        else:
            q_res["uncertainty"] = "No asserted neighbor matched the filters; this is not a negative finding about the papers."
        return q_res

    if query_kind == "find_relations":
        pred_filter = query.get("predicate")
        src_filter = query.get("source_id")
        mode_filter = query.get("claim_mode")
        folded_term = norm(query["text"]) if query.get("text") is not None else None
        label_lookup = {node_obj["id"]: node_obj["label"] for node_obj in graph["nodes"]}
        matched_edges = []
        for edge_obj in graph["edges"]:
            if pred_filter and edge_obj["predicate"] != pred_filter:
                continue
            if mode_filter and edge_obj["claim_mode"] != mode_filter:
                continue
            if not edge_has_source(edge_obj, src_filter):
                continue
            searchable_fields = [
                edge_obj["id"],
                edge_obj["subject"],
                edge_obj["object"],
                edge_obj["predicate"],
                edge_obj["conditions"],
                label_lookup.get(edge_obj["subject"], ""),
                label_lookup.get(edge_obj["object"], ""),
            ]
            if folded_term and not any(folded_term in norm(val) for val in searchable_fields):
                continue
            matched_edges.append(edge_obj)
        sub_node_ids = set()
        for edge_obj in matched_edges:
            sub_node_ids.update((edge_obj["subject"], edge_obj["object"]))
        q_res["matches"] = [edge_obj["id"] for edge_obj in matched_edges]
        q_res["subgraph"] = query_subgraph(graph=graph, node_ids=sub_node_ids, edge_ids=q_res["matches"])
        if matched_edges:
            q_res["status"] = "answered"
        else:
            q_res["uncertainty"] = "No relation matched the requested filters; no scientific absence is inferred."
        return q_res

    if query_kind == "paths":
        from_cands, _ = resolve_node(graph, query["from"])
        if len(from_cands) != 1:
            return unresolved_anchor(q_res, from_cands, "path-start")
        to_cands, _ = resolve_node(graph, query["to"])
        if len(to_cands) != 1:
            return unresolved_anchor(q_res, to_cands, "path-end")
        start_id = from_cands[0]["id"]
        goal_id = to_cands[0]["id"]
        depth_cap = query.get("max_depth", 3)
        is_directed = query.get("directed", True)

        # Build adjacency lists and perform bounded simple-path BFS
        adj_map = {node_obj["id"]: [] for node_obj in graph["nodes"]}
        for edge_obj in graph["edges"]:
            adj_map[edge_obj["subject"]].append((edge_obj["object"], edge_obj["id"]))
            if not is_directed:
                adj_map[edge_obj["object"]].append((edge_obj["subject"], edge_obj["id"]))

        bfs_queue = deque([(start_id, [start_id], [])])
        found_paths = []
        while bfs_queue:
            curr_id, visited_nodes, traversed_edges = bfs_queue.popleft()
            if curr_id == goal_id:
                found_paths.append({"nodes": visited_nodes, "edges": traversed_edges})
                continue
            if len(traversed_edges) >= depth_cap:
                continue
            for nbr_id, edge_id in adj_map.get(curr_id, []):
                if nbr_id not in visited_nodes:
                    bfs_queue.append((nbr_id, visited_nodes + [nbr_id], traversed_edges + [edge_id]))

        q_res["matches"] = found_paths
        path_node_ids = {nid for route in found_paths for nid in route["nodes"]}
        path_edge_ids = {eid for route in found_paths for eid in route["edges"]}
        q_res["subgraph"] = query_subgraph(graph=graph, node_ids=path_node_ids, edge_ids=path_edge_ids)
        if found_paths:
            q_res["status"] = "answered"
        else:
            q_res["uncertainty"] = (
                "No %s path met the depth constraint; a missing path is not evidence that no scientific relation exists."
                % ("directed" if is_directed else "undirected")
            )
        return q_res

    raise ToolError("Unsupported query type: %s" % query_kind)


def write_graphml(graph, path):
    """Serialize the validated literature graph to an indented UTF-8 GraphML XML file."""
    root_elem = ET.Element("graphml", xmlns="http://graphml.graphdrawing.org/xmlns")
    attr_specs = [
        ("node_label", "node", "label"), ("node_type", "node", "type"),
        ("node_scope", "node", "scope"), ("node_evidence", "node", "evidence_json"),
        ("edge_predicate", "edge", "predicate"), ("edge_conditions", "edge", "conditions"),
        ("edge_claim_mode", "edge", "claim_mode"), ("edge_evidence", "edge", "evidence_json"),
    ]
    for key_id, domain, attr_label in attr_specs:
        ET.SubElement(root_elem, "key", id=key_id, **{"for": domain}, attr_name=attr_label, attr_type="string")

    graph_elem = ET.SubElement(root_elem, "graph", id="literature-evidence-graph", edgedefault="directed")
    for node_obj in graph["nodes"]:
        item_elem = ET.SubElement(graph_elem, "node", id=node_obj["id"])
        for key_id, attr_val in (
            ("node_label", node_obj["label"]),
            ("node_type", node_obj["type"]),
            ("node_scope", node_obj["scope"]),
            ("node_evidence", json.dumps(node_obj["evidence"], ensure_ascii=False)),
        ):
            ET.SubElement(item_elem, "data", key=key_id).text = attr_val

    for edge_obj in graph["edges"]:
        item_elem = ET.SubElement(
            graph_elem, "edge", id=edge_obj["id"], source=edge_obj["subject"], target=edge_obj["object"]
        )
        for key_id, attr_val in (
            ("edge_predicate", edge_obj["predicate"]),
            ("edge_conditions", edge_obj["conditions"]),
            ("edge_claim_mode", edge_obj["claim_mode"]),
            ("edge_evidence", json.dumps(edge_obj["evidence"], ensure_ascii=False)),
        ):
            ET.SubElement(item_elem, "data", key=key_id).text = attr_val

    xml_tree = ET.ElementTree(root_elem)
    ET.indent(tree=xml_tree, space="  ")
    xml_tree.write(str(path), encoding="utf-8", xml_declaration=True)


def graph_markdown(graph):
    """Render a human-readable Markdown summary covering papers, nodes, edges, alignments, conflicts, and changes."""
    md_lines = [
        "# Evidence-bound literature graph",
        "",
        "- Case ID: `%s`" % graph["case_id"],
        "- Status: **%s**" % graph["status"],
        "",
        "## Papers",
        "",
        "| Source ID | DOI | Title |",
        "|---|---|---|",
    ]
    for paper_meta in graph["papers"]:
        md_lines.append("| %s | %s | %s |" % (md_cell(paper_meta["source_id"]), md_cell(paper_meta.get("doi")), md_cell(paper_meta.get("title"))))

    md_lines += ["", "## Nodes", "", "| ID | Type | Scope | Label | Evidence |", "|---|---|---|---|---|"]
    for node_obj in graph["nodes"]:
        md_lines.append(
            "| %s | %s | %s | %s | %s |"
            % (
                md_cell(node_obj["id"]),
                md_cell(node_obj["type"]),
                md_cell(node_obj["scope"]),
                md_cell(node_obj["label"]),
                md_cell(evidence_label(node_obj["evidence"])),
            )
        )

    md_lines += ["", "## Edges", "", "| ID | Subject | Predicate | Object | Conditions | Claim mode | Evidence |", "|---|---|---|---|---|---|---|"]
    for edge_obj in graph["edges"]:
        md_lines.append(
            "| %s | %s | %s | %s | %s | %s | %s |"
            % tuple(
                md_cell(val)
                for val in (
                    edge_obj["id"],
                    edge_obj["subject"],
                    edge_obj["predicate"],
                    edge_obj["object"],
                    edge_obj["conditions"],
                    edge_obj["claim_mode"],
                    evidence_label(edge_obj["evidence"]),
                )
            )
        )

    md_lines += ["", "## Alignment decisions", ""]
    if graph["alignments"]:
        for entry in graph["alignments"]:
            md_lines.append(
                "- **%s / %s**: %s Surfaces: %s. Nodes: %s. Evidence: %s"
                % (
                    entry["scope"],
                    entry["decision"],
                    entry["rationale"],
                    ", ".join(entry["surfaces"]),
                    ", ".join(entry["node_ids"]),
                    evidence_label(entry["evidence"]),
                )
            )
    else:
        md_lines.append("No alignment decisions recorded.")

    md_lines += ["", "## Conflicts", ""]
    if graph["conflicts"]:
        for entry in graph["conflicts"]:
            md_lines.append(
                "- **%s (%s, %s)**: %s Evidence: %s"
                % (entry["id"], entry["kind"], entry["status"], entry["description"], evidence_label(entry["evidence"]))
            )
    else:
        md_lines.append("No conflicts recorded; this is not evidence that none exist.")

    md_lines += ["", "## Uncertainties", ""]
    md_lines += ["- %s: %s" % (entry["id"], entry["description"]) for entry in graph["uncertainties"]] or ["None recorded."]
    md_lines += ["", "## Changes", ""]
    md_lines += [
        "- **%s**: %s Targets: %s" % (entry["action"], entry["details"], ", ".join(entry.get("target_ids", [])))
        for entry in graph["changes"]
    ]
    return "\n".join(md_lines) + "\n"


def queries_markdown(results):
    """Render executed query specifications, statuses, and evidence subgraphs to Markdown."""
    md_lines = ["# Executed graph queries", ""]
    for q_res in results:
        md_lines += [
            "## %s" % q_res["id"],
            "",
            q_res["question"],
            "",
            "- Type: `%s`" % q_res["type"],
            "- Executed: `true`",
            "- Status: **%s**" % q_res["status"],
        ]
        if q_res["uncertainty"]:
            md_lines.append("- Uncertainty: %s" % q_res["uncertainty"])
        md_lines += ["", "### Result subgraph", ""]
        if not q_res["subgraph"]["nodes"] and not q_res["subgraph"]["edges"]:
            md_lines.append("No matching nodes or edges.")
        for node_obj in q_res["subgraph"]["nodes"]:
            md_lines.append(
                "- Node `%s` — %s (%s). Evidence: %s"
                % (node_obj["id"], node_obj["label"], node_obj["type"], evidence_label(node_obj["evidence"]))
            )
        for edge_obj in q_res["subgraph"]["edges"]:
            md_lines.append(
                "- Edge `%s`: `%s` —%s→ `%s`. Conditions: %s. Evidence: %s"
                % (
                    edge_obj["id"],
                    edge_obj["subject"],
                    edge_obj["predicate"],
                    edge_obj["object"],
                    edge_obj["conditions"],
                    evidence_label(edge_obj["evidence"]),
                )
            )
        md_lines.append("")
    return "\n".join(md_lines)


def validate_candidate(candidate, index):
    """Perform full structural, provenance, quotation, alignment, conflict, and query validation."""
    err_list = list(index.get("errors", []))
    warn_list = list(index.get("warnings", []))
    if not isinstance(candidate, dict):
        return ["Candidate root must be a JSON object."], warn_list

    for top_field in ("case_id", "status"):
        if not isinstance(candidate.get(top_field), str) or not candidate[top_field].strip():
            err_list.append("Top-level %s must be a nonempty string." % top_field)
    for list_field in ("papers", "nodes", "edges", "alignments", "conflicts", "uncertainties", "changes", "queries"):
        if not isinstance(candidate.get(list_field), list):
            err_list.append("Top-level %s must be an array." % list_field)
    if candidate.get("status") == "success" and index.get("incomplete", False):
        err_list.append("Candidate status cannot be success while the material index is incomplete; use partial and identify the unavailable source.")
    if err_list:
        return err_list, warn_list

    para_lookup = {}
    conflicting_paras = set()
    for para_row in index.get("paragraphs", []):
        para_key = (para_row["source_id"], para_row["paragraph_id"])
        if para_key in para_lookup and quote_norm(para_lookup[para_key]["text"]) != quote_norm(para_row["text"]):
            conflicting_paras.add(para_key)
        else:
            para_lookup[para_key] = para_row

    known_sources = set(index.get("source_ids", []))
    cited_sources = set()

    def _check_stable_id(owner_label, raw_id):
        if not isinstance(raw_id, str) or not ID_RE.fullmatch(raw_id):
            err_list.append("%s has an invalid stable ID: %r" % (owner_label, raw_id))

    def _check_evidence_list(owner_label, ev_items):
        if not isinstance(ev_items, list) or not ev_items:
            err_list.append("%s requires at least one evidence object." % owner_label)
            return
        for idx, ev_entry in enumerate(ev_items):
            ev_label = "%s evidence[%d]" % (owner_label, idx)
            if not isinstance(ev_entry, dict):
                err_list.append("%s must be an object." % ev_label)
                continue
            src_id = ev_entry.get("source_id")
            para_id = ev_entry.get("paragraph_id")
            quote_txt = ev_entry.get("quote")
            if not isinstance(src_id, str) or not src_id:
                err_list.append("%s lacks source_id." % ev_label)
                continue
            if not isinstance(para_id, str) or not para_id:
                err_list.append("%s lacks paragraph_id." % ev_label)
                continue
            if not isinstance(quote_txt, str) or not quote_txt.strip():
                err_list.append("%s lacks a nonempty original quote." % ev_label)
                continue
            cited_sources.add(src_id)
            para_key = (src_id, para_id)
            if para_key in conflicting_paras:
                err_list.append("%s cites an ambiguous duplicated paragraph: %s." % (ev_label, para_key))
                continue
            if para_key not in para_lookup:
                err_list.append("%s cites a source/paragraph absent from the material index: %s." % (ev_label, para_key))
                continue
            if len(quote_txt.strip()) < 8:
                warn_list.append("%s has a very short quotation; verify that it identifies the claim unambiguously." % ev_label)
            if len(quote_txt) > 500:
                warn_list.append("%s exceeds 500 characters; retain only the shortest sufficient contiguous passage." % ev_label)
            if quote_norm(quote_txt) not in quote_norm(para_lookup[para_key]["text"]):
                err_list.append("%s quote is not a contiguous substring of %s paragraph %s." % (ev_label, src_id, para_id))

    seen_papers = set()
    doi_map = {}
    for pos, paper_obj in enumerate(candidate["papers"]):
        if not isinstance(paper_obj, dict):
            err_list.append("papers[%d] must be an object." % pos)
            continue
        src_id = paper_obj.get("source_id")
        if not isinstance(src_id, str) or not src_id.strip():
            err_list.append("papers[%d] requires a nonempty source_id; DOI strings are allowed." % pos)
        if src_id in seen_papers:
            err_list.append("Duplicate paper source_id: %s" % src_id)
        seen_papers.add(src_id)
        avail_state = paper_obj.get("availability", "available")
        if avail_state not in {"available", "partial", "missing", "unreadable"}:
            err_list.append("Paper %s has invalid availability %r." % (src_id, avail_state))
        if avail_state != "available" and candidate.get("status") == "success":
            err_list.append("Paper %s is %s; candidate status must be partial rather than success." % (src_id, avail_state))
        if src_id not in known_sources and avail_state == "available":
            err_list.append("Available paper %s has no paragraphs in the material index." % src_id)
        doi_str = paper_obj.get("doi")
        if doi_str:
            doi_map.setdefault(norm(doi_str), []).append(src_id)
    for doi_norm, src_list in doi_map.items():
        if len(src_list) > 1:
            err_list.append("Multiple source IDs share DOI %s; verify that two formats were not treated as two papers." % doi_norm)
    for missing_src in sorted(known_sources - seen_papers):
        err_list.append("Indexed source %s is missing from papers metadata." % missing_src)

    node_map = {}
    for pos, node_obj in enumerate(candidate["nodes"]):
        owner_tag = "nodes[%d]" % pos
        if not isinstance(node_obj, dict):
            err_list.append("%s must be an object." % owner_tag)
            continue
        owner_tag = "node %s" % node_obj.get("id", pos)
        _check_stable_id(owner_tag, node_obj.get("id"))
        if node_obj.get("id") in node_map:
            err_list.append("Duplicate node ID: %s" % node_obj.get("id"))
        node_map[node_obj.get("id")] = node_obj
        for req_field in ("label", "type", "scope"):
            if not isinstance(node_obj.get(req_field), str) or not node_obj[req_field].strip():
                err_list.append("%s requires nonempty %s." % (owner_tag, req_field))
        if node_obj.get("scope") not in {"concept", "study_specific"}:
            err_list.append("%s scope must be concept or study_specific." % owner_tag)
        if not isinstance(node_obj.get("aliases"), list) or not all(isinstance(val, str) for val in node_obj.get("aliases", [])):
            err_list.append("%s aliases must be an array of strings." % owner_tag)
        _check_evidence_list(owner_tag, node_obj.get("evidence"))

    edge_map = {}
    for pos, edge_obj in enumerate(candidate["edges"]):
        owner_tag = "edges[%d]" % pos
        if not isinstance(edge_obj, dict):
            err_list.append("%s must be an object." % owner_tag)
            continue
        owner_tag = "edge %s" % edge_obj.get("id", pos)
        _check_stable_id(owner_tag, edge_obj.get("id"))
        if edge_obj.get("id") in edge_map:
            err_list.append("Duplicate edge ID: %s" % edge_obj.get("id"))
        edge_map[edge_obj.get("id")] = edge_obj
        for end_field in ("subject", "object"):
            if edge_obj.get(end_field) not in node_map:
                err_list.append("%s %s references missing node %r." % (owner_tag, end_field, edge_obj.get(end_field)))
        if not isinstance(edge_obj.get("predicate"), str) or not PREDICATE_RE.fullmatch(edge_obj.get("predicate", "")):
            err_list.append("%s predicate must be lowercase snake_case." % owner_tag)
        if edge_obj.get("claim_mode") not in CLAIM_MODES:
            err_list.append("%s claim_mode must be one of %s." % (owner_tag, sorted(CLAIM_MODES)))
        if edge_obj.get("evidence_strength") not in EVIDENCE_STRENGTHS:
            err_list.append("%s evidence_strength must be direct or indirect." % owner_tag)
        if not isinstance(edge_obj.get("conditions"), str):
            err_list.append("%s conditions must be a string with source scope or an explicit not-reported statement." % owner_tag)
        elif not edge_obj["conditions"].strip():
            warn_list.append("%s has empty conditions; distinguish truly unspecified conditions from an omitted review." % owner_tag)
        _check_evidence_list(owner_tag, edge_obj.get("evidence"))

    for pos, align_item in enumerate(candidate["alignments"]):
        owner_tag = "alignments[%d]" % pos
        if not isinstance(align_item, dict):
            err_list.append("%s must be an object." % owner_tag)
            continue
        if align_item.get("scope") not in {"cross_paper", "within_paper"}:
            err_list.append("%s has invalid scope." % owner_tag)
        if align_item.get("decision") not in ALIGNMENT_DECISIONS:
            err_list.append("%s has invalid decision." % owner_tag)
        if not isinstance(align_item.get("surfaces"), list) or len(align_item["surfaces"]) < 2 or not all(
            isinstance(val, str) and val for val in align_item["surfaces"]
        ):
            err_list.append("%s requires at least two surface forms." % owner_tag)
        if not isinstance(align_item.get("node_ids"), list) or not align_item["node_ids"]:
            err_list.append("%s requires related node_ids." % owner_tag)
        else:
            for nid in align_item["node_ids"]:
                if nid not in node_map:
                    err_list.append("%s references missing node %s." % (owner_tag, nid))
        if not isinstance(align_item.get("rationale"), str) or not align_item["rationale"].strip():
            err_list.append("%s requires an evidence-based rationale." % owner_tag)

        ev_rows = align_item.get("evidence") if isinstance(align_item.get("evidence"), list) else []
        align_sources = {
            ev.get("source_id") for ev in ev_rows
            if isinstance(ev, dict) and isinstance(ev.get("source_id"), str)
        }
        if align_item.get("scope") == "cross_paper" and len(align_sources) < 2:
            err_list.append("%s cross_paper decision requires evidence from at least two independent source_ids." % owner_tag)
        if align_item.get("decision") == "merged":
            if len(align_item.get("node_ids", [])) != 1:
                err_list.append("%s merged decision must identify exactly one surviving canonical node." % owner_tag)
            elif align_item["node_ids"][0] in node_map:
                surviving_node = node_map[align_item["node_ids"][0]]
                surviving_sources = {
                    ev.get("source_id") for ev in surviving_node.get("evidence", [])
                    if isinstance(ev, dict) and isinstance(ev.get("source_id"), str)
                }
                if not align_sources.issubset(surviving_sources):
                    err_list.append("%s surviving node must retain evidence from every source used for the merge." % owner_tag)
                if surviving_node.get("scope") == "study_specific" and align_item.get("scope") == "cross_paper":
                    warn_list.append("%s merges a study_specific node across papers; confirm explicit same-instance identity rather than shared terminology." % owner_tag)
        if align_item.get("decision") == "kept_separate" and len(align_item.get("node_ids", [])) < 2:
            err_list.append("%s kept_separate decision must name at least two retained candidate nodes." % owner_tag)
        _check_evidence_list(owner_tag, align_item.get("evidence"))

    cross_alignments = [
        item for item in candidate["alignments"] if isinstance(item, dict) and item.get("scope") == "cross_paper"
    ]
    if not cross_alignments:
        warn_list.append("No cross-paper alignment candidate was recorded; confirm that no plausible alias or same-name candidate exists.")
    if not any(item.get("decision") == "merged" for item in cross_alignments):
        warn_list.append("No cross-paper merge decision was recorded; retain only if no merge is evidence-supported.")
    if not any(item.get("decision") in {"kept_separate", "undetermined"} for item in cross_alignments):
        warn_list.append("No cross-paper kept_separate/undetermined decision was recorded; explicitly examine different objects and study-specific scope.")

    for pos, conf_item in enumerate(candidate["conflicts"]):
        owner_tag = "conflicts[%d]" % pos
        if not isinstance(conf_item, dict):
            err_list.append("%s must be an object." % owner_tag)
            continue
        _check_stable_id(owner_tag + ".id", conf_item.get("id"))
        if conf_item.get("kind") not in CONFLICT_KINDS:
            err_list.append("%s has invalid kind." % owner_tag)
        if conf_item.get("status") not in {"unresolved", "resolved_by_source_scope"}:
            err_list.append("%s has invalid status." % owner_tag)
        if not isinstance(conf_item.get("description"), str) or not conf_item["description"].strip():
            err_list.append("%s requires description." % owner_tag)
        for ref_field, reg_map in (("node_ids", node_map), ("edge_ids", edge_map)):
            ref_vals = conf_item.get(ref_field, [])
            if not isinstance(ref_vals, list):
                err_list.append("%s %s must be an array." % (owner_tag, ref_field))
            else:
                for ref_id in ref_vals:
                    if ref_id not in reg_map:
                        err_list.append("%s references missing %s %s." % (owner_tag, ref_field, ref_id))
        _check_evidence_list(owner_tag, conf_item.get("evidence"))
    if not candidate["conflicts"]:
        warn_list.append("No conflicts were recorded; confirm this after checking same-name objects, conditions, and source-internal contradictions.")

    seen_unc_ids = set()
    for pos, unc_item in enumerate(candidate["uncertainties"]):
        owner_tag = "uncertainties[%d]" % pos
        if not isinstance(unc_item, dict) or not isinstance(unc_item.get("description"), str) or not unc_item["description"].strip():
            err_list.append("%s requires a concrete description." % owner_tag)
            continue
        _check_stable_id(owner_tag + ".id", unc_item.get("id"))
        if unc_item.get("id") in seen_unc_ids:
            err_list.append("Duplicate uncertainty ID: %s" % unc_item.get("id"))
        seen_unc_ids.add(unc_item.get("id"))

    if not candidate["changes"]:
        err_list.append("changes must record at least the actual initial build or update actions.")
    for pos, chg_item in enumerate(candidate["changes"]):
        owner_tag = "changes[%d]" % pos
        if not isinstance(chg_item, dict) or chg_item.get("action") not in CHANGE_ACTIONS:
            err_list.append("%s has invalid action." % owner_tag)
            continue
        if not isinstance(chg_item.get("details"), str) or not chg_item["details"].strip():
            err_list.append("%s requires actual-change details." % owner_tag)
        if not isinstance(chg_item.get("target_ids", []), list):
            err_list.append("%s target_ids must be an array." % owner_tag)

    seen_q_ids = set()
    if len(candidate["queries"]) < 3:
        err_list.append("At least three actual query specifications are required.")
    for pos, q_item in enumerate(candidate["queries"]):
        owner_tag = "queries[%d]" % pos
        if not isinstance(q_item, dict):
            err_list.append("%s must be an object." % owner_tag)
            continue
        _check_stable_id(owner_tag + ".id", q_item.get("id"))
        if q_item.get("id") in seen_q_ids:
            err_list.append("Duplicate query ID: %s" % q_item.get("id"))
        seen_q_ids.add(q_item.get("id"))
        if not isinstance(q_item.get("question"), str) or not q_item["question"].strip():
            err_list.append("%s requires a natural-language question." % owner_tag)
        q_kind = q_item.get("type")
        if q_kind not in QUERY_TYPES:
            err_list.append("%s has unsupported type %r." % (owner_tag, q_kind))
            continue
        req_params = {"search_nodes": ("text",), "neighbors": ("node",), "paths": ("from", "to"), "find_relations": ()}[q_kind]
        for param_field in req_params:
            if not isinstance(q_item.get(param_field), str) or not q_item[param_field].strip():
                err_list.append("%s requires nonempty %s." % (owner_tag, param_field))
        if q_kind == "neighbors" and q_item.get("direction", "both") not in {"in", "out", "both"}:
            err_list.append("%s has invalid direction." % owner_tag)
        if q_kind == "paths" and (
            not isinstance(q_item.get("max_depth", 3), int)
            or isinstance(q_item.get("max_depth", 3), bool)
            or not 1 <= q_item.get("max_depth", 3) <= 8
        ):
            err_list.append("%s max_depth must be an integer from 1 to 8." % owner_tag)
        if q_kind == "paths" and not isinstance(q_item.get("directed", True), bool):
            err_list.append("%s directed must be boolean." % owner_tag)
        if q_kind == "find_relations" and not any(flt in q_item for flt in ("predicate", "text", "source_id", "claim_mode")):
            err_list.append("%s requires at least one relation filter." % owner_tag)

    evidenced_sources = {
        ev_item["source_id"]
        for owner_obj in candidate["nodes"] + candidate["edges"]
        if isinstance(owner_obj, dict) and isinstance(owner_obj.get("evidence"), list)
        for ev_item in owner_obj["evidence"]
        if isinstance(ev_item, dict) and isinstance(ev_item.get("source_id"), str)
    }
    for src_id in sorted(known_sources - evidenced_sources):
        err_list.append("No substantive node/edge evidence represents indexed source %s." % src_id)
    return err_list, warn_list


def command_build(args):
    """Execute the `build` subcommand: validate candidate, run queries, and emit graph/query exports."""
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    val_path = out_dir / "validation.json"
    try:
        cand_doc = load_json(args.candidate)
        idx_doc = load_json(args.index)
        err_list, warn_list = validate_candidate(cand_doc, idx_doc)
        if err_list:
            val_report = {"valid": False, "errors": err_list, "warnings": warn_list, "executed_queries": 0}
            write_json(path=val_path, data=val_report)
            print(json.dumps({"valid": False, "errors": len(err_list), "validation": str(val_path)}, ensure_ascii=False), file=sys.stderr)
            return 2

        graph_doc = {key: val for key, val in cand_doc.items() if key != "queries"}
        graph_doc["schema_version"] = "1.0"
        q_results = [execute_query(cand_doc, q_item) for q_item in cand_doc["queries"]]

        diff_summary = None
        if args.previous_graph:
            prev_graph = load_json(args.previous_graph)
            prev_node_ids = {item.get("id") for item in prev_graph.get("nodes", []) if isinstance(item, dict)}
            prev_edge_ids = {item.get("id") for item in prev_graph.get("edges", []) if isinstance(item, dict)}
            curr_node_ids = {item["id"] for item in cand_doc["nodes"]}
            curr_edge_ids = {item["id"] for item in cand_doc["edges"]}
            diff_summary = {
                "retained_node_ids": sorted(prev_node_ids & curr_node_ids),
                "added_node_ids": sorted(curr_node_ids - prev_node_ids),
                "removed_node_ids": sorted(prev_node_ids - curr_node_ids),
                "retained_edge_ids": sorted(prev_edge_ids & curr_edge_ids),
                "added_edge_ids": sorted(curr_edge_ids - prev_edge_ids),
                "removed_edge_ids": sorted(prev_edge_ids - curr_edge_ids),
            }

        val_report = {
            "valid": True,
            "errors": [],
            "warnings": warn_list,
            "counts": {
                "papers": len(cand_doc["papers"]),
                "nodes": len(cand_doc["nodes"]),
                "edges": len(cand_doc["edges"]),
                "alignments": len(cand_doc["alignments"]),
                "conflicts": len(cand_doc["conflicts"]),
                "uncertainties": len(cand_doc["uncertainties"]),
                "changes": len(cand_doc["changes"]),
                "queries": len(q_results),
            },
            "source_ids_with_evidence": sorted(
                {item["source_id"] for owner in cand_doc["nodes"] + cand_doc["edges"] for item in owner["evidence"]}
            ),
            "executed_queries": len(q_results),
            "query_statuses": {res["id"]: res["status"] for res in q_results},
        }
        if diff_summary is not None:
            val_report["change_summary"] = diff_summary

        write_json(path=out_dir / "graph.json", data=graph_doc)
        write_json(path=out_dir / "query-results.json", data={"case_id": cand_doc["case_id"], "queries": q_results})
        write_json(path=val_path, data=val_report)
        write_text_lf(path=out_dir / "graph.md", text=graph_markdown(graph_doc))
        write_text_lf(path=out_dir / "query-results.md", text=queries_markdown(q_results))
        write_graphml(graph_doc, out_dir / "graph.graphml")
        print(json.dumps({"valid": True, "output_dir": str(out_dir), "counts": val_report["counts"], "warnings": len(warn_list)}, ensure_ascii=False))
        return 0
    except ToolError as exc:
        write_json(path=val_path, data={"valid": False, "errors": [str(exc)], "warnings": [], "executed_queries": 0})
        print("Error: %s" % exc, file=sys.stderr)
        return 2
    except (KeyError, TypeError, AttributeError) as exc:
        err_msg = "Candidate structure could not be processed: %s: %s" % (type(exc).__name__, exc)
        write_json(path=val_path, data={"valid": False, "errors": [err_msg], "warnings": [], "executed_queries": 0})
        print("Error: %s" % err_msg, file=sys.stderr)
        return 2


def json_value_matches_type(value, expected):
    """Verify whether a JSON value matches a declared JSON-Schema or Python type specification."""
    if expected is None:
        return True
    if isinstance(expected, list):
        return any(json_value_matches_type(value, option) for option in expected)
    type_aliases = {"str": "string", "bool": "boolean", "dict": "object", "list": "array", "int": "integer", "float": "number"}
    normalized_type = type_aliases.get(expected, expected)
    type_validators = {
        "string": lambda item: isinstance(item, str),
        "object": lambda item: isinstance(item, dict),
        "array": lambda item: isinstance(item, list),
        "boolean": lambda item: isinstance(item, bool),
        "integer": lambda item: isinstance(item, int) and not isinstance(item, bool),
        "number": lambda item: isinstance(item, (int, float)) and not isinstance(item, bool),
        "null": lambda item: item is None,
    }
    return type_validators.get(normalized_type, lambda item: True)(value)


def original_contract_fields(case):
    """Extract expected field names and specs from any supported case output_contract layout."""
    raw_contract = case.get("output_contract")
    if raw_contract is None:
        raise ToolError("case.json has no output_contract; original-field compliance cannot be verified.")
    container = raw_contract
    meta_keys = {"$schema", "title", "description", "version"}
    if isinstance(raw_contract, dict) and isinstance(raw_contract.get("properties"), dict):
        container = raw_contract["properties"]
        meta_keys = set()
    elif isinstance(raw_contract, dict) and "fields" in raw_contract:
        container = raw_contract["fields"]
        meta_keys = set()

    recovered_fields = {}
    if isinstance(container, dict):
        for field_name, field_spec in container.items():
            if field_name in meta_keys:
                continue
            recovered_fields[field_name] = field_spec
    elif isinstance(container, list):
        for idx, field_spec in enumerate(container):
            if isinstance(field_spec, str):
                recovered_fields[field_spec] = {}
            elif isinstance(field_spec, dict):
                field_name = field_spec.get("name", field_spec.get("field", field_spec.get("key")))
                if not isinstance(field_name, str) or not field_name:
                    raise ToolError("output_contract field %d lacks a name/field/key." % idx)
                recovered_fields[field_name] = field_spec
            else:
                raise ToolError("output_contract field %d has an unsupported specification." % idx)
    else:
        raise ToolError("Unsupported output_contract shape; expected properties, fields, a mapping, or a field list.")
    if not recovered_fields:
        raise ToolError("No fields were recovered from output_contract.")
    return recovered_fields


def command_check_result(args):
    """Verify result.json against case output_contract, case_id, query exposure, and validation status."""
    out_report_path = Path(args.output)
    try:
        case_doc = load_json(args.case)
        result_doc = load_json(args.result)
        graph_doc = load_json(args.graph)
        queries_doc = load_json(args.queries)
        val_doc = load_json(args.validation)
        err_list = []
        warn_list = []

        if not isinstance(result_doc, dict):
            raise ToolError("result.json root must be an object.")
        expected_case_id = case_doc.get("case_id")
        if not isinstance(expected_case_id, str) or not expected_case_id:
            err_list.append("case.json lacks a nonempty case_id.")
        if result_doc.get("case_id") != expected_case_id:
            err_list.append("result.json case_id does not exactly match case.json.")
        if graph_doc.get("case_id") != expected_case_id or queries_doc.get("case_id") != expected_case_id:
            err_list.append("graph.json or query-results.json case_id differs from case.json.")

        contract_fields = original_contract_fields(case_doc)
        typed_fields = {}
        for field_name, field_spec in contract_fields.items():
            if field_name not in result_doc:
                err_list.append("result.json is missing original output_contract field %s." % field_name)
                continue
            declared_type = (
                field_spec
                if isinstance(field_spec, str)
                else field_spec.get("type")
                if isinstance(field_spec, dict)
                else None
            )
            if declared_type is not None:
                typed_fields[field_name] = declared_type
                if not json_value_matches_type(result_doc[field_name], declared_type):
                    err_list.append("result.json field %s does not match declared type %s." % (field_name, declared_type))

        if val_doc.get("valid") is not True:
            err_list.append("Graph validation is not valid; final result cannot be certified complete.")
        q_rows = queries_doc.get("queries") if isinstance(queries_doc, dict) else None
        if not isinstance(q_rows, list) or len(q_rows) < 3:
            err_list.append("query-results.json must contain at least three executed queries.")
            q_rows = []
        elif not all(isinstance(row, dict) and row.get("executed") is True for row in q_rows):
            err_list.append("Every query row must record executed=true.")

        result_blob = json.dumps(result_doc, ensure_ascii=False)
        for row in q_rows:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                err_list.append("An executed query lacks a stable string ID.")
            elif '"%s"' % row["id"] not in result_blob:
                err_list.append("result.json does not expose executed query ID %s or its returned result." % row["id"])

        status_vals = [result_doc.get(key) for key in ("status", "run_status", "state") if key in result_doc]
        if not status_vals or not any(isinstance(val, str) and val.strip() for val in status_vals):
            err_list.append("result.json must expose a nonempty run status in status, run_status, or state.")
        if graph_doc.get("status") != "success":
            success_tokens = {"success", "complete", "completed", "成功"}
            if any(isinstance(val, str) and val.strip().casefold() in success_tokens for val in status_vals):
                err_list.append("A partial/failed graph cannot be paired with a successful final run status.")
        if graph_doc.get("uncertainties") and not any(
            key in result_doc for key in ("uncertainty", "uncertainties", "limitations", "known_limits", "graph", "result")
        ):
            err_list.append("Nonempty graph uncertainties are not exposed through result.json or an embedded graph/result object.")
        if graph_doc.get("changes") and not any(
            key in result_doc for key in ("changes", "change_record", "change_records", "change_log", "history", "graph", "result")
        ):
            err_list.append("Graph changes are not exposed through result.json or an embedded graph/result object.")
        if val_doc.get("warnings"):
            warn_list.append("Graph validation contains warnings; verify they were considered rather than silently ignored.")

        final_report = {
            "valid": not err_list,
            "case_id": expected_case_id,
            "checked_original_fields": sorted(contract_fields),
            "checked_typed_fields": typed_fields,
            "executed_queries": len(q_rows),
            "errors": err_list,
            "warnings": warn_list,
        }
        write_json(path=out_report_path, data=final_report)
        print(json.dumps({"valid": not err_list, "output": str(out_report_path), "errors": len(err_list)}, ensure_ascii=False))
        return 0 if not err_list else 2
    except ToolError as exc:
        write_json(path=out_report_path, data={"valid": False, "errors": [str(exc)], "warnings": []})
        print("Error: %s" % exc, file=sys.stderr)
        return 2


def build_parser():
    """Construct the command-line parser for index, build, and check-result subcommands."""
    cli = argparse.ArgumentParser(description=__doc__)
    cmd_parsers = cli.add_subparsers(dest="command", required=True)

    index_cmd = cmd_parsers.add_parser("index", help="Index source paragraphs and exact JATS locators.")
    index_cmd.add_argument("--input-dir", required=True)
    index_cmd.add_argument("--output", required=True)
    index_cmd.set_defaults(handler=command_index)

    build_cmd = cmd_parsers.add_parser("build", help="Validate, export, and query a candidate graph.")
    build_cmd.add_argument("--candidate", required=True)
    build_cmd.add_argument("--index", required=True)
    build_cmd.add_argument("--output-dir", required=True)
    build_cmd.add_argument("--previous-graph")
    build_cmd.set_defaults(handler=command_build)

    check_cmd = cmd_parsers.add_parser("check-result", help="Check result.json against the original case output contract.")
    check_cmd.add_argument("--case", required=True)
    check_cmd.add_argument("--result", required=True)
    check_cmd.add_argument("--graph", required=True)
    check_cmd.add_argument("--queries", required=True)
    check_cmd.add_argument("--validation", required=True)
    check_cmd.add_argument("--output", required=True)
    check_cmd.set_defaults(handler=command_check_result)
    return cli


def main(argv=None):
    """CLI entrypoint dispatching the chosen subcommand and handling ToolError gracefully."""
    cli = build_parser()
    parsed_args = cli.parse_args(argv)
    try:
        return parsed_args.handler(parsed_args)
    except ToolError as exc:
        print("Error: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
