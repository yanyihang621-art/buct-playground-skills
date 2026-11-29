#!/usr/bin/env python3
"""Prepare Writing 04 workspace: ingest materials, dedup, dry-sync, case_brief.md, and early checkpoint result.json."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from claim_coverage import analyze_claim_coverage
from dedup_references import deduplicate_library
from ingest_materials import detect_target_style, ingest_materials
from io_utils import write_json_atomic, write_text_lf
from output_contract import build_skeleton, format_contract_tree, is_closed_contract, pick_status_value
from parse_bib_sources import make_raw_library
from sync_manuscript_citations import build_block_manifest, sync_manuscript
from tex_project import prepare_tex_project, readable_tex
from word_citations import embedded_word_records, prepare_word

_SKIP_BRIEF_KEYS = {"case_id", "output_contract", "expected_output", "schema"}


def _declared_numbers(canonical: dict) -> dict[str, str]:
    embedded: dict[str, set[str]] = {}
    exported: dict[str, set[str]] = {}
    for rec in canonical.get("records", []):
        for origin in rec.get("source_provenance", []):
            num = origin.get("original_number")
            if num is not None:
                bucket = embedded if origin.get("section") == "manuscript_bibliography" else exported
                bucket.setdefault(str(num), set()).add(rec["cite_key"])
    merged = {**exported, **embedded}
    return {k: next(iter(v)) for k, v in merged.items() if len(v) == 1}


def _export_evidence_readers(passages: list[dict], work_dir: Path) -> list[dict]:
    by_file: dict[str, list[dict]] = {}
    for p in passages:
        by_file.setdefault(p["source_file"], []).append(p)
    reader_dir = work_dir / "evidence_reader"
    reader_dir.mkdir(parents=True, exist_ok=True)
    files_meta: list[dict] = []
    for idx, (src, rows) in enumerate(sorted(by_file.items()), 1):
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", Path(src).stem)[:40]
        fname = f"ev_{idx:02d}_{safe}.md"
        lines = [f"# Supporting Material: {src}", ""]
        cur_page = None
        for r in rows:
            pg = r.get("page")
            if pg is not None and pg != cur_page:
                cur_page = pg
                lines.extend([f"## Page {pg}", ""])
            anc = r.get("anchor") or (f"p{pg}" if pg is not None else f"l{r.get('line', r.get('paragraph', '?'))}")
            lines.extend([f"[{anc}] {r['text']}", ""])
        write_text_lf(reader_dir / fname, "\n".join(lines).rstrip() + "\n")
        files_meta.append({"source_file": src, "reader": f"evidence_reader/{fname}", "passages": len(rows)})
    return files_meta


def _build_library_summary(canonical: dict, dedup: dict) -> str:
    lines = [
        f"# Canonical Reference Library ({canonical.get('record_count', 0)} records, {dedup.get('merged_duplicate_count', 0)} duplicates merged)",
        "",
        "| cite_key | Authors | Year | Title | Venue | DOI / arXiv | Aliases | Missing |",
        "|---|---|---:|---|---|---|---|---|",
    ]
    for r in canonical.get("records", []):
        auths = ", ".join((r.get("authors") or [])[:3]) + (" et al." if len(r.get("authors") or []) > 3 else "")
        ident = r.get("doi") or (f"arXiv:{r['arxiv_id']}" if r.get("arxiv_id") else r.get("url") or "")
        aliases = ", ".join(a for a in r.get("aliases", []) if a != r["cite_key"])
        missing = ", ".join(r.get("missing_fields", []))
        lines.append(
            f"| `@{r['cite_key']}` | {auths.replace('|', ' ')} | {r.get('year') or ''} | "
            f"{str(r.get('title') or '').replace('|', ' ')[:65]} | {str(r.get('venue') or '').replace('|', ' ')[:30]} | "
            f"`{ident}` | `{aliases}` | `{missing}` |"
        )
    lines.append("")
    if dedup.get("merged_groups"):
        lines.append("## Merged Duplicates")
        for g in dedup["merged_groups"]:
            rules = ", ".join(f"{m['merged_raw_key']}->{g['canonical_key']} ({m['rule']})" for m in g.get("merges", []))
            lines.append(f"- `{g['canonical_key']}`: {rules}")
            if g.get("field_conflicts"):
                lines.append(f"  - Field conflicts: {json.dumps(g['field_conflicts'], ensure_ascii=False)}")
        lines.append("")
    if dedup.get("review_pairs"):
        lines.append("## Potential Duplicate / Conflict Pairs for Agent Review")
        for p in dedup["review_pairs"]:
            lines.append(f"- `{p.get('keys') or p.get('pair')}` [{p.get('rule')}]: {p.get('reason')}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _build_case_brief(
    case_id: str,
    case_data: dict,
    task_md_path: Optional[Path],
    contract: Any,
    style: str,
    materials: dict,
    canonical: dict,
    dedup: dict,
    cmap: dict,
    coverage: dict,
    ev_readers: list[dict],
    work_dir: Path,
) -> str:
    mode = "full_manuscript" if materials.get("manuscript_source") and (canonical.get("records") is not None) else "library_only"
    if coverage and not (coverage.get("summary") or {}).get("mode"):
        mode_lbl = mode if coverage.get("clauses") is not None and not (coverage.get("summary") or {}).get("library_only") else "library_only"
    else:
        mode_lbl = "library_only" if (coverage.get("summary") or {}).get("library_only") else "full_manuscript"
    lines: List[str] = [
        f"# Case Brief — {case_id}",
        f"- Mode: `{mode_lbl}` | Target Citation Style: `{style}` | Manuscript: `{materials.get('manuscript_source')}` (LaTeX: `{materials.get('is_latex')}`)",
        f"- Records: {dedup.get('raw_record_count', 0)} raw -> {canonical.get('record_count', 0)} canonical ({dedup.get('merged_duplicate_count', 0)} merged)",
        f"- Dry-Sync Citations: {cmap.get('cited_count', 0)} cited, {len(cmap.get('unresolved_keys', []))} unresolved markers",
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
        "## 3. Workspace Files & Material Inventory",
        f"- Editable Manuscript Draft: `{work_dir / 'manuscript_draft.md'}` (edit citations directly with `[@cite_key]` or `\\cite{{key}}`)",
        f"- Canonical Library Summary: `{work_dir / 'library_summary.md'}`",
        f"- Review Template: `{work_dir / 'review_template.json'}` (save reviewed decisions to `{work_dir / 'review.json'}`)",
        f"- Answer Template: `{work_dir / 'answer_template.json'}`",
        "",
    ])
    for item in materials.get("material_inventory", []):
        lines.append(f"- `{item['source_file']}` (`{item['role']}`, {item['bytes']} bytes)")
    for er in ev_readers:
        lines.append(f"- Reader: `{work_dir / er['reader']}` <- `{er['source_file']}` ({er['passages']} passages)")
    lines.append("")

    if cmap.get("unresolved_keys"):
        lines.append(f"## 4. Unresolved Citation Markers ({len(cmap['unresolved_keys'])})")
        for u in cmap["unresolved_keys"][:30]:
            lines.append(f"- Line {u.get('line')}: `{u.get('original_tag')}` ({u.get('reason')}) — {u.get('context', '')[:140]}")
        lines.append("")

    missing_claims = [c for c in coverage.get("clauses", []) if c.get("triage") == "inspect_missing_citation"]
    if missing_claims:
        lines.append(f"## 5. Uncited Claim Candidates ({len(missing_claims)})")
        for c in missing_claims[:25]:
            cands = ", ".join(f"@{sc['cite_key']}" for sc in c.get("source_candidates", [])[:3])
            lines.append(f"- `{c['id']}` (L{c['line']}): {c['quote'][:160]} -> candidates: [{cands}]")
        lines.append("")

    if materials.get("uncertainties"):
        lines.append("## 6. Ingestion Warnings & Gaps")
        for w in materials["uncertainties"]:
            lines.append(f"- `{w.get('code')}`: {json.dumps(w, ensure_ascii=False)}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def run_prepare(
    input_dir: Path,
    case_path: Path,
    work_dir: Path,
    out_dir: Path,
    *,
    manuscript_override: Optional[str] = None,
    bib_overrides: Optional[List[str]] = None,
    style_override: Optional[str] = None,
    ocr_mode: str = "auto",
) -> Dict[str, Any]:
    input_dir = input_dir.resolve()
    work_dir = work_dir.resolve()
    out_dir = out_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    case_data: Dict[str, Any] = {}
    if case_path.is_file():
        case_data = json.loads(case_path.read_text(encoding="utf-8-sig"))
        if not isinstance(case_data, dict):
            raise ValueError("case.json must contain a JSON object")
    case_id = str(case_data.get("case_id") or case_data.get("id") or "local_case")
    contract = case_data.get("output_contract")

    task_md = (case_path.parent / "task.md") if case_path.is_file() else (input_dir / "task.md")
    if not task_md.is_file() and (input_dir / "task.md").is_file():
        task_md = input_dir / "task.md"
    task_md_text = task_md.read_text(encoding="utf-8-sig", errors="replace") if task_md.is_file() else ""

    selected = dict(case_data)
    if manuscript_override:
        selected["manuscript_file"] = manuscript_override
    if bib_overrides:
        selected["bib_files"] = bib_overrides

    style = style_override or detect_target_style(selected, task_md_text)
    materials = ingest_materials(
        input_dir,
        selected,
        case_path=case_path if case_path.is_file() else None,
        parse_work_dir=work_dir / "parsed_pdfs",
        ocr_mode=ocr_mode,
    )
    raw = materials["raw_library"]
    src = materials["manuscript_path"]
    ms = materials["manuscript_text"]
    if not raw["records"] and src and src.suffix.lower() == ".docx" and ms.strip():
        embedded = embedded_word_records(src, materials["manuscript_source"])
        if embedded:
            raw = make_raw_library(embedded, [materials["manuscript_source"]], raw["parse_errors"])

    canonical, dedup = deduplicate_library(raw)
    docx_source = src if ms.strip() and src and src.suffix.lower() == ".docx" else None
    word = prepare_word(docx_source, canonical, work_dir) if docx_source else None
    project = prepare_tex_project(input_dir, src) if ms.strip() and src and src.suffix.lower() == ".tex" else None
    if word:
        ms = word["text"]
    if project:
        ms = project.text

    numbers = _declared_numbers(canonical)
    sync = sync_manuscript(
        ms,
        canonical,
        style=style,
        is_latex=materials["is_latex"],
        original_number_map=numbers,
        allow_partial_sync=True,
    ) if (ms.strip() and canonical["records"]) else {
        "synced_manuscript": ms,
        "formatted_bibliography": "",
        "citation_map": {"cited_count": 0, "cited_order": [], "in_text_occurrences": [], "unresolved_keys": [], "retained_original_occurrences": []},
        "change_log": [],
        "cited_records": [],
    }

    mode = "full_manuscript" if ms.strip() else ("library_only" if canonical["records"] else "unreadable")
    visible_ms = readable_tex(project, sync["synced_manuscript"]) if project else sync["synced_manuscript"]
    coverage = analyze_claim_coverage(
        visible_ms,
        canonical,
        sync["citation_map"],
        evidence_passages=materials["evidence_passages"],
        manuscript_source=materials["manuscript_source"],
    ) if ms.strip() else {"summary": {"library_only": bool(canonical["records"])}, "clauses": []}

    ev_readers = _export_evidence_readers(materials["evidence_passages"], work_dir)
    write_json_atomic(work_dir / "raw_library.json", raw)
    write_json_atomic(work_dir / "canonical_library.json", canonical)
    write_json_atomic(work_dir / "dedup_report.json", dedup)
    write_json_atomic(work_dir / "evidence_passages.json", materials["evidence_passages"])
    write_json_atomic(work_dir / "claim_coverage.json", coverage)
    write_text_lf(work_dir / "original_manuscript.txt", ms)
    bmanifest = build_block_manifest(ms)
    write_json_atomic(work_dir / "block_manifest.json", {k: v for k, v in bmanifest.items() if k != "_chunks"})

    draft_path = work_dir / "manuscript_draft.md"
    draft_sha = hashlib.sha256(ms.encode("utf-8")).hexdigest()
    # Preserve existing agent-edited draft unless absent
    if not draft_path.is_file():
        write_text_lf(draft_path, ms)
    elif draft_path.read_text(encoding="utf-8-sig") == ms:
        write_text_lf(draft_path, ms)

    lib_summary = _build_library_summary(canonical, dedup)
    write_text_lf(work_dir / "library_summary.md", lib_summary)

    brief = _build_case_brief(
        case_id, case_data, task_md if task_md.is_file() else None, contract, style,
        materials, canonical, dedup, sync["citation_map"], coverage, ev_readers, work_dir,
    )
    write_text_lf(work_dir / "case_brief.md", brief)

    tmpl_src = SKILL_ROOT / "templates" / "review_template.json"
    if tmpl_src.is_file():
        shutil.copyfile(tmpl_src, work_dir / "review_template.json")
    else:
        write_json_atomic(work_dir / "review_template.json", {
            "style": style,
            "dedup_overrides": {"manual_merges": [], "manual_splits": [], "metadata_patches": {}},
            "original_number_map": numbers,
            "claim_reviews": [],
            "claim_resolutions": [],
            "uncertainties": [],
            "output_names": {},
            "contract_values": {},
        })

    answer_template = {
        "fields": build_skeleton(contract, case_id, status_intent="success"),
        "status": pick_status_value(contract, "unable" if not canonical["records"] else "success"),
        "uncertainties": [],
    }
    write_json_atomic(work_dir / "answer_template.json", answer_template)

    state = {
        "case_id": case_id,
        "mode": mode,
        "input_dir": str(input_dir),
        "case_path": str(case_path),
        "work_dir": str(work_dir),
        "out_dir": str(out_dir),
        "style": style,
        "manuscript_override": manuscript_override,
        "bib_overrides": bib_overrides,
        "manuscript_source": materials["manuscript_source"],
        "is_latex": materials["is_latex"],
        "baseline_draft_sha256": draft_sha,
        "docx_source": str(docx_source) if docx_source else None,
        "evidence_readers": ev_readers,
    }
    write_json_atomic(work_dir / "prepare_state.json", state)

    # Immediately write early checkpoint result.json
    all_unreadable = not canonical["records"]
    skeleton = build_skeleton(contract, case_id, status_intent="unable" if all_unreadable else "partial")
    if not is_closed_contract(contract):
        skeleton["parse_status"] = "failed" if all_unreadable else "ok"
        skeleton["case_status"] = "blocked" if all_unreadable else "incomplete"
        skeleton["style"] = style
    write_json_atomic(out_dir / "result.json", skeleton)

    print(json.dumps({
        "case_id": case_id,
        "mode": mode,
        "style": style,
        "manuscript": materials["manuscript_source"],
        "raw_records": raw["record_count"],
        "canonical_records": canonical["record_count"],
        "unresolved_markers": len(sync["citation_map"]["unresolved_keys"]),
        "uncited_claims": coverage["summary"].get("inspect_missing_citation", 0),
        "case_brief": str(work_dir / "case_brief.md"),
        "library_summary": str(work_dir / "library_summary.md"),
        "manuscript_draft": str(draft_path),
    }, ensure_ascii=False))
    return state


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare Writing 04 workspace, readers, case brief, and early checkpoint result.json.")
    parser.add_argument("--input", default="/input")
    parser.add_argument("--case", default="/input/case.json")
    parser.add_argument("--work", default="/app/work/w04")
    parser.add_argument("--out", default="/app/output")
    parser.add_argument("--manuscript", default=None)
    parser.add_argument("--bib", nargs="*", default=None)
    parser.add_argument("--style", default=None)
    parser.add_argument("--ocr", choices=("auto", "always", "off"), default="auto")
    args = parser.parse_args()
    run_prepare(
        Path(args.input), Path(args.case), Path(args.work), Path(args.out),
        manuscript_override=args.manuscript, bib_overrides=args.bib,
        style_override=args.style, ocr_mode=args.ocr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
