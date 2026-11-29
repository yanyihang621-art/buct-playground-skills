#!/usr/bin/env python3
"""Backward-compatible wrapper combining prepare.py and finalize.py for Writing 04."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from finalize import run_finalize
from prepare import run_prepare


def run_reference_pipeline(
    input_dir,
    work_dir,
    output_dir,
    *,
    case_path=None,
    style=None,
    verify_doi_online=False,
    review=None,
    want_docx=False,
    draft_only=False,
    allow_partial_sync=True,
):
    in_p = Path(input_dir)
    wk_p = Path(work_dir)
    out_p = Path(output_dir)
    c_p = Path(case_path) if case_path else (in_p / "case.json")
    run_prepare(in_p, c_p, wk_p, out_p, style_override=style, ocr_mode="off")
    return run_finalize(
        input_dir=in_p,
        case_path=c_p,
        work_dir=wk_p,
        out_dir=out_p,
        style_override=style,
        want_docx=want_docx,
        verify_doi_online=verify_doi_online,
        draft_only=draft_only,
        review_data=review or {},
        allow_partial_sync=allow_partial_sync,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", default="/input")
    parser.add_argument("--work-dir", default="/app/work/w04")
    parser.add_argument("--output-dir", default="/app/output")
    parser.add_argument("--case", default=None)
    parser.add_argument("--style", default=None)
    parser.add_argument("--review", type=Path, default=None)
    parser.add_argument("--docx", action="store_true")
    parser.add_argument("--draft", action="store_true")
    parser.add_argument("--verify-doi-online", action="store_true")
    args = parser.parse_args()
    review = json.loads(args.review.read_text(encoding="utf-8-sig")) if args.review else {}
    res = run_reference_pipeline(
        args.input_dir,
        args.work_dir,
        args.output_dir,
        case_path=args.case,
        style=args.style,
        review=review,
        want_docx=args.docx,
        verify_doi_online=args.verify_doi_online,
        draft_only=args.draft,
    )
    dr = res["delivery_record"]
    print(json.dumps({
        "case_id": dr["case_id"],
        "status": res["result"].get("status"),
        "summary": dr["summary"],
        "must_fix_count": len(res["must_fix"]),
    }, ensure_ascii=False))
    return 1 if dr["case_status"] == "blocked" else 0


if __name__ == "__main__":
    raise SystemExit(main())
