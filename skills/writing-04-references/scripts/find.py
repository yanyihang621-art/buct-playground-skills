#!/usr/bin/env python3
"""Query prepared bibliography records, claim coverage, evidence passages, manuscript lines, or render PDF pages."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--work", default="/app/work/w04")
    ap.add_argument("--bib", nargs="?", const="", help="Search canonical library (optional regex)")
    ap.add_argument("--claims", action="store_true", help="List uncited claim candidates and flagged checks")
    ap.add_argument("--evidence", nargs="?", const="", help="Search supporting evidence passages (optional regex)")
    ap.add_argument("--manuscript", nargs="?", const="1-80", help="Read manuscript_draft.md lines (e.g. 1-80)")
    ap.add_argument("--render-page", nargs=2, metavar=("PDF_REL", "PAGE"), help="Render PDF page from input_dir")
    ap.add_argument("--out-png", type=Path, help="Destination PNG path for --render-page")
    args = ap.parse_args()

    work = Path(args.work)
    if args.bib is not None:
        lib = _load(work / "canonical_library.json")
        pat = re.compile(args.bib, re.I) if args.bib else None
        hits = []
        for r in lib.get("records", []):
            blob = " ".join([r.get("cite_key", ""), r.get("title", ""), r.get("alt_title") or "",
                             " ".join(r.get("authors", [])), str(r.get("year") or ""), r.get("doi") or "", r.get("abstract") or ""])
            if not pat or pat.search(blob):
                hits.append({
                    "cite_key": r["cite_key"],
                    "aliases": r.get("aliases", []),
                    "authors": r.get("authors", [])[:5],
                    "year": r.get("year"),
                    "title": r.get("title"),
                    "venue": r.get("venue"),
                    "doi": r.get("doi"),
                    "missing_fields": r.get("missing_fields", []),
                    "abstract_preview": (r.get("abstract") or "")[:300],
                })
        print(json.dumps(hits[:40], ensure_ascii=False, indent=2))
        return 0

    if args.claims:
        cov = _load(work / "claim_coverage.json")
        items = [c for c in cov.get("clauses", []) if c.get("triage") in ("inspect_missing_citation", "cited_scope")]
        print(json.dumps({"summary": cov.get("summary"), "items": items[:40]}, ensure_ascii=False, indent=2))
        return 0

    if args.evidence is not None:
        passages = _load(work / "evidence_passages.json")
        pat = re.compile(args.evidence, re.I) if args.evidence else None
        hits = [p for p in passages if not pat or pat.search(p.get("text", ""))]
        print(json.dumps(hits[:30], ensure_ascii=False, indent=2))
        return 0

    if args.manuscript is not None:
        lines = (work / "manuscript_draft.md").read_text(encoding="utf-8-sig").splitlines()
        m = re.fullmatch(r"(\d+)-(\d+)", args.manuscript.strip())
        lo, hi = (int(m[1]), int(m[2])) if m else (1, len(lines))
        for i in range(max(1, lo), min(len(lines), hi) + 1):
            print(f"{i:4d}: {lines[i - 1]}")
        return 0

    if args.render_page:
        state = _load(work / "prepare_state.json")
        pdf_path = (Path(state["input_dir"]) / args.render_page[0]).resolve()
        if not pdf_path.is_file():
            raise FileNotFoundError(f"PDF not found: {pdf_path}")
        page_no = int(args.render_page[1])
        out_png = args.out_png or (work / f"page_{page_no:03d}.png")
        out_png.parent.mkdir(parents=True, exist_ok=True)
        import fitz
        with fitz.open(pdf_path) as doc:
            doc[page_no - 1].get_pixmap(dpi=150, alpha=False).save(str(out_png))
        print(json.dumps({"rendered": str(out_png), "page": page_no}, ensure_ascii=False))
        return 0

    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
