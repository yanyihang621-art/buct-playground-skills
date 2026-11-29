#!/usr/bin/env python3
"""Finalize Writing 02 polishing: apply sparse edits or polished_draft, verify invariants, export deliverables, and write result.json."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path, PureWindowsPath
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from output_contract import (
    allows_null,
    contract_issues,
    contract_specs,
    field_conforms,
    is_closed_contract,
    pick_status_value,
    required_contract_fields,
)
from polish_sentences import draft_to_edits, polish_guarded_sentences, render_revision_report
from terminology_audit import render_term_table_md
from text_utils import write_json_atomic, write_text_lf
from verify_polish import verify_polish, verify_translation


_FIELD_ALIASES = {
    "original": "source_text", "before": "source_text", "source_sentence": "source_text",
    "revised": "polished_text", "after": "polished_text", "revision": "polished_text", "revised_sentence": "polished_text",
    "reason": "rationale", "explanation": "rationale",
    "category": "edit_type", "type": "edit_type", "change_type": "edit_type",
    "sentence_id": "sent_id", "id": "sent_id",
    "location": "source_location", "locator": "source_location",
    "preferred": "canonical", "term": "canonical", "preferred_term": "canonical",
}


def _project_to_spec(value: Any, spec: Any) -> Any:
    """Project list/dict payloads into declared schema properties via aliases (respecting additionalProperties:false)."""
    if not isinstance(spec, dict):
        return value
    if isinstance(value, list) and isinstance(spec.get("items"), dict):
        return [_project_to_spec(item, spec["items"]) for item in value]
    if isinstance(value, dict) and isinstance(spec.get("properties"), dict):
        props = spec["properties"]
        closed_obj = spec.get("additionalProperties") is False
        out = {} if closed_obj else dict(value)
        for ck, cspec in props.items():
            if ck in value:
                out[ck] = _project_to_spec(value[ck], cspec)
            else:
                alias = _FIELD_ALIASES.get(ck)
                if alias and alias in value:
                    out[ck] = _project_to_spec(value[alias], cspec)
        return out
    return value


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _edit_rows(payload: Any) -> list:
    raw = payload.get("sentences", payload.get("edits", payload)) if isinstance(payload, dict) else payload
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        skip = {
            "contract_values", "uncertainties", "bilingual_required", "deliverables",
            "register", "case_id", "source_sha256", "reviewed_unchanged", "artifact_names", "status",
        }
        return [
            {**(v if isinstance(v, dict) else {"polished_text": v}), "sent_id": k}
            for k, v in raw.items()
            if k not in skip
        ]
    raise ValueError("edits must be a list of sentence records or a map keyed by sent_id")


def _checked_edits(payload: Any, guarded: dict) -> tuple[dict, list]:
    """Validate sparse or complete edit decisions without requiring every sentence to be listed."""
    original = {s["sent_id"]: s for s in guarded["sentences"]}
    accepted, issues, duplicates = {}, [], set()
    rows = list(_edit_rows(payload))

    if isinstance(payload, dict) and "reviewed_unchanged" in payload:
        unchanged = payload["reviewed_unchanged"]
        if isinstance(unchanged, list):
            for sid in unchanged:
                if not isinstance(sid, str):
                    continue
                src = original.get(sid)
                if src is None:
                    issues.append({"code": "unknown_sentence", "sent_id": sid, "blocking": True})
                    continue
                rows.append({
                    "sent_id": sid,
                    "source_text": src["source_text"],
                    "polished_text": src["source_text"],
                    "edit_type": "unchanged",
                    "rationale": "Editor reviewed the sentence and retained its wording.",
                })

    for index, row in enumerate(rows):
        if not isinstance(row, dict) or not isinstance(row.get("sent_id"), str):
            issues.append({"code": "invalid_edit", "row": index, "blocking": True})
            continue
        sid = row["sent_id"]
        if sid in accepted or sid in duplicates:
            accepted.pop(sid, None)
            duplicates.add(sid)
            issues.append({"code": "duplicate_edit", "sent_id": sid, "blocking": True})
            continue
        src = original.get(sid)
        if not src:
            issues.append({"code": "unknown_sentence", "sent_id": sid, "blocking": True})
        elif "source_text" in row and row["source_text"] != src["source_text"]:
            issues.append({"code": "source_mismatch", "sent_id": sid, "blocking": True})
        elif not isinstance(row.get("polished_text"), str) or (
            not row["polished_text"].strip() and row.get("edit_type") != "syntax:merged_into_preceding"
        ):
            issues.append({"code": "empty_edit", "sent_id": sid, "blocking": True})
        elif src["role"] in ("structural", "verbatim_block") and row["polished_text"] != src["source_text"]:
            issues.append({"code": "protected_structure_edit", "sent_id": sid, "blocking": True})
        elif row.get("edit_type") in ("out_of_scope", "outside_scope") and row["polished_text"] != src["source_text"]:
            issues.append({"code": "out_of_scope_edit", "sent_id": sid, "blocking": True})
        elif row["polished_text"] != src["source_text"] and (
            not str(row.get("edit_type") or "").strip() or not str(row.get("rationale") or "").strip()
        ):
            issues.append({"code": "missing_edit_reason_or_type", "sent_id": sid, "blocking": True})
        else:
            accepted[sid] = row
    return accepted, issues


def _render_alignment(rows: list) -> str:
    def cell(value):
        return str(value).replace("|", r"\|").replace("\n", "<br>")

    lines = [
        "# Bilingual alignment",
        "",
        "| Sentence | Source location | Original | Polished | Translation |",
        "|---|---|---|---|---|",
    ]
    for row in rows:
        loc = row.get("source_location") or {}
        loc_str = " · ".join(str(loc[k]) for k in ("source", "location") if k in loc)
        values = (row["sent_id"], loc_str, row["source_text"], row["polished_text"], row["translation"])
        lines.append("| " + " | ".join(map(cell, values)) + " |")
    return "\n".join(lines) + "\n"


def _apply_artifact_names(artifacts: dict, names: Any, output_dir: Path, pending=()) -> list:
    issues = []
    if not names:
        return issues
    if not isinstance(names, dict):
        return [{"code": "invalid_artifact_names", "blocking": True}]
    root = output_dir.resolve()
    reserved = {Path(p).resolve() for p in artifacts.values()} | {root / "result.json", root / "polish_audit.json"}
    for role, filename in names.items():
        original = artifacts.get(role)
        try:
            if not original:
                raise ValueError("No generated file for this artifact role.")
            if not isinstance(filename, str) or not filename.strip():
                raise ValueError("Expected a relative filename.")
            path = Path(filename)
            destination = (root / path).resolve()
            if path.is_absolute() or PureWindowsPath(filename).drive or ".." in PureWindowsPath(filename).parts \
                    or not destination.is_relative_to(root):
                raise ValueError("Filename must stay inside the output folder.")
            source = Path(original)
            if destination == source:
                continue
            equivalent = {source.suffix.lower(), path.suffix.lower()} <= {".md", ".txt"}
            if destination in reserved or (path.suffix.lower() != source.suffix.lower() and not equivalent):
                raise ValueError("Filename collides with another artifact or changes its format.")
            destination.parent.mkdir(parents=True, exist_ok=True)
            if role not in pending:
                shutil.copyfile(source, destination)
            artifacts[role] = str(destination)
            reserved.add(destination)
        except (OSError, ValueError) as exc:
            issues.append({
                "code": "artifact_name_unavailable",
                "artifact": role,
                "filename": filename,
                "message": str(exc),
                "blocking": True,
            })
    return issues


def run_finalize(
    case_path: Path,
    work_dir: Path,
    out_dir: Path,
    *,
    edits_path: Optional[Path] = None,
    draft_path: Optional[Path] = None,
    answer_path: Optional[Path] = None,
    formats: Optional[List[str]] = None,
    register_override: Optional[str] = None,
    demo_rules: bool = False,
) -> int:
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    case_data = _load_json(case_path) if case_path.is_file() else {}
    contract = case_data.get("output_contract")
    meta = _load_json(work_dir / "meta.json")
    materials = _load_json(work_dir / "materials.json")
    guarded = _load_json(work_dir / "guarded_sentences.json")
    glossary = _load_json(work_dir / "glossary.json")

    case_id = str(meta.get("case_id") or case_data.get("case_id") or "local_polish_case")
    reg = str(register_override or meta.get("register") or "journal_article")

    if meta.get("unreadable") or not guarded.get("sentences"):
        status_val = pick_status_value(contract, "unable")
        closed = is_closed_contract(contract)
        specs = contract_specs(contract)
        res = build_empty_unable(case_id, status_val, materials.get("warnings", []), closed, specs, contract)
        write_json_atomic(out_dir / "result.json", res)
        report_out = {
            "pass": False,
            "status": status_val,
            "edited_count": 0,
            "must_fix": [{"code": "unreadable_input", "message": "No readable manuscript found."}],
            "warnings_count": 0,
            "metrics": {},
        }
        write_json_atomic(work_dir / "validation_report.json", report_out)
        print(json.dumps({"pass": False, "status": status_val, "reason": "unreadable_input"}))
        return 1

    # Locate edit inputs: explicit --edits, default work/edits.json, or work/polished_draft.*
    e_file = edits_path or (work_dir / "edits.json" if (work_dir / "edits.json").is_file() else None)
    d_file = draft_path
    if d_file is None:
        for cand in (work_dir / "polished_draft.md", work_dir / "polished_draft.tex", work_dir / "polished_draft.txt"):
            if cand.is_file():
                d_file = cand
                break

    manifest: Dict[str, Any] = {}
    if e_file is not None and e_file.is_file():
        manifest = _load_json(e_file)
        if not isinstance(manifest, dict):
            manifest = {"sentences": manifest}
    elif d_file is not None and d_file.is_file():
        notes_file = work_dir / "edit_notes.json"
        notes = _load_json(notes_file) if notes_file.is_file() else {}
        manifest = draft_to_edits(guarded, d_file.read_text(encoding="utf-8-sig"), notes_map=notes)
    elif not demo_rules:
        status_val = pick_status_value(contract, "partial")
        out = {
            "case_id": case_id,
            "status": status_val,
            "summary": "Missing edits.json or polished_draft.md; pass --edits or --draft.",
        }
        write_json_atomic(out_dir / "result.json", out)
        print(json.dumps({"pass": False, "status": status_val, "reason": "missing_editor_review"}))
        return 1

    if isinstance(manifest, dict) and "case_id" in manifest and manifest["case_id"] != case_id:
        raise ValueError("Supplied edits.json belongs to a different case_id")

    a_file = answer_path or (work_dir / "answer.json" if (work_dir / "answer.json").is_file() else None)
    answer_data = _load_json(a_file) if a_file and a_file.is_file() else {}
    ans_fields: Dict[str, Any] = {}
    ans_status: Optional[str] = manifest.get("status") if isinstance(manifest, dict) else None
    ans_uncertainties: list = []
    if isinstance(answer_data, dict):
        if isinstance(answer_data.get("fields"), dict):
            ans_fields.update(answer_data["fields"])
        else:
            ans_fields.update({k: v for k, v in answer_data.items() if k not in ("status", "uncertainties")})
        if isinstance(answer_data.get("status"), str):
            ans_status = answer_data["status"]
        if isinstance(answer_data.get("uncertainties"), list):
            ans_uncertainties.extend(answer_data["uncertainties"])

    if isinstance(manifest, dict) and isinstance(manifest.get("contract_values"), dict):
        # answer.json takes priority over manifest.contract_values if both set the same key
        merged = dict(manifest["contract_values"])
        merged.update(ans_fields)
        ans_fields = merged

    reviewed, edit_issues = _checked_edits(manifest, guarded) if not demo_rules else ({}, [])
    pol = polish_guarded_sentences(
        guarded,
        glossary,
        register=reg,
        edits_override={"sentences": list(reviewed.values())} if not demo_rules else None,
    )
    doc = pol["polished_doc"]
    locations = {s["sent_id"]: s.get("source_location", {"location": f"line {s['line']}"}) for s in guarded["sentences"]}
    for row in doc["sentences"]:
        row["source_location"] = locations[row["sent_id"]]

    # Never auto-revert edits! Report must_fix & warnings clearly.
    qa = verify_polish(doc, guarded, glossary)
    doc["qa_report"] = qa
    must_fix = list(qa["must_fix"])
    must_fix.extend(e for e in edit_issues if e.get("blocking", True))

    uncertainties = [*(materials.get("warnings") or []), *(glossary.get("conflicts") or [])]
    uncertainties.extend(doc.get("uncertainties") or [])
    for item in (manifest.get("uncertainties") or []):
        uncertainties.append(item if isinstance(item, dict) else {"code": "author_review", "message": str(item)})
    for row in doc["sentences"]:
        if row.get("uncertain") and row["sent_id"] in reviewed:
            uncertainties.append({
                "code": "author_review",
                "sent_id": row["sent_id"],
                "source_location": row["source_location"],
                "message": row["rationale"],
            })
    uncertainties.extend(ans_uncertainties)

    suffix = ".tex" if meta.get("is_latex") else ".txt" if meta.get("format") == "txt" else ".md"
    artifacts: Dict[str, str] = {
        "polished_manuscript": str((out_dir / ("polished_manuscript" + suffix)).resolve()),
        "revision_report_md": str((out_dir / "revision_report.md").resolve()),
        "polished_doc_json": str((out_dir / "polished_doc.json").resolve()),
        "glossary_json": str((out_dir / "glossary.json").resolve()),
        "terminology_audit_md": str((out_dir / "terminology_audit.md").resolve()),
        "qa_report_json": str((out_dir / "qa_report.json").resolve()),
        "patch_diff": str((out_dir / "patch.diff").resolve()),
        "guarded_sentences_json": str((out_dir / "guarded_sentences.json").resolve()),
        "source_map_json": str((out_dir / "source_map.json").resolve()),
    }

    source_map = [
        {
            "sent_id": row["sent_id"],
            "source_location": row["source_location"],
            "source_text": row["source_text"],
            "protected_tokens": row["protected_tokens"],
        }
        for row in doc["sentences"]
    ]
    changes = [
        {k: row[k] for k in ("sent_id", "line", "source_location", "source_text", "polished_text",
                             "edit_type", "rationale", "changed_spans") if k in row}
        for row in doc["sentences"]
        if row["source_text"] != row["polished_text"]
    ]

    bilingual = bool(manifest.get("bilingual_required") or meta.get("bilingual_required"))
    aligned = []
    for row in doc["sentences"]:
        trans = reviewed.get(row["sent_id"], {}).get("translation", "")
        if isinstance(trans, str) and trans.strip():
            aligned.append({
                "sent_id": row["sent_id"],
                "source_location": row["source_location"],
                "source_text": row["source_text"],
                "polished_text": row["polished_text"],
                "translation": trans.strip(),
            })
        elif bilingual and row["role"] == "prose" and row["edit_type"] not in {"out_of_scope", "outside_scope"}:
            must_fix.append({"check": "bilingual", "code": "missing_translation", "sent_id": row["sent_id"]})
    if aligned or bilingual:
        trans_issues = [issue for row in aligned for issue in verify_translation(row, glossary)]
        for ti in trans_issues:
            if ti.get("blocking"):
                must_fix.append({"check": "translation_fact_preservation", **ti})
            else:
                qa["warnings"].append(ti)
        qa["checks"]["translation_fact_preservation"] = not any(ti.get("blocking") for ti in trans_issues)
        qa["passed"] = all(qa["checks"].values())
        write_json_atomic(out_dir / "bilingual_alignment.json", aligned)
        write_text_lf(out_dir / "bilingual_alignment.md", _render_alignment(aligned))
        artifacts["bilingual_json"] = str((out_dir / "bilingual_alignment.json").resolve())
        artifacts["bilingual_md"] = str((out_dir / "bilingual_alignment.md").resolve())

    # Export DOCX / PDF / PNG when input is .docx or case/CLI requests it
    req_formats = {f.lower() for f in (formats or [])}
    deliverables_blob = json.dumps([
        manifest.get("deliverables", []),
        case_data.get("output_format", ""),
        case_data.get("deliverables", []),
        contract,
        manifest.get("artifact_names", {}),
    ], ensure_ascii=False).lower()
    want_docx = (
        meta.get("format") == "docx"
        or ".docx" in [Path(str(s)).suffix.lower() for s in materials.get("sources", [])]
        or "docx" in req_formats
        or "docx" in deliverables_blob
    )
    want_preview = bool(req_formats & {"pdf", "png"}) or "preview_pdf" in deliverables_blob or "preview_png" in deliverables_blob
    if want_docx or want_preview:
        from export_docx import export_docx
        docx_arts, docx_issues = export_docx(
            Path(meta["input_dir"]),
            materials,
            pol["polished_manuscript"],
            out_dir,
            require_preview=want_preview,
        )
        artifacts.update(docx_arts)
        for di in docx_issues:
            if di.get("blocking"):
                must_fix.append({"check": "export", **di})
            else:
                uncertainties.append(di)

    write_text_lf(Path(artifacts["polished_manuscript"]), pol["polished_manuscript"])
    write_text_lf(Path(artifacts["patch_diff"]), pol["patch_diff"])
    write_text_lf(Path(artifacts["terminology_audit_md"]), render_term_table_md(glossary))
    for k, obj in (
        ("source_map_json", source_map),
        ("guarded_sentences_json", guarded),
        ("glossary_json", glossary),
        ("qa_report_json", qa),
    ):
        write_json_atomic(Path(artifacts[k]), obj)

    artifact_names = manifest.get("artifact_names", case_data.get("artifact_names", {}))
    name_issues = _apply_artifact_names(
        artifacts, artifact_names, out_dir, pending={"revision_report_md", "polished_doc_json"}
    )
    must_fix.extend(name_issues)

    # Relative artifact paths for clean result.json references
    rel_artifacts = {}
    for k, v in artifacts.items():
        try:
            rel_artifacts[k] = Path(v).resolve().relative_to(out_dir.resolve()).as_posix()
        except Exception:
            rel_artifacts[k] = v

    intent = "partial" if must_fix else "success"
    if ans_status in ("unable", "unverifiable", "refused"):
        intent = "unable"
    elif ans_status == "partial":
        intent = "partial"
    status_val = pick_status_value(contract, intent)
    doc["status"] = status_val
    doc["uncertainties"] = uncertainties
    write_json_atomic(Path(artifacts["polished_doc_json"]), doc)
    write_text_lf(Path(artifacts["revision_report_md"]), render_revision_report(doc))

    self_review = [u for u in uncertainties if isinstance(u, dict) and u.get("code") == "author_review"]
    products: Dict[str, Any] = {
        "case_id": case_id,
        "status": status_val,
        "register": reg,
        "polished_text": pol["polished_manuscript"],
        "full_text": pol["polished_manuscript"],
        "manuscript": pol["polished_manuscript"],
        "polished_manuscript": pol["polished_manuscript"],
        "revised_text": pol["polished_manuscript"],
        "revised_manuscript": pol["polished_manuscript"],
        "polished_draft": pol["polished_manuscript"],
        "final_text": pol["polished_manuscript"],
        "edited_text": pol["polished_manuscript"],
        "polished_version": pol["polished_manuscript"],
        "main_result": pol["polished_manuscript"],
        "polished_manuscript_path": rel_artifacts.get("polished_manuscript"),
        "revision_log": changes,
        "change_log": changes,
        "edit_log": changes,
        "changes": changes,
        "edits": changes,
        "change_records": changes,
        "revision_history": changes,
        "evidence": source_map,
        "provenance": source_map,
        "source_mapping": source_map,
        "fact_source_map": source_map,
        "source_map": source_map,
        "sentence_edits": doc["sentences"],
        "sentence_comparison": doc["sentences"],
        "sentence_revisions": doc["sentences"],
        "sentences": doc["sentences"],
        "bilingual": aligned,
        "bilingual_alignment": aligned,
        "bilingual_table": aligned,
        "translations": aligned,
        "terminology": glossary["entries"],
        "term_table": glossary["entries"],
        "term_glossary": glossary["entries"],
        "terminology_table": glossary["entries"],
        "glossary": glossary,
        "limitations": uncertainties,
        "uncertainties": uncertainties,
        "warnings": qa.get("warnings", []),
        "human_review_items": self_review,
        "qa_report": qa,
        "patch_diff": pol["patch_diff"],
        "metrics": {
            **qa["metrics"],
            "reviewed_prose_count": sum(s["sent_id"] in reviewed for s in guarded["sentences"] if s["role"] == "prose"),
            "total_prose_count": sum(s["role"] == "prose" for s in guarded["sentences"]),
        },
        "sources": materials.get("sources", []),
        "artifacts": rel_artifacts,
        **rel_artifacts,
        "polished_manuscript": pol["polished_manuscript"],
        "polished_manuscript_path": rel_artifacts.get("polished_manuscript"),
    }

    closed = is_closed_contract(contract)
    specs = contract_specs(contract)
    required = required_contract_fields(contract)

    full_audit = {
        "schema_version": "writing-02-polishing-result/v3",
        "challenge_id": "product-arena-02-7051d92d",
        "case_id": case_id,
        "status": status_val,
        "register": reg,
        "summary": f"{doc['sentence_count']} spans, {doc['edited_count']} edited ({len(changes)} recorded changes). Status: {status_val}.",
        "polished_text": pol["polished_manuscript"],
        "metrics": products["metrics"],
        "artifacts": rel_artifacts,
        "sources": materials.get("sources", []),
        "change_records": changes,
        "source_map": source_map,
        "glossary": glossary,
        "uncertainties": uncertainties,
        "verification": {
            "passed": len(must_fix) == 0,
            "checks": qa["checks"],
            "must_fix": must_fix,
            "warnings_count": len(qa.get("warnings", [])),
        },
    }
    write_json_atomic(out_dir / "polish_audit.json", full_audit)

    result: Dict[str, Any] = {} if closed else dict(full_audit)
    for key, spec in specs.items():
        if key in ans_fields:
            result[key] = ans_fields[key]
            continue
        if key == "case_id":
            result[key] = case_id
            continue
        if key == "status":
            result[key] = status_val
            continue
        if key in products and products[key] is not None:
            candidate = _project_to_spec(products[key], spec)
            if field_conforms(spec, candidate, contract):
                result[key] = candidate
        if key not in result and key in required:
            result[key] = None if allows_null(spec, contract) else ([] if isinstance(spec, dict) and spec.get("type") == "array" else "")

    if not closed:
        for k, v in ans_fields.items():
            if k not in result:
                result[k] = v
    else:
        result = {k: v for k, v in result.items() if k in set(specs.keys())}

    c_issues = contract_issues(contract, result)
    for ci in c_issues:
        must_fix.append({"check": "contract", **ci})
    if must_fix and "status" in result:
        result["status"] = pick_status_value(contract, "partial")

    write_json_atomic(out_dir / "result.json", result)
    report_out = {
        "pass": len(must_fix) == 0,
        "status": result.get("status"),
        "edited_count": doc["edited_count"],
        "must_fix": must_fix,
        "warnings_count": len(qa.get("warnings", [])),
        "metrics": products["metrics"],
    }
    write_json_atomic(work_dir / "validation_report.json", report_out)
    print(json.dumps(report_out, ensure_ascii=False))
    return 0 if report_out["pass"] else 1


def build_empty_unable(case_id: str, status_val: str, warnings: list, closed: bool, specs: dict, contract: Any) -> dict:
    if not closed:
        return {
            "schema_version": "writing-02-polishing-result/v3",
            "challenge_id": "product-arena-02-7051d92d",
            "case_id": case_id,
            "status": status_val,
            "summary": "No readable manuscript found; inspect material warnings.",
            "uncertainties": warnings,
            "verification": {"passed": False, "must_fix": [{"code": "missing_manuscript"}]},
        }
    skel = {}
    for k, spec in specs.items():
        if k == "case_id":
            skel[k] = case_id
        elif k == "status":
            skel[k] = status_val
        elif k == "uncertainties":
            skel[k] = warnings
        else:
            skel[k] = [] if isinstance(spec, dict) and spec.get("type") == "array" else ""
    return skel


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify and finalize Writing 02 polishing deliverables.")
    parser.add_argument("--case", default="/input/case.json")
    parser.add_argument("--work", default="/app/work/w02")
    parser.add_argument("--out", default="/app/output")
    parser.add_argument("--edits", type=Path, default=None)
    parser.add_argument("--draft", type=Path, default=None)
    parser.add_argument("--answer", type=Path, default=None)
    parser.add_argument("--register", default=None)
    parser.add_argument("--format", action="append", default=[], choices=("md", "docx", "pdf", "png"))
    parser.add_argument("--demo-rules", action="store_true", help="Local deterministic demonstration only.")
    args = parser.parse_args()

    return run_finalize(
        Path(args.case),
        Path(args.work),
        Path(args.out),
        edits_path=args.edits,
        draft_path=args.draft,
        answer_path=args.answer,
        formats=args.format,
        register_override=args.register,
        demo_rules=args.demo_rules,
    )


if __name__ == "__main__":
    raise SystemExit(main())
