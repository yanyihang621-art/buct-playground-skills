#!/usr/bin/env python3
"""Assemble translated drafts, run 8-check QA verification, and publish compact result.json."""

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
from pdf_utils import write_json_atomic


def _normalize_draft_obj(raw: object) -> dict:
    if not isinstance(raw, dict):
        return {"segments": [], "glossary_additions": {}, "contract_values": {}}
    out = {
        "segments": list(raw.get("segments", [])) if isinstance(raw.get("segments"), list) else [],
        "glossary_additions": dict(raw.get("glossary_additions", {})) if isinstance(raw.get("glossary_additions"), dict) else {},
        "contract_values": dict(raw.get("contract_values", {})) if isinstance(raw.get("contract_values"), dict) else {},
    }
    if isinstance(raw.get("fields"), dict):
        out["contract_values"].update(raw["fields"])
    return out


def _resolve_translations_source(work_dir: Path, explicit: Optional[Path]) -> Optional[Path]:
    tx_src: Optional[Path] = explicit
    if tx_src is None:
        drafts_dir = work_dir / "drafts"
        if drafts_dir.is_dir() and any(drafts_dir.glob("*.json")):
            tx_src = drafts_dir
        else:
            for name in ("translations.json", "translation.json", "answer.json"):
                cand = work_dir / name
                if cand.is_file():
                    tx_src = cand
                    break

    answer_path = work_dir / "answer.json"
    if tx_src is not None and answer_path.is_file():
        try:
            same = tx_src.resolve() == answer_path.resolve()
        except OSError:
            same = str(tx_src) == str(answer_path)
        if not same:
            base = _normalize_draft_obj(read_draft(tx_src))
            extra = _normalize_draft_obj(read_draft(answer_path))
            base["segments"].extend(extra["segments"])
            base["glossary_additions"].update(extra["glossary_additions"])
            base["contract_values"].update(extra["contract_values"])
            merged_path = work_dir / "_combined_draft.json"
            write_json_atomic(merged_path, base)
            return merged_path
    return tx_src


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify authored translations & publish bilingual deliverables and result.json.")
    parser.add_argument("--input", default="/input", help="Input directory or file (default /input)")
    parser.add_argument("--case", default="/input/case.json", help="Case JSON path (default /input/case.json)")
    parser.add_argument("--work", default="/app/work/r03", help="Work directory from prepare.py (default /app/work/r03)")
    parser.add_argument("--out", default="/app/output", help="Output directory (default /app/output)")
    parser.add_argument("--translations-json", default=None, help="Draft JSON file or directory (default: work/drafts or work/translations.json)")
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
