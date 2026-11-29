#!/usr/bin/env python3
"""Targeted search over Writing 09 indexed materials, parameters, run metrics, tables, and PDF pages."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))


def _load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Search Writing 09 reader passages, parameters, and run metrics.")
    parser.add_argument("--work", default="/app/work/w09")
    parser.add_argument("pattern", nargs="?", default=None)
    parser.add_argument("--doc", default=None, help="Filter by doc_id (e.g. doc_01)")
    parser.add_argument("--params", action="store_true", help="Print parameter provenance matrix.")
    parser.add_argument("--runs", action="store_true", help="Print run & baseline metrics table.")
    parser.add_argument("--tables", action="store_true", help="Print extracted table passages.")
    parser.add_argument("--anchor", default=None, help="Lookup exact anchor ID.")
    parser.add_argument("--page", type=int, default=None, help="Filter passages from a specific PDF page.")
    parser.add_argument("--render-page", type=int, default=None, help="Render 1-indexed PDF page to PNG.")
    parser.add_argument("--out-png", default=None)
    args = parser.parse_args()

    work = Path(args.work)
    if args.params:
        print((work / "parameter_matrix.md").read_text(encoding="utf-8"))
        return 0
    if args.runs:
        print((work / "run_metrics.md").read_text(encoding="utf-8"))
        return 0
    if args.render_page is not None:
        meta = _load_json(work / "meta.json")
        pdf_src = next((s for s in meta.get("sources", []) if s.get("format") == "pdf" and (not args.doc or s["doc_id"] == args.doc)), None)
        if not pdf_src:
            print(json.dumps({"error": "No matching PDF source."}))
            return 1
        pdf_path = Path(meta["input_dir"]) / pdf_src["path"]
        import fitz  # type: ignore
        with fitz.open(pdf_path) as doc:
            idx = max(0, min(len(doc) - 1, args.render_page - 1))
            out_png = Path(args.out_png or (work / f"{pdf_src['doc_id']}_p{args.render_page}.png"))
            out_png.parent.mkdir(parents=True, exist_ok=True)
            doc[idx].get_pixmap(dpi=150, alpha=False).save(str(out_png))
        print(json.dumps({"rendered": str(out_png), "page": args.render_page}))
        return 0

    entries = _load_json(work / "index.json")
    if args.doc:
        entries = [e for e in entries if e.get("doc_id") == args.doc]
    if args.anchor:
        entries = [e for e in entries if e.get("anchor") == args.anchor or e.get("source_id") == args.anchor]
    if args.tables:
        entries = [e for e in entries if e.get("kind") in ("table", "table_row", "table_header")]
    if args.page is not None:
        entries = [e for e in entries if e.get("page") == args.page]
    if args.pattern:
        rx = re.compile(args.pattern, re.I)
        entries = [e for e in entries if rx.search(e.get("text", "")) or rx.search(e.get("path", ""))]

    for e in entries[:50]:
        pg = f" p.{e['page']}" if e.get("page") is not None else ""
        print(f"[{e['doc_id']}:{e['anchor']}{pg} | {e['path']} @ {e['native_locator']}] {e['text'][:400]}")
    if len(entries) > 50:
        print(f"... ({len(entries) - 50} more entries omitted)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
