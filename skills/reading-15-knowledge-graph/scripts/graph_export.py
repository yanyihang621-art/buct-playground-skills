#!/usr/bin/env python3
"""graph_export.py — 图谱导出：JSON → nodes/edges CSV + GraphML + JSON-LD。

用法: python3 graph_export.py graph.json --outdir /app/output [--base https://example.org/kg]
"""
import argparse
import csv
import json
import os
import re


def slug(raw_name):
    """Build a URL-safe lowercase slug identifier capped at 40 characters."""
    return re.sub(r"[^A-Za-z0-9]+", "-", (raw_name or "kg"))[:40].strip("-").lower() or "kg"


def _escape_xml(raw_text):
    """Escape XML special characters for safe GraphML attribute and text output."""
    return (raw_text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def main():
    """Load graph JSON and export nodes.csv, edges.csv, graph.graphml, and graph.jsonld."""
    cli = argparse.ArgumentParser()
    cli.add_argument("graph_json")
    cli.add_argument("--base", default="https://example.org/kg")
    cli.add_argument("--outdir", required=True)
    parsed_args = cli.parse_args()

    with open(parsed_args.graph_json, encoding="utf-8") as graph_handle:
        graph_doc = json.load(graph_handle)
    nodes, edges = graph_doc.get("nodes", []), graph_doc.get("edges", [])
    os.makedirs(parsed_args.outdir, exist_ok=True)

    # Export node table as CSV
    with open(os.path.join(parsed_args.outdir, "nodes.csv"), "w", encoding="utf-8", newline="") as nodes_csv:
        csv_writer = csv.writer(nodes_csv)
        csv_writer.writerow(["id", "name", "type", "aliases", "source_doc", "loc"])
        for node in nodes:
            csv_writer.writerow([
                node.get("id"),
                node.get("name"),
                node.get("type"),
                "|".join(node.get("aliases", [])),
                node.get("source_doc"),
                json.dumps(node.get("loc", {}), ensure_ascii=False),
            ])

    # Export edge table as CSV
    with open(os.path.join(parsed_args.outdir, "edges.csv"), "w", encoding="utf-8", newline="") as edges_csv:
        csv_writer = csv.writer(edges_csv)
        csv_writer.writerow([
            "id", "subject", "predicate", "object", "qualifier",
            "source_doc", "evidence_type", "confidence",
        ])
        for edge in edges:
            csv_writer.writerow([
                edge.get("id"),
                edge.get("subject"),
                edge.get("predicate"),
                edge.get("object"),
                edge.get("qualifier"),
                edge.get("source_doc"),
                edge.get("evidence_type"),
                edge.get("confidence"),
            ])

    # Export directed GraphML representation
    graphml_lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
        '  <key id="t" for="node" attr.name="type" attr.type="string"/>',
        '  <key id="s" for="edge" attr.name="source_doc" attr.type="string"/>',
        '  <graph id="G" edgedefault="directed">',
    ]
    for node in nodes:
        graphml_lines.append(f'    <node id="{_escape_xml(node.get("id"))}"><data key="t">{_escape_xml(node.get("type"))}</data></node>')
    for edge in edges:
        graphml_lines.append(
            f'    <edge id="{_escape_xml(edge.get("id", "e"))}" source="{_escape_xml(edge.get("subject"))}" target="{_escape_xml(edge.get("object"))}">'
            f'<data key="s">{_escape_xml(edge.get("source_doc"))}</data></edge>'
        )
    graphml_lines += ["  </graph>", "</graphml>"]
    with open(os.path.join(parsed_args.outdir, "graph.graphml"), "w", encoding="utf-8") as graphml_handle:
        graphml_handle.write("\n".join(graphml_lines) + "\n")

    # Export JSON-LD knowledge graph document
    graph_uri = f"{parsed_args.base}/{slug(graph_doc.get('name'))}"
    jsonld_doc = {
        "@context": {"kg": f"{parsed_args.base}/", "dcterms": "http://purl.org/dc/terms/"},
        "@graph": (
            [
                {
                    "@id": f"{graph_uri}/node/{node['id']}",
                    "@type": f"kg:{node.get('type', 'entity')}",
                    "dcterms:title": node.get("name"),
                    "kg:aliases": node.get("aliases", []),
                    "kg:source": node.get("source_doc"),
                }
                for node in nodes
            ]
            + [
                {
                    "@id": f"{graph_uri}/edge/{edge.get('id', 'e' + str(idx))}",
                    "@type": "kg:Relation",
                    "kg:subject": {"@id": f"{graph_uri}/node/{edge.get('subject')}"},
                    "kg:predicate": edge.get("predicate"),
                    "kg:object": {"@id": f"{graph_uri}/node/{edge.get('object')}"},
                    "kg:qualifier": edge.get("qualifier"),
                    "kg:evidence": edge.get("evidence_quote"),
                    "dcterms:source": edge.get("source_doc"),
                }
                for idx, edge in enumerate(edges)
            ]
        ),
    }
    with open(os.path.join(parsed_args.outdir, "graph.jsonld"), "w", encoding="utf-8") as jsonld_handle:
        json.dump(jsonld_doc, jsonld_handle, ensure_ascii=False, indent=1)
    print(f"exported nodes={len(nodes)} edges={len(edges)} (csv/graphml/jsonld)")


if __name__ == "__main__":
    main()
