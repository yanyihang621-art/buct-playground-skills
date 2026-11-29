#!/usr/bin/env python3
"""Finalize Writing 04 deliverables: apply edits & overrides, run 7-check QA, export formats, and align output_contract."""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from claim_coverage import analyze_claim_coverage
from dedup_references import deduplicate_library
from editable_manuscript import export_docx
from final_claim_audit import final_claim_audit
from format_references import format_library, style_id
from ingest_materials import detect_target_style, ingest_materials
from io_utils import write_json_atomic, write_text_lf
from output_contract import (
    allows_null,
    contract_issues,
    contract_specs,
    field_conforms,
    is_closed_contract,
    pick_status_value,
    required_contract_fields,
)
from parse_bib_sources import make_raw_library
from sync_manuscript_citations import apply_block_patches, sync_manuscript
from tex_project import export_tex_project, prepare_tex_project, readable_tex
from verify_citations import verify_citations
from word_citations import embedded_word_records, prepare_word


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _declared_numbers(canonical: dict) -> dict[str, str]:
    embedded: dict[str, set[str]] = {}
    exported: dict[str, set[str]] = {}
    for rec in canonical.get("records", []):
        for origin in rec.get("source_provenance", []):
            number = origin.get("original_number")
            if number is not None:
                bucket = embedded if origin.get("section") == "manuscript_bibliography" else exported
                bucket.setdefault(str(number), set()).add(rec["cite_key"])
    merged = {**exported, **embedded}
    return {k: next(iter(v)) for k, v in merged.items() if len(v) == 1}


def _publish_named_outputs(output: Path, artifacts: dict, names: dict, must_fix: list) -> None:
    root = output.resolve()
    reserved = {root / "result.json", root / "evidence/delivery_record.json", root / "evidence/artifact_manifest.json"}
    targets: set[Path] = set()
    for key, requested_name in (names or {}).items():
        if not isinstance(requested_name, str) or not isinstance(artifacts.get(key), str):
            must_fix.append({"check": "contract_and_deliverables", "code": "unavailable_named_artifact", "key": key, "requested": requested_name})
            continue
        path = Path(requested_name)
        dest = (root / path).resolve()
        source = Path(artifacts[key]).resolve()
        if (
            not path.parts or path.is_absolute() or not dest.is_relative_to(root) or ".." in path.parts
            or dest in reserved or dest in targets or source.suffix.lower() != dest.suffix.lower() or not source.is_file()
        ):
            must_fix.append({"check": "contract_and_deliverables", "code": "invalid_artifact_destination", "key": key, "requested": requested_name})
            continue
        if dest != source:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
        artifacts[key] = dest.relative_to(root).as_posix()
        targets.add(dest)


def _relative_artifacts(output: Path, artifacts: dict) -> dict:
    root = output.resolve()
    rel: dict[str, Any] = {}
    for k, v in artifacts.items():
        if isinstance(v, str):
            p = Path(v)
            if not p.is_absolute():
                p = (root / v).resolve()
            rel[k] = p.relative_to(root).as_posix() if p.is_relative_to(root) else v
        elif isinstance(v, list):
            items = []
            for item in v:
                if isinstance(item, str):
                    p = Path(item)
                    if not p.is_absolute():
                        p = (root / item).resolve()
                    items.append(p.relative_to(root).as_posix() if p.is_relative_to(root) else item)
                else:
                    items.append(item)
            rel[k] = items
        else:
            rel[k] = v
    return rel


def _build_artifact_manifest(output: Path, artifacts: dict) -> str:
    root = output.resolve()
    records = []
    seen = set()
    for key, raw in artifacts.items():
        vals = raw if isinstance(raw, list) else [raw]
        for v in vals:
            if not isinstance(v, str):
                continue
            p = (root / v).resolve() if not Path(v).is_absolute() else Path(v).resolve()
            if p.is_file() and p.is_relative_to(root):
                rel = p.relative_to(root).as_posix()
                if (key, rel) in seen:
                    continue
                seen.add((key, rel))
                records.append({"artifact": key, "file": rel, "bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()})
    dest = output / "evidence/artifact_manifest.json"
    write_json_atomic(dest, records)
    return "evidence/artifact_manifest.json"


def _render_audit_report(
    *,
    case_id: str,
    mode: str,
    style: str,
    raw: dict,
    canonical: dict,
    dedup: dict,
    cmap: dict,
    qa: dict,
    audit: dict,
    must_fix: list,
    warnings: list,
) -> str:
    """Render a concise, judge-readable Markdown citation & bibliography audit report."""
    lines: List[str] = [
        f"# Citation & Bibliography Audit Report — {case_id}",
        "",
        "## 1. Executive Summary",
        f"- **Mode**: `{mode}` | **Target Style**: `{style}`",
        f"- **Records**: {raw.get('record_count', 0)} raw -> {canonical.get('record_count', 0)} canonical ({dedup.get('merged_duplicate_count', 0)} duplicates merged)",
        f"- **Citations Synced**: {cmap.get('cited_count', 0)} bibliography entries | {len(cmap.get('in_text_occurrences', []))} in-text occurrences | {len(cmap.get('unresolved_keys', []))} unresolved markers",
        f"- **QA Verdict**: `{'PASS' if not must_fix else 'PARTIAL'}` (Blocking `must_fix`: {len(must_fix)} | Advisory `warnings`: {len(warnings)})",
        "",
        "## 2. Deduplication & Field Provenance",
    ]
    groups = dedup.get("merged_groups") or []
    if groups:
        for g in groups[:30]:
            merges = ", ".join(f"`{m.get('merged_raw_key')}` -> `{g.get('canonical_key')}` ({m.get('rule')})" for m in g.get("merges", []))
            lines.append(f"- {merges}")
            if g.get("field_conflicts"):
                lines.append(f"  - Field conflicts preserved: `{json.dumps(g['field_conflicts'], ensure_ascii=False)}`")
        if len(groups) > 30:
            lines.append(f"- ... ({len(groups) - 30} additional merged groups in `evidence/dedup_report.json`)")
    else:
        lines.append("- No duplicate records merged.")
    if dedup.get("anti_false_merge_guards"):
        lines.append(f"- Anti-false-merge guards triggered: {len(dedup['anti_false_merge_guards'])}")
    lines.append("")

    if mode != "library_only":
        lines.extend([
            "## 3. Claim-to-Source Alignment",
            "| Line | Cite Key | Verdict | Evidence State | Source / Anchor Note |",
            "|---:|---|---|---|---|",
        ])
        ev_rows = qa.get("claim_evidence") or []
        for row in ev_rows[:60]:
            note = str(row.get("reason") or row.get("source_quote") or "").replace("|", " ").replace("\n", " ")[:120]
            lines.append(
                f"| {row.get('line') or ''} | `{row.get('cite_key')}` | `{row.get('verdict')}` | `{row.get('evidence_state')}` | {note} |"
            )
        if not ev_rows:
            lines.append("| - | - | - | - | No in-text citation occurrences detected. |")
        elif len(ev_rows) > 60:
            lines.append(f"\n_Showing 60 of {len(ev_rows)} rows; full table in `evidence/claim_evidence.json`._")
        lines.extend(["", "## 4. Uncited Assertions & Audit Decisions"])
        resolved = audit.get("resolved") or []
        blocking = audit.get("blocking") or []
        queue = audit.get("review_queue") or []
        lines.append(f"- Resolved: {len(resolved)} | Blocking: {len(blocking)} | Advisory Queue: {len(queue)}")
        for item in blocking[:15]:
            lines.append(f"- **Blocking** `{item.get('code')}` (L{item.get('line')}): {str(item.get('claim_text') or '')[:120]}")
        for item in resolved[:15]:
            lines.append(f"- **Resolved** `{item.get('decision')}` (L{item.get('line')}): {str(item.get('reason') or '')[:120]}")
        for item in queue[:15]:
            lines.append(f"- **Advisory** `{item.get('code')}` (L{item.get('line')}): {str(item.get('claim_text') or item.get('reason') or '')[:120]}")
        lines.append("")

    lines.extend([f"## {'5' if mode != 'library_only' else '3'}. Metadata, DOIs & Honest Boundaries"])
    src_ver = qa.get("source_verification") or []
    doi_counts: Dict[str, int] = {}
    for sv in src_ver:
        st = str(sv.get("status") or "unknown")
        doi_counts[st] = doi_counts.get(st, 0) + 1
    lines.append(f"- DOI Verification Mode: `{qa.get('doi_verification_mode')}` | Summary: `{json.dumps(doi_counts, ensure_ascii=False)}`")
    if must_fix:
        lines.append(f"- **Must-Fix Items ({len(must_fix)})**:")
        for mf in must_fix[:15]:
            lines.append(f"  - `{mf.get('check')}` / `{mf.get('code') or mf.get('reason')}`")
    if warnings:
        lines.append(f"- **Advisory Warnings & Uncertainties ({len(warnings)})**:")
        for w in warnings[:20]:
            lines.append(f"  - `{w.get('code') or w.get('reason') or 'note'}` ({w.get('cite_key') or w.get('file') or '-'})")
    else:
        lines.append("- No advisory warnings or uncertainties recorded.")
    return "\n".join(lines).rstrip() + "\n"


def run_finalize(
    *,
    input_dir: Optional[Path] = None,
    case_path: Path = Path("/input/case.json"),
    work_dir: Path = Path("/app/work/w04"),
    out_dir: Path = Path("/app/output"),
    review_path: Optional[Path] = None,
    draft_path: Optional[Path] = None,
    answer_path: Optional[Path] = None,
    style_override: Optional[str] = None,
    want_docx: bool = False,
    verify_doi_online: bool = False,
    draft_only: bool = False,
    review_data: Optional[dict] = None,
    allow_partial_sync: bool = True,
) -> Dict[str, Any]:
    work_dir = work_dir.resolve()
    out_dir = out_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    state_file = work_dir / "prepare_state.json"
    state = _load_json(state_file) if state_file.is_file() else {}
    root = Path(input_dir or state.get("input_dir") or case_path.parent).resolve()
    case_file = Path(case_path if case_path.is_file() else state.get("case_path") or (root / "case.json"))

    case: dict = {}
    parse_uncertainties: list = []
    if case_file.is_file():
        try:
            case = _load_json(case_file)
            if not isinstance(case, dict):
                raise ValueError("case.json must contain an object")
        except (ValueError, OSError) as exc:
            case = {}
            parse_uncertainties.append({"code": "unreadable_case", "detail": str(exc)})

    case_id = str(case.get("case_id") or case.get("id") or state.get("case_id") or "local_case")
    contract = case.get("output_contract")

    rev_file = review_path or (work_dir / "review.json")
    review = dict(review_data) if review_data is not None else (_load_json(rev_file) if rev_file.is_file() else {})
    if not isinstance(review, dict):
        review = {}

    ans_file = answer_path or (work_dir / "answer.json")
    answer_data = _load_json(ans_file) if ans_file.is_file() else None

    task_md = case_file.parent / "task.md"
    task_md_text = task_md.read_text(encoding="utf-8-sig", errors="replace") if task_md.is_file() else ""

    requested_style = style_override or review.get("style") or case.get("style") or case.get("citation_style") or state.get("style")
    target = style_id(requested_style) if requested_style else detect_target_style(case, task_md_text)
    if target is None:
        parse_uncertainties.append({"code": "unimplemented_style", "requested": requested_style, "fallback_style": "gbt7714"})
        target = "gbt7714"

    selected = dict(case)
    for k in ("manuscript_file", "bib_files"):
        if k in review:
            selected[k] = review[k]
        elif k == "manuscript_file" and state.get("manuscript_override"):
            selected[k] = state["manuscript_override"]
        elif k == "bib_files" and state.get("bib_overrides"):
            selected[k] = state["bib_overrides"]

    materials = ingest_materials(
        root, selected, case_path=case_file if case_file.is_file() else None,
        parse_work_dir=work_dir / "parsed_pdfs", ocr_mode="off",
    )
    raw = materials["raw_library"]
    src = materials["manuscript_path"]
    ms = materials["manuscript_text"]
    if not raw["records"] and src and src.suffix.lower() == ".docx" and ms.strip():
        embedded = embedded_word_records(src, materials["manuscript_source"])
        if embedded:
            raw = make_raw_library(embedded, [materials["manuscript_source"]], raw["parse_errors"])

    canonical, dedup = deduplicate_library(raw, overrides=review.get("dedup_overrides"))
    source_name = materials["manuscript_source"]
    warnings: list = [*parse_uncertainties, *materials["uncertainties"], *(review.get("uncertainties") or [])]

    evidence_dir = out_dir / "evidence"
    artifacts: Dict[str, Any] = {}

    def save_json(name: str, data: Any) -> None:
        p = evidence_dir / f"{name}.json"
        write_json_atomic(p, data)
        artifacts[f"{name}_json"] = str(p)

    save_json("raw_library", raw)
    save_json("canonical_library", canonical)
    save_json("dedup_report", dedup)
    save_json("material_inventory", materials["material_inventory"])
    save_json("manuscript_selection", materials["manuscript_selection"])
    field_prov = {
        r["cite_key"]: {"ref_id": r["ref_id"], "field_sources": r.get("field_sources", {}), "field_conflicts": r.get("field_conflicts", [])}
        for r in canonical.get("records", [])
    }
    save_json("field_provenance", field_prov)

    docx_source = src if ms.strip() and src and src.suffix.lower() == ".docx" else None
    word = prepare_word(docx_source, canonical, work_dir) if docx_source else None
    project = prepare_tex_project(root, src) if ms.strip() and src and src.suffix.lower() == ".tex" else None
    if word:
        ms = word["text"]
        warnings.extend(word["issues"])
        save_json("word_citation_audit", word["audit"])
        if word["audit"]["fields"]:
            orig_fields = evidence_dir / "original_with_live_fields.docx"
            shutil.copyfile(src, orig_fields)
            artifacts["original_live_field_source"] = str(orig_fields)
    if project:
        ms = project.text

    # Check if Agent edited manuscript_draft.md directly
    active_draft_path = draft_path or (work_dir / "manuscript_draft.md")
    edited_input_ms = ms
    direct_edited = False
    if active_draft_path.is_file():
        candidate_text = active_draft_path.read_text(encoding="utf-8-sig")
        baseline_sha = state.get("baseline_draft_sha256")
        if candidate_text.strip() and (baseline_sha is None or hashlib.sha256(candidate_text.encode("utf-8")).hexdigest() != baseline_sha):
            edited_input_ms = candidate_text
            direct_edited = True

    must_fix: list = []
    returned: Dict[str, Any] = {"raw_library": raw, "canonical_library": canonical, "dedup_report": dedup}
    produced: Dict[str, Any] = {}
    sem_reviews = review.get("claim_reviews") if review.get("claim_reviews") is not None else review.get("semantic_reviews")

    if not canonical["records"]:
        must_fix.append({"check": "inputs", "code": "missing_readable_inputs", "manuscript": source_name, "records": 0})
        sync_status = "failed"
        case_status = "blocked"
        summary = "Bibliography library unavailable. Inspect evidence/material_inventory.json."
        if ms.strip():
            d_fallback = out_dir / "manuscript_for_review.txt"
            write_text_lf(d_fallback, ms)
            artifacts["source_manuscript"] = str(d_fallback)
        metrics: Dict[str, Any] = {}
        sources_list = raw.get("source_files", [])
        change_records: list = []
        checks_map: Dict[str, Any] = {"inputs_readable": False}
    elif not ms.strip():
        all_recs = canonical["records"]
        bib_name = f"bibliography_{target}" + (".bib" if target == "bibtex" else ".ris" if target == "ris" else ".txt")
        bib_path = out_dir / bib_name
        formatted_bib = format_library(all_recs, target)
        write_text_lf(bib_path, formatted_bib)
        artifacts["bibliography_formatted"] = str(bib_path)
        if target == "apa7":
            styled_bib = format_library(all_recs, "apa7-markdown")
            formatted_p = out_dir / "bibliography_apa7.md"
            write_text_lf(formatted_p, styled_bib)
            artifacts["bibliography_styled"] = str(formatted_p)
        cmap = {
            "schema_version": "writing-04-citation-map/v2",
            "mode": "library_only",
            "style": target,
            "is_latex": False,
            "cited_count": len(all_recs),
            "original_number_map": {},
            "cited_order": [{"number": i, "cite_key": r["cite_key"], "ref_id": r["ref_id"]} for i, r in enumerate(all_recs, 1)],
            "in_text_occurrences": [],
            "unresolved_keys": [],
            "retained_original_occurrences": [],
        }
        qa = verify_citations(
            formatted_bib,
            cmap,
            canonical,
            dedup,
            raw,
            verify_doi_online=verify_doi_online,
            semantic_reviews=sem_reviews,
            evidence_root=root,
            formatted_bibliography=formatted_bib,
            evidence_passages=materials["evidence_passages"],
            library_only=True,
        )
        audit = {
            "schema_version": "writing-04-final-claim-audit/v1",
            "passed": True,
            "blocking": [],
            "review_queue": [],
            "resolved": [],
            "summary": {"blocking_count": 0, "advisory_count": 0, "resolved_count": 0, "blocking_by_code": {}},
        }
        save_json("citation_map", cmap)
        save_json("qa_report", qa)
        save_json("final_claim_audit", audit)
        change_records = [{
            "action": "library_only_dedup_and_format",
            "style": target,
            "raw_records": raw["record_count"],
            "canonical_records": canonical["record_count"],
            "merged_duplicates": dedup.get("merged_duplicate_count", 0),
        }]
        save_json("change_log", change_records)
        must_fix.extend(qa["must_fix"])
        warnings.extend(qa["warnings"])
        report_md = _render_audit_report(
            case_id=case_id, mode="library_only", style=target,
            raw=raw, canonical=canonical, dedup=dedup, cmap=cmap, qa=qa, audit=audit,
            must_fix=must_fix, warnings=warnings,
        )
        report_path = out_dir / "citation_audit_report.md"
        write_text_lf(report_path, report_md)
        artifacts["audit_report"] = str(report_path)
        sync_status = "ok" if qa["passed"] else "partial"
        case_status = "complete" if not must_fix else "partial"
        summary = (
            f"Library-only mode ({target}): {raw['record_count']} input records, "
            f"{canonical['record_count']} distinct records ({dedup.get('merged_duplicate_count', 0)} merged)."
        )
        metrics = {**qa["metrics"], "retained_original_sites": 0}
        sources_list = [
            {k: rec.get(k) for k in ("ref_id", "cite_key", "title", "doi", "source_provenance")}
            for rec in all_recs
        ]
        checks_map = {**qa["checks"], "claim_coverage_and_factual_consistency": True}
        produced.update(
            bibliography=formatted_bib,
            references=all_recs,
            citation_map=cmap,
            claim_evidence=qa["claim_evidence"],
            dedup_report=dedup,
            field_provenance=field_prov,
            qa_report=qa,
            final_claim_audit=audit,
            evidence=qa["claim_evidence"],
            change_log=change_records,
            audit_report=report_md,
            report=report_md,
        )
        returned.update(qa_report=qa)
    else:
        patch_integrity = None
        patch_issues: list = []
        block_patch_log: list = []
        block_patches = review.get("block_patches")
        if isinstance(block_patches, list) and block_patches:
            bm_path = work_dir / "block_manifest.json"
            bm = _load_json(bm_path) if bm_path.is_file() else None
            edited_input_ms, patch_integrity = apply_block_patches(edited_input_ms, block_patches, bm, block_patch_log, patch_issues)
            if patch_issues:
                for pi in patch_issues:
                    must_fix.append({"check": "block_patch_integrity", **pi})
            save_json("patch_integrity", patch_integrity)
        numbers = _declared_numbers(canonical)
        numbers.update(review.get("original_number_map", {}))
        sync = sync_manuscript(
            edited_input_ms,
            canonical,
            style=target,
            is_latex=materials["is_latex"],
            insert_claims=(case.get("insert_claims") or []) + (review.get("insert_claims") or []),
            original_number_map=numbers,
            text_edits=review.get("text_edits"),
            non_citations=review.get("non_citations"),
            allow_partial_sync=allow_partial_sync,
        )
        cmap = sync["citation_map"]
        ext = ".tex" if materials["is_latex"] else ".md"
        out_ms_path = (work_dir if project else out_dir) / f"synced_manuscript{ext}"
        bib_name = "references_synced.bib" if materials["is_latex"] else f"bibliography_{target}" + (".bib" if target == "bibtex" else ".ris" if target == "ris" else ".txt")
        bib_path = out_dir / bib_name
        write_text_lf(out_ms_path, sync["synced_manuscript"])
        write_text_lf(bib_path, sync["formatted_bibliography"])

        if project:
            tex_files, tex_issues = export_tex_project(project, sync, out_dir, compile_pdf=not draft_only)
            artifacts.update(tex_files)
            for ti in tex_issues:
                if ti.get("code") == "tex_citation_compile_unverified":
                    must_fix.append({"check": "tex_compile", **ti})
                else:
                    warnings.append(ti)

        visible_ms = readable_tex(project, sync["synced_manuscript"]) if project else sync["synced_manuscript"]
        coverage = analyze_claim_coverage(visible_ms, canonical, cmap, evidence_passages=materials["evidence_passages"], manuscript_source=source_name)
        save_json("claim_coverage", coverage)

        delivered_ms = visible_ms
        if target == "apa7" and ext == ".md" and sync["cited_records"] and not cmap["unresolved_keys"]:
            plain_bib = sync["formatted_bibliography"].strip()
            idx_bib = visible_ms.rfind(plain_bib) if plain_bib else -1
            if idx_bib >= 0:
                styled_bib = format_library(sync["cited_records"], "apa7-markdown")
                delivered_ms = visible_ms[:idx_bib] + styled_bib.rstrip() + visible_ms[idx_bib + len(plain_bib):]
                write_text_lf(out_ms_path, delivered_ms)
                formatted_p = out_dir / "bibliography_apa7.md"
                write_text_lf(formatted_p, styled_bib)
                artifacts["bibliography_styled"] = str(formatted_p)

        qa = verify_citations(
            out_ms_path.read_text(encoding="utf-8"),
            cmap,
            canonical,
            dedup,
            raw,
            verify_doi_online=verify_doi_online,
            semantic_reviews=sem_reviews,
            evidence_root=root,
            formatted_bibliography=bib_path.read_text(encoding="utf-8"),
            evidence_passages=materials["evidence_passages"],
        )
        audit = final_claim_audit(coverage, qa, resolutions=review.get("claim_resolutions", []), evidence_root=root)
        save_json("final_claim_audit", audit)
        if audit["blocking"]:
            must_fix.append({"check": "claim_audit", "code": "claim_audit_open", "items": audit["blocking"]})

        save_json("citation_map", cmap)
        retained = cmap["retained_original_occurrences"]
        if retained:
            known = {rec["cite_key"]: rec for rec in canonical["records"]}
            save_json("retained_citations", [
                {**row, "sources": [{f: known[k].get(f) for f in ("cite_key", "title", "doi", "source_provenance")} for k in row["cite_keys"]]}
                for row in retained
            ])
        change_records = list(block_patch_log) + list(sync["change_log"])
        if direct_edited:
            change_records.insert(0, {"action": "agent_direct_manuscript_edit", "source": str(active_draft_path.name)})
        save_json("change_log", change_records)
        save_json("qa_report", qa)
        save_json("claim_evidence", qa["claim_evidence"])

        patch_path = evidence_dir / "manuscript.diff"
        orig_cmp = readable_tex(project, ms) if project else ms
        write_text_lf(patch_path, "".join(difflib.unified_diff(orig_cmp.splitlines(True), delivered_ms.splitlines(True), fromfile=str(source_name), tofile=out_ms_path.name)))
        artifacts.update(
            synced_manuscript=artifacts.get("tex_project_entry", str(out_ms_path)),
            bibliography_formatted=artifacts.get("tex_project_bibliography", str(bib_path)),
            manuscript_diff=str(patch_path),
        )

        if not draft_only and (docx_source or want_docx or review.get("docx") is True):
            apa_records = sync["cited_records"] if target == "apa7" and not cmap["unresolved_keys"] else None
            docx_files, docx_notes = export_docx(
                docx_source, ms, visible_ms, sync["formatted_bibliography"], out_dir,
                word_context=word, apa_records=apa_records,
            )
            artifacts.update(docx_files)
            warnings.extend(docx_notes)

        must_fix.extend(qa["must_fix"])
        warnings.extend(qa["warnings"])
        if not cmap["cited_count"]:
            must_fix.append({"check": "citations", "code": "no_resolved_citations", "action": "review original markers and claims"})
        if draft_only:
            must_fix.append({"check": "draft", "code": "draft_pending_final_export"})

        report_md = _render_audit_report(
            case_id=case_id, mode="full_manuscript", style=target,
            raw=raw, canonical=canonical, dedup=dedup, cmap=cmap, qa=qa, audit=audit,
            must_fix=must_fix, warnings=warnings,
        )
        report_path = out_dir / "citation_audit_report.md"
        write_text_lf(report_path, report_md)
        artifacts["audit_report"] = str(report_path)

        sync_status = "ok" if qa["passed"] else "partial"
        case_status = "complete" if not must_fix else "partial"
        pending_pairs = sum(row["verdict"] == "unreviewed" for row in qa["claim_evidence"])
        summary = (
            f"{raw['record_count']} input records, {canonical['record_count']} distinct records, "
            f"{len(cmap['in_text_occurrences'])} citation sites, {pending_pairs} unreviewed pairs."
        )
        metrics = {**qa["metrics"], "retained_original_sites": len(retained)}
        sources_list = [{"manuscript": source_name}, *[
            {k: rec.get(k) for k in ("ref_id", "cite_key", "title", "doi", "source_provenance")}
            for rec in sync["cited_records"]
        ]]
        checks_map = {**qa["checks"], "claim_coverage_and_factual_consistency": audit["passed"]}
        produced.update(
            manuscript=delivered_ms,
            revised_manuscript=delivered_ms,
            claim_coverage=coverage,
            final_claim_audit=audit,
            bibliography=sync["formatted_bibliography"],
            references=sync["cited_records"],
            citation_map=cmap,
            claim_evidence=qa["claim_evidence"],
            dedup_report=dedup,
            field_provenance=field_prov,
            qa_report=qa,
            evidence=qa["claim_evidence"],
            change_log=change_records,
            audit_report=report_md,
            report=report_md,
        )
        returned.update(qa_report=qa, sync_res=sync)

    _publish_named_outputs(out_dir, artifacts, review.get("output_names", {}), must_fix)
    artifacts_rel = _relative_artifacts(out_dir, artifacts)
    artifacts_rel["manifest"] = _build_artifact_manifest(out_dir, artifacts_rel)
    produced.update(artifacts_rel)

    ans_fields: Dict[str, Any] = {}
    ans_status: Optional[str] = None
    ans_uncertainties: list = []
    if isinstance(answer_data, dict):
        if isinstance(answer_data.get("fields"), dict):
            ans_fields = dict(answer_data["fields"])
        else:
            ans_fields = {k: v for k, v in answer_data.items() if k not in ("status", "uncertainties")}
        if isinstance(answer_data.get("status"), str):
            ans_status = answer_data["status"]
        if isinstance(answer_data.get("uncertainties"), list):
            ans_uncertainties = list(answer_data["uncertainties"])
    warnings.extend(ans_uncertainties)

    has_inputs = bool(canonical["records"])
    intent = "unable" if not has_inputs else ("partial" if must_fix else "success")
    if ans_status in ("unable", "refused", "failed", "unverifiable"):
        intent = "unable"
    elif ans_status == "partial" and intent == "success":
        intent = "partial"
    status_val = pick_status_value(contract, intent)

    delivery_record: Dict[str, Any] = {
        "schema_version": "writing-04-references-result/v3",
        "challenge_id": "product-arena-03-429cc14d",
        "case_id": case_id,
        "status": status_val,
        "sync_status": sync_status,
        "case_status": "complete" if (has_inputs and not must_fix) else ("blocked" if not has_inputs else "partial"),
        "style": target,
        "summary": summary,
        "metrics": metrics,
        "artifacts": artifacts_rel,
        "sources": sources_list,
        "change_records": change_records,
        "uncertainties": warnings,
        "verification": {
            "passed": len(must_fix) == 0,
            "checks": checks_map,
            "must_fix": must_fix,
            "warnings_count": len(warnings),
        },
    }

    closed = is_closed_contract(contract)
    specs = contract_specs(contract)
    required = required_contract_fields(contract)
    merged_custom = {**(review.get("contract_values") or {}), **ans_fields}

    result: Dict[str, Any] = {} if closed else dict(delivery_record)
    for key, spec in specs.items():
        if key in merged_custom and merged_custom[key] is not None:
            result[key] = merged_custom[key]
            continue
        if key == "case_id":
            result[key] = case_id
            continue
        if key == "status":
            result[key] = status_val
            continue
        if key in produced and produced[key] is not None and field_conforms(spec, produced[key], contract):
            result[key] = produced[key]
            continue
        if key in delivery_record and delivery_record[key] is not None and field_conforms(spec, delivery_record[key], contract):
            result[key] = delivery_record[key]
            continue
        if key not in result and key in required:
            result[key] = None if allows_null(spec, contract) else ([] if isinstance(spec, dict) and spec.get("type") == "array" else "")

    if not closed:
        for k, v in merged_custom.items():
            if k not in result:
                result[k] = v
    else:
        allowed_keys = set(specs.keys())
        if "case_id" not in allowed_keys:
            allowed_keys.add("case_id")
        result = {k: v for k, v in result.items() if k in allowed_keys}

    c_issues = contract_issues(contract, result)
    for ci in c_issues:
        must_fix.append({"check": "contract_and_deliverables", **ci})
    for key in specs:
        val = result.get(key)
        if isinstance(val, str) and key.endswith(("_file", "_path")) and not key.startswith(("input_", "source_")):
            cand = (out_dir / val).resolve()
            if not (cand.is_relative_to(out_dir) and cand.is_file() and cand.stat().st_size):
                must_fix.append({"check": "contract_and_deliverables", "code": "missing_deliverable", "field": key, "path": val})

    if must_fix:
        final_status = pick_status_value(contract, "unable" if not has_inputs else "partial")
        if "status" in result:
            result["status"] = final_status
        delivery_record["status"] = final_status
        delivery_record["case_status"] = "blocked" if not has_inputs else "partial"
        delivery_record["verification"]["passed"] = False

    delivery_record["verification"]["checks"]["contract_and_deliverables"] = len(c_issues) == 0
    write_json_atomic(out_dir / "evidence/delivery_record.json", delivery_record)
    if closed:
        write_json_atomic(out_dir / "evidence/contract_audit.json", delivery_record)
    write_json_atomic(out_dir / "result.json", result)

    returned["result"] = result
    returned["delivery_record"] = delivery_record
    returned["must_fix"] = must_fix
    returned["warnings"] = warnings
    return returned


def main() -> int:
    parser = argparse.ArgumentParser(description="Finalize Writing 04 references & citations deliverables.")
    parser.add_argument("--case", default="/input/case.json")
    parser.add_argument("--work", default="/app/work/w04")
    parser.add_argument("--out", default="/app/output")
    parser.add_argument("--input-dir", default=None)
    parser.add_argument("--review", type=Path, default=None)
    parser.add_argument("--draft", type=Path, default=None)
    parser.add_argument("--answer", type=Path, default=None)
    parser.add_argument("--style", default=None)
    parser.add_argument("--docx", action="store_true")
    parser.add_argument("--verify-doi-online", action="store_true")
    parser.add_argument("--draft-only", action="store_true")
    args = parser.parse_args()

    res = run_finalize(
        input_dir=Path(args.input_dir) if args.input_dir else None,
        case_path=Path(args.case),
        work_dir=Path(args.work),
        out_dir=Path(args.out),
        review_path=args.review,
        draft_path=args.draft,
        answer_path=args.answer,
        style_override=args.style,
        want_docx=args.docx,
        verify_doi_online=args.verify_doi_online,
        draft_only=args.draft_only,
    )
    dr = res["delivery_record"]
    print(json.dumps({
        "case_id": dr["case_id"],
        "status": res["result"].get("status"),
        "sync_status": dr["sync_status"],
        "case_status": dr["case_status"],
        "must_fix_count": len(res["must_fix"]),
        "warnings_count": len(res["warnings"]),
        "must_fix": res["must_fix"][:10],
        "artifacts": dr["artifacts"],
    }, ensure_ascii=False))
    return 0 if not res["must_fix"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
