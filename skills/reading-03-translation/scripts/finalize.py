#!/usr/bin/env python3
"""Assemble authored drafts, verify the translation and publish the case products."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from build_translation_result import read_draft, run_translation_pipeline


def _resolve_translations_source(work_dir: Path, explicit: Optional[Path]) -> Path | dict | None:
    if explicit is not None:
        return explicit
    primary = work_dir / "drafts.json"
    if primary.is_file():
        return primary
    parts = work_dir / "drafts"
    legacy = next((work_dir / name for name in ("translations.json", "translation.json")
                   if (work_dir / name).is_file()), None)
    if parts.is_dir() and any(parts.glob("*.json")):
        legacy = parts
    answer = work_dir / "answer.json"
    if not answer.is_file():
        return legacy
    if legacy is None:
        return answer
    # Older multi-file workflows kept case-specific fields in a separate answer file.
    merged = {"segments": [], "contract_values": {}, "glossary_additions": {}}
    for path in (legacy, answer):
        draft = read_draft(path)
        entries = draft.get("segments")
        if entries is None:
            entries = [{"segment_id": key, **(val if isinstance(val, dict) else {"target_text": val})}
                       for key, val in draft.items() if key not in ("contract_values", "glossary_additions", "fields")]
        merged["segments"].extend(entries)
        merged["glossary_additions"].update(draft.get("glossary_additions", {}))
        merged["contract_values"].update(draft.get("contract_values", {}))
        merged["contract_values"].update(draft.get("fields", {}))
    return merged


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify authored translations & publish bilingual deliverables and result.json.")
    parser.add_argument("--input", default="/input", help="Input directory or file (default /input)")
    parser.add_argument("--case", default="/input/case.json", help="Case JSON path (default /input/case.json)")
    parser.add_argument("--work", default="/app/work/r03", help="Work directory from prepare.py (default /app/work/r03)")
    parser.add_argument("--out", default="/app/output", help="Output directory (default /app/output)")
    parser.add_argument("--translations-json", default=None, help="Draft JSON file or directory (default: work/drafts.json, then draft batches or legacy filenames)")
    parser.add_argument("--ocr", choices=("auto", "always", "off"), default="auto")
    parser.add_argument("--strict", action="store_true", help="Exit with code 1 if verification fails")
    args = parser.parse_args()

    work_dir = Path(args.work)
    out_dir = Path(args.out)
    case_path = Path(args.case)
    tx_src = _resolve_translations_source(work_dir, Path(args.translations_json) if args.translations_json else None)

    out = run_translation_pipeline(
        Path(args.input),
        work_dir,
        result_path=out_dir / "result.json",
        case_path=case_path if case_path.is_file() else None,
        translations_json=tx_src,
        ocr_mode=args.ocr,
        prepare_only=False,
    )
    result = out["result"]
    qa = out["qa_report"]
    must_fix = qa.get("must_fix", qa.get("violations", []))
    warnings = qa.get("warnings", [])
    summary = {
        "case_id": result.get("case_id"),
        "status": result.get("status"),
        "parse_status": result.get("parse_status"),
        "case_status": result.get("case_status"),
        "passed": result["verification"]["passed"],
        "checks": qa.get("checks", {}),
        "must_fix_count": len(must_fix),
        "must_fix": must_fix[:10],
        "warnings_count": len(warnings),
        "warnings": warnings[:10],
        "result_path": str(out_dir / "result.json"),
        "result_bytes": (out_dir / "result.json").stat().st_size,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.strict and not result["verification"]["passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
