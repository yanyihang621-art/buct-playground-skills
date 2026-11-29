#!/usr/bin/env python3
"""Prepare translation segments, glossary, case_brief.md, answer_template.json, and early checkpoint."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from build_translation_result import run_translation_pipeline
from material_sources import read_case
from output_contract import (
    build_skeleton,
    contract_specs,
    format_contract_tree,
    is_closed_contract,
    required_contract_fields,
)
from pdf_utils import write_json_atomic, write_text_lf
from read_batch import batch_plan

_SKIP_BRIEF_KEYS = {
    "case_id", "output_contract", "expected_output", "schema",
    "target_file", "target_files", "source_file", "source_files",
    "pdf_path", "document_path", "source_path", "manuscript_path", "paper_path",
    "input_files", "files", "materials", "inputs",
    "source_text", "original_text", "passages", "paragraphs", "manuscript_text", "full_text",
}


def _build_case_brief(
    case_id: str,
    case_data: Dict[str, Any],
    task_md_path: Optional[Path],
    contract: Any,
    segments_data: Dict[str, Any],
    glossary_data: Dict[str, Any],
    papers: List[Dict[str, Any]],
) -> str:
    lines: List[str] = [f"# Translation Case Brief — {case_id}", ""]

    lines.append("## 1. Task Instructions & Case Fields (Untruncated)")
    for k, v in case_data.items():
        if k in _SKIP_BRIEF_KEYS:
            continue
        if isinstance(v, str) and v.strip():
            lines.append(f"### `{k}`")
            lines.append(v.strip())
            lines.append("")
        elif isinstance(v, (list, dict)) and v:
            lines.append(f"### `{k}`")
            lines.append("```json")
            lines.append(json.dumps(v, ensure_ascii=False, indent=2))
            lines.append("```")
            lines.append("")

    if task_md_path and task_md_path.is_file():
        txt = task_md_path.read_text(encoding="utf-8-sig", errors="replace").strip()
        if txt:
            lines.append("### `task.md`")
            lines.append(txt)
            lines.append("")

    req_fields = sorted(required_contract_fields(contract))
    all_fields = list(contract_specs(contract).keys())
    lines.append("## 2. Output Contract")
    lines.append(f"- Mode: `{'CLOSED' if is_closed_contract(contract) else 'OPEN'}`")
    lines.append(f"- Required fields: `{req_fields}`")
    lines.append(f"- All declared fields: `{all_fields}`")
    lines.append("```text")
    lines.append(format_contract_tree(contract, max_len=24000))
    lines.append("```")
    lines.append("")

    segs = segments_data.get("segments", [])
    translatable = [s for s in segs if not s.get("auto_verbatim")]
    verbatim_cnt = len(segs) - len(translatable)
    batches = batch_plan(segs)

    lines.append(f"## 3. Source Papers & Segment Plan")
    for p in papers:
        lines.append(f"- `{p.get('paper_id')}`: {p.get('title') or p.get('source_file')} | format={p.get('format')} | status={p.get('status')}")
    lines.append(
        f"- Total segments: `{len(segs)}` | Translatable: `{len(translatable)}` | Planned windows: `{len(batches)}` | Auto-verbatim: `{verbatim_cnt}`"
    )
    if segments_data.get("translation_scope"):
        lines.append(f"- Applied scope: `{json.dumps(segments_data['translation_scope'], ensure_ascii=False)}`")
    if segments_data.get("scope_resolution"):
        lines.append(f"- Scope decision: `{segments_data['scope_resolution']}`.")
    if segments_data.get("out_of_scope_warnings"):
        lines.append("- Original extraction notices outside the selected pages: "
                     + json.dumps(segments_data["out_of_scope_warnings"], ensure_ascii=False))
    if batches:
        lines.append("- Window starts (zero-based queue offsets): " + ", ".join(str(b["start"]) for b in batches))
    if segments_data.get("uncertainties"):
        lines.append("- Uncertainties:")
        for u in segments_data["uncertainties"]:
            lines.append(f"  - `[{u.get('code')}]` {u.get('message') or u.get('detail') or u}")
    lines.append("")

    lines.append("## 4. Glossary & Candidate Terms")
    entries = glossary_data.get("entries", [])
    if entries:
        lines.append("| Source Term | Locked Target | Status |")
        lines.append("|---|---|---|")
        for e in entries[:40]:
            lines.append(f"| {e['source_term']} | {e['target_zh']} | `{e['status']}` |")
    cands = glossary_data.get("candidate_terms", [])
    if cands:
        lines.append("")
        lines.append("Candidate domain terms discovered in paper (add chosen Chinese equivalents to `glossary_additions`):")
        for c in cands[:25]:
            lines.append(f"- `{c['source_term']}` ({c['acronym']}, p.{c['page']})")
    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def run_prepare(
    input_dir: Path,
    case_path: Path,
    work_dir: Path,
    out_dir: Path,
    ocr_mode: str = "auto",
) -> Dict[str, Any]:
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    case_arg = case_path if case_path.is_file() else None
    case_data = read_case(input_dir, case_arg)
    case_id = str(case_data.get("case_id") or "unknown_case")
    contract = case_data.get("output_contract")

    existed_before = (out_dir / "result.json").exists()
    if existed_before:
        try:
            previous = json.loads((out_dir / "result.json").read_text(encoding="utf-8-sig"))
            existed_before = isinstance(previous, dict) and previous.get("case_id", case_id) == case_id
        except (ValueError, OSError):
            existed_before = False
    if not existed_before:
        # Write immediate early checkpoint
        early = build_skeleton(contract, case_id, status_intent="partial")
        if not is_closed_contract(contract):
            early["parse_status"] = "pending"
            early["case_status"] = "incomplete"
            early["status_reason"] = "initial translation preparation running"
        write_json_atomic(out_dir / "result.json", early)

    prep = run_translation_pipeline(
        input_dir,
        work_dir,
        result_path=out_dir / "result.json",
        case_path=case_arg,
        ocr_mode=ocr_mode,
        prepare_only=True,
        force_publish=not existed_before,
    )

    segs_data = json.loads(Path(prep["segments_path"]).read_text(encoding="utf-8-sig"))
    glos_data = json.loads(Path(prep["glossary_path"]).read_text(encoding="utf-8-sig"))

    task_md = (case_path.parent / "task.md") if case_path.is_file() else (input_dir / "task.md")
    if not task_md.is_file() and (input_dir / "task.md").is_file():
        task_md = input_dir / "task.md"

    brief_text = _build_case_brief(
        case_id, case_data, task_md, contract, segs_data, glos_data, prep.get("papers", [])
    )
    brief_path = work_dir / "case_brief.md"
    write_text_lf(brief_path, brief_text)

    drafts_dir = work_dir / "drafts"
    drafts_dir.mkdir(parents=True, exist_ok=True)
    template = {
        "glossary_additions": {},
        "segments": [
            {"segment_id": s["segment_id"], "target_text": "", "rationale": ""}
            for s in segs_data.get("segments", []) if not s.get("auto_verbatim")
        ][:3],
        "contract_values": {},
    }
    write_json_atomic(work_dir / "answer_template.json", template)

    translatable_cnt = prep.get("translatable_count", 0)
    batches = batch_plan(segs_data["segments"])
    write_json_atomic(work_dir / "batches.json", batches)
    summary = [
        f"CASE_ID: {case_id} | DOC_STATUS: {prep['status']} | TOTAL_SEGMENTS: {prep['segment_count']} | TRANSLATABLE: {translatable_cnt} ({len(batches)} windows; {work_dir / 'batches.json'})",
        f"CASE_BRIEF: {brief_path} (READ THIS IN FULL)",
        f"SEGMENTS_INDEX: {prep['segments_path']}",
        f"GLOSSARY: {prep['glossary_path']} ({glos_data.get('entry_count', 0)} entries, {len(glos_data.get('candidate_terms', []))} candidates)",
        "--- CONTRACT SUMMARY ---",
        format_contract_tree(contract, max_len=4000),
        "--- NEXT ---",
        f"1. Read {brief_path} for full instructions, contract, scope, and candidate terms.",
        f"2. Start with python3 -B {SCRIPT_DIR / 'read_batch.py'} --work {work_dir} --start 0 and follow next_start until null.",
        f"3. Save authored rows to {work_dir / 'drafts.json'} (or {drafts_dir}/*.json), then run finalize.py --work {work_dir} --out {out_dir}.",
    ]
    print("\n".join(summary))
    return prep


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare translation segments, case_brief.md, glossary, and early checkpoint.")
    parser.add_argument("--input", default="/input", help="Input directory or file (default /input)")
    parser.add_argument("--case", default="/input/case.json", help="Case JSON path (default /input/case.json)")
    parser.add_argument("--work", default="/app/work/r03", help="Work directory (default /app/work/r03)")
    parser.add_argument("--out", default="/app/output", help="Output directory (default /app/output)")
    parser.add_argument("--ocr", choices=("auto", "always", "off"), default="auto")
    args = parser.parse_args()

    prep = run_prepare(Path(args.input), Path(args.case), Path(args.work), Path(args.out), ocr_mode=args.ocr)
    return 0 if prep["segment_count"] >= 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
