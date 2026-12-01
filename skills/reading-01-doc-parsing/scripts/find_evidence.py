#!/usr/bin/env python3
"""Locate literal text in parsed PDF blocks and return page and line anchors."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import unicodedata


PRINT_LIGATURES = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st"})


def find_quotes(document, quote, first_page=1, last_page=None, limit=25, text_layer="active", match_mode="literal"):
    """Search parsed page blocks for literal or typographically normalized excerpts."""
    def normalize_for_search(raw_value):
        if match_mode == "typography":
            # Fold print ligatures and canonical accents only in typography mode so literal mode stays exact.
            raw_value = unicodedata.normalize("NFC", raw_value).translate(PRINT_LIGATURES)
        return " ".join(raw_value.split())

    normalized_query = " ".join(quote.split())
    if not normalized_query:
        raise ValueError("quote must contain text")
    query_pattern = re.compile(re.escape(normalize_for_search(normalized_query)), re.IGNORECASE)
    matched_anchors = []
    total_matches = 0
    for page_record in document["pages"]:
        page_num = page_record["page"]
        if page_num < first_page or (last_page is not None and page_num > last_page):
            continue
        active_blocks = page_record["blocks"]
        preserved_blocks = page_record.get("original_text_blocks_preserved")
        original_blocks = preserved_blocks if preserved_blocks is not None else active_blocks
        if text_layer == "original":
            selected_blocks = [
                ("original", block_item)
                for block_item in original_blocks
                if block_item.get("source") != "tesseract_ocr"
            ]
        else:
            selected_blocks = [
                ("ocr" if block_item.get("source") == "tesseract_ocr" else "original", block_item)
                for block_item in active_blocks
            ]
            if text_layer == "both":
                active_ids = {block_item["id"] for block_item in active_blocks}
                selected_blocks.extend(
                    ("original", block_item)
                    for block_item in original_blocks
                    if block_item["id"] not in active_ids
                )
        for layer_name, block_item in selected_blocks:
            if block_item["type"] != "text":
                continue
            line_texts, line_spans = [], []
            char_cursor = 0
            for line_entry in block_item["lines"]:
                line_text = normalize_for_search(line_entry["text"])
                if not line_text:
                    continue
                line_texts.append(line_text)
                line_spans.append((char_cursor, char_cursor + len(line_text), line_entry))
                char_cursor += len(line_text) + 1
            for match_obj in query_pattern.finditer(" ".join(line_texts)):
                total_matches += 1
                if len(matched_anchors) >= limit:
                    continue
                overlapping_lines = [
                    line_entry
                    for span_start, span_end, line_entry in line_spans
                    if span_start < match_obj.end() and span_end > match_obj.start()
                ]
                matched_anchors.append({
                    "pdf_page": page_num,
                    "block_id": block_item["id"],
                    "role": block_item.get("role"),
                    "source": block_item.get("source"),
                    "text_layer": layer_name,
                    "quote": match_obj.group(),
                    "lines": [
                        {"line_id": line_entry["id"], "bbox": line_entry["bbox"], "text": line_entry["text"]}
                        for line_entry in overlapping_lines
                    ],
                })
    return {
        "source_sha256": document["source"]["sha256"],
        "query": normalized_query,
        "text_layer": text_layer,
        "match_mode": match_mode,
        "match_count": total_matches,
        "truncated": total_matches > len(matched_anchors),
        "matches": matched_anchors,
    }


def main():
    arg_parser = argparse.ArgumentParser(description=__doc__)
    arg_parser.add_argument("--document", required=True, type=Path, help="parse_pdf.py document.json")
    arg_parser.add_argument("--quote", required=True, help="Literal text. Matching ignores case and whitespace")
    arg_parser.add_argument("--first-page", type=int, default=1)
    arg_parser.add_argument("--last-page", type=int)
    arg_parser.add_argument("--limit", type=int, default=25, help="Maximum anchors to emit")
    arg_parser.add_argument(
        "--match-mode",
        choices=("literal", "typography"),
        default="literal",
        help="Typography mode also matches print ligatures and canonically equivalent accents",
    )
    arg_parser.add_argument("--text-layer", choices=("active", "original", "both"), default="active")
    arg_parser.add_argument("--source-pdf", type=Path, help="Verify the indexed PDF fingerprint against this original file")
    parsed_args = arg_parser.parse_args()
    if parsed_args.first_page < 1 or (parsed_args.last_page is not None and parsed_args.last_page < parsed_args.first_page) or parsed_args.limit < 1:
        arg_parser.error("require positive limit and a valid one-based page range")
    try:
        document = json.loads(parsed_args.document.read_text(encoding="utf-8-sig"))
        if parsed_args.source_pdf:
            file_hash = hashlib.sha256()
            with parsed_args.source_pdf.open("rb") as pdf_stream:
                for chunk in iter(lambda: pdf_stream.read(1024 * 1024), b""):
                    file_hash.update(chunk)
            if file_hash.hexdigest() != document["source"]["sha256"]:
                raise ValueError("source PDF SHA-256 differs from the document index")
        query_result = find_quotes(
            document=document,
            quote=parsed_args.quote,
            first_page=parsed_args.first_page,
            last_page=parsed_args.last_page,
            limit=parsed_args.limit,
            text_layer=parsed_args.text_layer,
            match_mode=parsed_args.match_mode,
        )
        query_result["source_pdf_verified"] = bool(parsed_args.source_pdf)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"Cannot locate evidence: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(query_result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
