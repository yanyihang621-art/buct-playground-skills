#!/usr/bin/env python3
"""Prepare Writing 02 review workspace: column-aware ingestion, terminology audit, case_brief.md, and early skeleton result.json."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from ingest_manuscript import load_materials
from output_contract import build_skeleton, format_contract_tree, is_closed_contract, pick_status_value
from segment_and_guard import render_indexed_markdown, segment_and_guard_manuscript
from terminology_audit import extract_manuscript_glossary, render_term_table_md
from text_utils import write_json_atomic, write_text_lf
from verify_polish import language_diagnostics

_SKIP_BRIEF_KEYS = {"case_id", "output_contract", "expected_output", "schema"}


def _detect_language(case_data: dict, text: str) -> str:
    for k in ("target_language", "output_language", "language", "lang"):
        val = case_data.get(k)
        if isinstance(val, str) and val.strip():
            return "zh" if val.strip().lower().startswith("zh") or "中文" in val else "en"
    zh = len(re.findall(r"[\u4e00-\u9fff]", text))
    en = len(re.findall(r"[A-Za-z]+", text))
    return "zh" if zh > en else "en"


def _detect_bilingual(case_data: dict, contract: Any, task_md_text: str) -> bool:
    blob = " ".join([
        str(case_data.get("instructions") or ""),
        str(case_data.get("requirements") or ""),
        str(case_data.get("bilingual_required") or ""),
        task_md_text[:1500],
    ]).casefold()
    if case_data.get("bilingual_required") is True:
        return True
    if re.search(r"bilingual|双语|中英对照|英汉对照|translate.*into|翻译为", blob):
        return True
    if isinstance(contract, dict):
        keys = {str(k).lower() for k in (contract.get("properties") or contract).keys()}
        if keys & {"bilingual", "bilingual_alignment", "bilingual_table", "translations"}:
            return True
    return False


def _build_case_brief(
    case_id: str,
    case_data: dict,
    task_md_path: Optional[Path],
    contract: Any,
    materials: dict,
    guarded: dict,
    glossary: dict,
    language_notes: list,
    register: str,
    language: str,
    bilingual: bool,
    work_dir: Path,
) -> str:
    lines: List[str] = [
        f"# Case Brief — {case_id}",
        f"- Detected Language: `{language}` | Register: `{register}` | Bilingual: `{bilingual}` | Format: `{materials.get('format')}`",
        f"- Spans: {guarded.get('sentence_count', 0)} total ({sum(s['role'] == 'prose' for s in guarded.get('sentences', []))} editable prose)",
        "",
        "## 1. Task Instructions & Case Fields (Untruncated)",
    ]
    for k, v in case_data.items():
        if k in _SKIP_BRIEF_KEYS:
            continue
        if isinstance(v, str) and v.strip():
            lines.extend([f"### `{k}`", v.strip(), ""])
        elif isinstance(v, (list, dict)) and v:
            lines.extend([f"### `{k}`", "```json", json.dumps(v, ensure_ascii=False, indent=2), "```", ""])

    if task_md_path and task_md_path.is_file():
        txt = task_md_path.read_text(encoding="utf-8-sig", errors="replace").strip()
        if txt:
            lines.extend(["### `task.md`", txt, ""])

    lines.extend([
        "## 2. Output Contract",
        "```text",
        format_contract_tree(contract, max_len=24000),
        "```",
        "",
        "## 3. Selected Manuscript & Reference Materials",
        f"- Selected draft source(s): `{materials.get('sources')}`",
        f"- Indexed manuscript for reading: `{work_dir / 'manuscript_indexed.md'}`",
        f"- Plain extracted text: `{work_dir / 'manuscript.txt'}`",
        "",
    ])
    if materials.get("context"):
        lines.append("### Reference / Context Sources")
        for c in materials["context"]:
            lines.append(f"- `{c['source']}` ({len(c['text'])} chars)")
        lines.append("")

    if materials.get("warnings"):
        lines.append("### Material Ingestion Notes")
        for w in materials["warnings"]:
            lines.append(f"- `[{w.get('code')}]` {w.get('message', json.dumps(w, ensure_ascii=False))}")
        lines.append("")

    lines.append(render_term_table_md(glossary))

    if language_notes:
        lines.extend(["", f"## 4. Advisory Surface Diagnostics ({len(language_notes)})"])
        for note in language_notes[:30]:
            lines.append(f"- `{note['sent_id']}` [{note['code']}]: `{note['excerpt']}` — {note['message']}")
        if len(language_notes) > 30:
            lines.append(f"- *({len(language_notes) - 30} more in `diagnostics.json`)*")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def run_prepare(
    input_dir: Path,
    case_path: Path,
    work_dir: Path,
    out_dir: Path,
    *,
    sources: Optional[List[str]] = None,
    register: Optional[str] = None,
    ocr_mode: str = "auto",
) -> Dict[str, Any]:
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    case_data: Dict[str, Any] = {}
    if case_path.is_file():
        case_data = json.loads(case_path.read_text(encoding="utf-8-sig"))
        if not isinstance(case_data, dict):
            raise ValueError("case.json must contain a JSON object")

    case_id = str(case_data.get("case_id") or "local_polish_case")
    contract = case_data.get("output_contract")
    reg = str(register or case_data.get("register") or case_data.get("genre") or "journal_article")

    materials = load_materials(
        input_dir,
        case_data,
        sources,
        parse_work_dir=work_dir / "parsed",
        ocr_mode=ocr_mode,
    )
    text = materials.get("text", "")
    has_blocking_err = any(w.get("blocking") for w in materials.get("warnings", []))
    unreadable = (not text.strip()) or has_blocking_err

    task_md = (case_path.parent / "task.md") if case_path.is_file() else (input_dir / "task.md")
    if not task_md.is_file() and (input_dir / "task.md").is_file():
        task_md = input_dir / "task.md"
    task_md_text = task_md.read_text(encoding="utf-8-sig", errors="replace") if task_md.is_file() else ""

    glossary = extract_manuscript_glossary(
        text,
        custom_glossary=materials.get("glossary"),
        glossary_conflicts_check=materials.get("glossary_overrides"),
    )
    guarded = segment_and_guard_manuscript(text, is_latex=materials.get("is_latex", False))
    language_notes = []
    line_map = materials.get("line_map", [])
    for s in guarded["sentences"]:
        idx = s["line"] - 1
        loc = line_map[idx] if 0 <= idx < len(line_map) else {"location": f"line {s['line']}"}
        s["source_location"] = loc
        if loc.get("is_heading") and s["role"] == "prose":
            s["role"] = "heading"
        if s["role"] == "prose":
            language_notes.extend(
                {"sent_id": s["sent_id"], "source_location": s["source_location"], **note}
                for note in language_diagnostics(s["source_text"])
            )

    packet = "".join(
        json.dumps([s["sent_id"], s["role"], s["source_location"], s["source_text"]],
                   ensure_ascii=False, separators=(",", ":")) + "\n"
        for s in guarded["sentences"]
    )
    brief_blob = json.dumps([reg, case_data, materials.get("context"), glossary], ensure_ascii=False, sort_keys=True)
    guarded["source_sha256"] = hashlib.sha256((brief_blob + "\n" + packet).encode("utf-8")).hexdigest()

    language = _detect_language(case_data, text)
    bilingual = _detect_bilingual(case_data, contract, task_md_text)

    write_text_lf(work_dir / "manuscript.txt", text)
    write_text_lf(work_dir / "manuscript_indexed.md", render_indexed_markdown(guarded, line_map))
    write_text_lf(work_dir / "review_packet.jsonl", packet)
    write_json_atomic(work_dir / "materials.json", materials)
    write_json_atomic(work_dir / "glossary.json", glossary)
    write_json_atomic(work_dir / "guarded_sentences.json", guarded)
    write_json_atomic(work_dir / "diagnostics.json", language_notes)

    meta_payload = {
        "case_id": case_id,
        "case_path": str(case_path),
        "input_dir": str(input_dir),
        "work_dir": str(work_dir),
        "out_dir": str(out_dir),
        "register": reg,
        "language": language,
        "bilingual_required": bilingual,
        "sources": materials.get("sources", []),
        "format": materials.get("format", "md"),
        "is_latex": materials.get("is_latex", False),
        "source_sha256": guarded["source_sha256"],
        "sentence_count": guarded["sentence_count"],
        "prose_count": sum(s["role"] == "prose" for s in guarded["sentences"]),
        "unreadable": unreadable,
    }
    write_json_atomic(work_dir / "meta.json", meta_payload)

    # Immediately write contract-compliant early skeleton /app/output/result.json
    skeleton = build_skeleton(contract, case_id, status_intent="unable" if unreadable else "partial")
    if not is_closed_contract(contract):
        skeleton["status_reason"] = (
            "input manuscript missing or unreadable" if unreadable else "skeleton written by prepare; editing pending"
        )
    write_json_atomic(out_dir / "result.json", skeleton)

    answer_template = {
        "fields": build_skeleton(contract, case_id, status_intent="success"),
        "status": pick_status_value(contract, "unable" if unreadable else "success"),
        "uncertainties": [],
    }
    write_json_atomic(work_dir / "answer_template.json", answer_template)

    edits_template = {
        "case_id": case_id,
        "register": reg,
        "bilingual_required": bilingual,
        "sentences": [
            {
                "sent_id": s["sent_id"],
                "source_text": s["source_text"],
                "polished_text": s["source_text"],
                "edit_type": "grammar|style|terminology|concision|register",
                "rationale": "Describe the specific phrase/grammar/meaning improvement.",
            }
            for s in guarded["sentences"] if s["role"] == "prose"
        ][:3],
        "uncertainties": [],
    }
    write_json_atomic(work_dir / "edits_template.json", edits_template)

    brief = _build_case_brief(
        case_id, case_data, task_md, contract, materials, guarded,
        glossary, language_notes, reg, language, bilingual, work_dir,
    )
    brief_path = work_dir / "case_brief.md"
    write_text_lf(brief_path, brief)

    summary_lines = [
        f"CASE_ID: {case_id} | lang={language} | register={reg} | bilingual={bilingual} | format={meta_payload['format']}",
        f"SPANS: {meta_payload['sentence_count']} total, {meta_payload['prose_count']} prose | diagnostics={len(language_notes)} | drift={len(glossary.get('drift_findings', []))} | acronym_audit={len(glossary.get('acronym_findings', []))}",
        f"CASE_BRIEF: {brief_path}",
        f"INDEXED_MANUSCRIPT: {work_dir / 'manuscript_indexed.md'}",
        f"ANSWER_TEMPLATE: {work_dir / 'answer_template.json'}",
        "--- CONTRACT SUMMARY ---",
        format_contract_tree(contract, max_len=4000),
        "--- NEXT ---",
        f"1. Read {brief_path} and {work_dir / 'manuscript_indexed.md'}.",
        f"2. Write sparse edits to {work_dir / 'edits.json'} (only changed/bilingual/uncertain rows needed; unmentioned prose stays unchanged) OR write full {work_dir / 'polished_draft.md'}.",
        f"3. Run finalize.py --case {case_path} --work {work_dir} --out {out_dir}.",
    ]
    out_txt = "\n".join(summary_lines)
    if len(out_txt) > 12000:
        out_txt = out_txt[:11950] + f"\n...(truncated; read {brief_path})"
    print(out_txt)
    return meta_payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare Writing 02 workspace, indexed manuscript, terminology audit, and skeleton result.json.")
    parser.add_argument("--input", "--input-dir", dest="input_dir", default="/input")
    parser.add_argument("--case", default="/input/case.json")
    parser.add_argument("--work", "--work-dir", dest="work_dir", default="/app/work/w02")
    parser.add_argument("--out", "--output-dir", dest="out_dir", default="/app/output")
    parser.add_argument("--source", action="append", dest="sources", help="Select specific manuscript path relative to input dir.")
    parser.add_argument("--register", default=None)
    parser.add_argument("--ocr", choices=("auto", "always", "off"), default="auto")
    args = parser.parse_args()

    run_prepare(
        Path(args.input_dir),
        Path(args.case),
        Path(args.work_dir),
        Path(args.out_dir),
        sources=args.sources,
        register=args.register,
        ocr_mode=args.ocr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
