#!/usr/bin/env python3
"""Read batches of translatable source segments with context, must_preserve facts, and locked terms."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from segment_and_protect import sentence_spans


def _matching_terms(source_text: str, glossary_entries: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    hits: List[Dict[str, str]] = []
    for e in glossary_entries:
        if e.get("status") not in ("locked", "keep_verbatim"):
            continue
        variants = [e["source_term"]] + list(e.get("aliases", []))
        if any(re.search(rf"(?<![A-Za-z0-9\-]){re.escape(v)}(?![A-Za-z0-9\-])", source_text, re.I) for v in variants):
            hits.append({"source": e["source_term"], "target": e["target_zh"], "status": e["status"]})
    return hits


def read_batch(
    segments: List[Dict[str, Any]],
    start: int,
    count: int,
    include_verbatim: bool = False,
    glossary_entries: List[Dict[str, Any]] | None = None,
) -> Dict[str, Any]:
    if start < 0 or count < 1:
        raise ValueError("start must be nonnegative and count must be positive")
    pool = segments if include_verbatim else [s for s in segments if not s.get("auto_verbatim")]
    stop = min(start + count, len(pool))
    rows = []
    glos = glossary_entries or []
    for row in pool[start:stop]:
        item = {
            key: row[key]
            for key in ("segment_id", "role", "section_path", "source_text", "masked_text", "protected_tokens", "must_preserve", "source_locator")
            if key in row
        }
        item["source_sentence_count"] = len(sentence_spans(row["source_text"]))
        if glos:
            matched = _matching_terms(row["source_text"], glos)
            if matched:
                item["locked_terms_in_segment"] = matched
        rows.append(item)
    return {
        "total_all_segments": len(segments),
        "total_translatable": len(pool),
        "start": start,
        "returned": len(rows),
        "next_start": stop if stop < len(pool) else None,
        "remaining_translatable": max(0, len(pool) - stop),
        "preceding_context": pool[start - 1]["source_text"][-400:] if 0 < start <= len(pool) else "",
        "following_context": pool[stop]["source_text"][:400] if stop < len(pool) else "",
        "segments": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", default=None, help="Work directory from prepare.py (auto-loads translation/segments.json & glossary.json)")
    parser.add_argument("--segments", type=Path, default=None, help="Explicit segments.json path")
    parser.add_argument("--glossary", type=Path, default=None, help="Optional glossary.json path")
    parser.add_argument("--start", type=int, default=0, help="Zero-based offset in translatable queue")
    parser.add_argument("--count", type=int, default=20, help="Segments per batch (default 20)")
    parser.add_argument("--include-verbatim", action="store_true", help="Include auto_verbatim segments (authors, refs, equations)")
    args = parser.parse_args()

    if args.segments:
        seg_path = args.segments
        glos_path = args.glossary or seg_path.with_name("glossary.json")
    elif args.work:
        seg_path = Path(args.work) / "translation" / "segments.json"
        glos_path = args.glossary or (Path(args.work) / "translation" / "glossary.json")
    else:
        seg_path = Path("/app/work/r03/translation/segments.json")
        glos_path = args.glossary or Path("/app/work/r03/translation/glossary.json")

    index = json.loads(seg_path.read_text(encoding="utf-8-sig"))
    glos_entries = []
    if glos_path.is_file():
        glos_entries = json.loads(glos_path.read_text(encoding="utf-8-sig")).get("entries", [])
    res = read_batch(
        index["segments"], args.start, args.count,
        include_verbatim=args.include_verbatim, glossary_entries=glos_entries,
    )
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
