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
from translation_scope import _section_names, normal

# This estimate budgets both the material read and the translation to be
# authored. It is not a tokenizer or a measured API token count.
DEFAULT_BUDGET = 14000


def _estimate(text):
    non_ascii = sum(not c.isascii() for c in text)
    return max(1, (len(text) - non_ascii + 2) // 3 + non_ascii)


def _cost(seg):
    # Allow for row IDs, location, bilingual output and a short rationale.
    return 85 + 2 * _estimate(seg["source_text"]) + _estimate(" ".join(seg.get("section_path", [])))


def _stop(pool, start, budget, count):
    if start < 0 or budget <= 0 or count is not None and count <= 0:
        raise ValueError("start must be nonnegative; budget and count must be positive")
    end = min(start + count, len(pool)) if count is not None else len(pool)
    used = 450  # context on both edges and batch metadata
    for i in range(start, end):
        add = _cost(pool[i])
        if i > start and used + add > budget:
            return i, used
        used += add
    return end, used


def batch_plan(segments, budget=DEFAULT_BUDGET):
    pool = [s for s in segments if not s.get("auto_verbatim")]
    batches = []
    start = 0
    while start < len(pool):
        end, estimated = _stop(pool, start, budget, None)
        batches.append({"start": start, "count": end-start, "estimated_tokens": estimated,
                        "first_id":pool[start]["segment_id"], "last_id":pool[end-1]["segment_id"]})
        start = end
    return batches


def _matching_terms(source_text: str, glossary_entries: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    hits: List[Dict[str, str]] = []
    for e in glossary_entries:
        if e.get("status") not in ("locked", "keep_verbatim", "proposed"):
            continue
        variants = [e["source_term"]] + list(e.get("aliases", []))
        if any(re.search(rf"(?<![A-Za-z0-9\-]){re.escape(v)}(?![A-Za-z0-9\-])", source_text, re.I) for v in variants):
            hits.append({"source": e["source_term"], "target": e["target_zh"], "status": e["status"]})
    return hits


def read_batch(
    segments: List[Dict[str, Any]],
    start: int,
    count: int | None = None,
    include_verbatim: bool = False,
    glossary_entries: List[Dict[str, Any]] | None = None,
    budget: int = DEFAULT_BUDGET,
    details: bool = False,
) -> Dict[str, Any]:
    pool = segments if include_verbatim else [s for s in segments if not s.get("auto_verbatim")]
    stop, cost = _stop(pool, start, budget, count)
    rows = []
    glos = glossary_entries or []
    matched_terms = {}
    for row in pool[start:stop]:
        item = {
            key: row[key]
            for key in ("segment_id", "role", "section_path", "source_text", "source_locator", "table_context")
            if key in row
        }
        if len(row.get("source_spans", [])) > 1:
            item["source_spans"] = row["source_spans"]
        if details:
            item.update({k:row[k] for k in ("masked_text", "protected_tokens", "must_preserve") if k in row})
        item["source_sentence_count"] = len(sentence_spans(row["source_text"]))
        if glos:
            for term in _matching_terms(row["source_text"], glos):
                matched_terms[term["source"]] = term
        rows.append(item)
    return {
        "total_all_segments": len(segments),
        "total_translatable": len(pool),
        "start": start,
        "returned": len(rows),
        "estimated_tokens_including_draft": cost,
        "over_budget_single_segment": len(rows) == 1 and cost > budget,
        "terms_in_batch": list(matched_terms.values()),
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
    parser.add_argument("--count", type=int, help="Optional maximum segment count for a manual window")
    parser.add_argument("--budget", type=int, default=DEFAULT_BUDGET, help="Estimated source plus draft tokens per window")
    parser.add_argument("--details", action="store_true", help="Also print masked source, token mappings and fact annotations")
    parser.add_argument("--section", help="Read a named or numbered section of the prepared scope")
    parser.add_argument("--plan", action="store_true", help="Show all default-budget windows with stable first/last IDs")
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
    segments = index["segments"]
    if args.section:
        requested = normal(re.sub(r"^section\s+", "", args.section, flags=re.I))
        segments = [row for row in segments if requested == row.get("role") or
                    any(requested in _section_names(part) for part in row.get("section_path", []))]
        if not segments:
            parser.error(f"Section {args.section!r} is absent from the prepared scope")
    if args.plan:
        print(json.dumps(batch_plan(segments, args.budget), ensure_ascii=False))
        return 0
    glos_entries = []
    if glos_path.is_file():
        glos_entries = json.loads(glos_path.read_text(encoding="utf-8-sig")).get("entries", [])
    res = read_batch(
        segments, args.start, args.count,
        include_verbatim=args.include_verbatim, glossary_entries=glos_entries, budget=args.budget, details=args.details,
    )
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
