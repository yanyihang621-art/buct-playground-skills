#!/usr/bin/env python3
"""Search prepared manuscript spans, context/references, terminology, or render source PDF pages."""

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
    parser = argparse.ArgumentParser(description="Targeted lookup in Writing 02 work files.")
    parser.add_argument("--work", default="/app/work/w02")
    parser.add_argument("pattern", nargs="?", default=None)
    parser.add_argument("--sentences", default=None, help="Range like 1-40 or sent_0001-sent_0040")
    parser.add_argument("--ref", action="store_true", help="Search reference/context materials instead of manuscript spans.")
    parser.add_argument("--term", default=None, help="Inspect terminology entries & drift findings.")
    parser.add_argument("--page", type=int, default=None, help="Filter spans from a specific PDF page.")
    parser.add_argument("--render-page", type=int, default=None, help="Render 1-indexed PDF page to PNG.")
    parser.add_argument("--out-png", default=None)
    args = parser.parse_args()

    work = Path(args.work)
    if args.render_page is not None:
        meta = _load_json(work / "meta.json")
        materials = _load_json(work / "materials.json")
        pdf_rel = next((s for s in materials.get("sources", []) if str(s).lower().endswith(".pdf")), None)
        if not pdf_rel:
            print(json.dumps({"error": "No PDF source in selected sources."}))
            return 1
        pdf_path = Path(meta["input_dir"]) / pdf_rel
        import fitz  # type: ignore
        with fitz.open(pdf_path) as doc:
            idx = max(0, min(len(doc) - 1, args.render_page - 1))
            out_png = Path(args.out_png or (work / f"page_{args.render_page}.png"))
            out_png.parent.mkdir(parents=True, exist_ok=True)
            doc[idx].get_pixmap(dpi=150, alpha=False).save(str(out_png))
        print(json.dumps({"rendered": str(out_png), "page": args.render_page}))
        return 0

    if args.term is not None:
        gls = _load_json(work / "glossary.json")
        pat = re.compile(args.term, re.I)
        hits = [
            e for e in gls.get("entries", [])
            if pat.search(e.get("canonical", "")) or any(pat.search(v) for v in e.get("variants", []))
        ]
        drift = [d for d in gls.get("drift_findings", []) if pat.search(json.dumps(d, ensure_ascii=False))]
        print(json.dumps({"entries": hits, "drift": drift}, ensure_ascii=False, indent=2))
        return 0

    if args.ref:
        materials = _load_json(work / "materials.json")
        rx = re.compile(args.pattern, re.I) if args.pattern else None
        for ctx in materials.get("context", []):
            txt = ctx.get("text", "")
            if rx is None:
                print(f"=== {ctx['source']} ===\n{txt[:2000]}\n")
            else:
                matches = [ln for ln in txt.splitlines() if rx.search(ln)]
                if matches:
                    print(f"=== {ctx['source']} ===")
                    for m in matches[:25]:
                        print(" ", m)
        return 0

    guarded = _load_json(work / "guarded_sentences.json")
    sents = guarded.get("sentences", [])
    if args.sentences:
        m = re.match(r"^(?:sent_)?(\d+)(?:-(?:sent_)?(\d+))?$", args.sentences.strip())
        if m:
            lo = int(m.group(1))
            hi = int(m.group(2) or lo)
            sents = sents[max(0, lo - 1):hi]
    if args.page is not None:
        sents = [s for s in sents if (s.get("source_location") or {}).get("page") == args.page]
    if args.pattern:
        rx = re.compile(args.pattern, re.I)
        sents = [s for s in sents if rx.search(s.get("source_text", ""))]
    for s in sents[:60]:
        loc = (s.get("source_location") or {}).get("location", f"line {s['line']}")
        print(f"[{s['sent_id']} | {s['role']} | {loc}] {s['source_text']}")
    if len(sents) > 60:
        print(f"... ({len(sents) - 60} more spans omitted)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
