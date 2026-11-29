#!/usr/bin/env python3
"""Prepare source-backed segments and publish the bilingual translation package next to result.json."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from apply_translation import apply_translations
from extract_terms import extract_glossary
from ingest_source import ingest_input
from material_sources import read_case, read_glossary_files
from output_contract import contract_specs, field_conforms, pick_status_value
from pdf_utils import write_json_atomic
from segment_and_protect import read_task_text, segment_document, select_scope
from translation_contract import published_fields, resolve_contract
from translation_delivery import aligned_rows, artifact_plan, public_qa, public_uncertainties, safe_relative_path, save_json, write_artifacts
from verify_translation import verify_bilingual_translation


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_draft(path: str | Path) -> Dict[str, Any]:
    """Read a single draft JSON or merge a directory of authored batch JSONs."""
    p = Path(path)
    if p.is_file():
        return _load(p)
    if not p.is_dir():
        raise FileNotFoundError(p)
    draft: Dict[str, Any] = {"segments": [], "glossary_additions": {}, "contract_values": {}}
    for part in sorted(p.glob("*.json")):
        batch = _load(part)
        if not isinstance(batch, dict):
            raise ValueError(f"{part.name}: expected a JSON object")
        segs = batch.get("segments", [])
        if not isinstance(segs, list):
            raise ValueError(f"{part.name}: segments must be a list")
        for row in segs:
            if not isinstance(row, dict) or not row.get("segment_id"):
                raise ValueError(f"{part.name}: each draft row needs a segment_id")
            if not isinstance(row.get("target_text"), str) and not isinstance(row.get("sentence_targets"), list):
                raise ValueError(f"{part.name}: supply target_text or sentence_targets for {row['segment_id']}")
            draft["segments"].append(row)
        for key in ("contract_values", "glossary_additions", "fields"):
            values = batch.get(key, {})
            if not values:
                continue
            if not isinstance(values, dict):
                raise ValueError(f"{part.name}: {key} must be an object")
            dst_key = "contract_values" if key == "fields" else key
            for name, value in values.items():
                if name in draft[dst_key] and draft[dst_key][name] != value:
                    raise ValueError(f"{part.name}: conflicting {dst_key} entry {name!r}; reconcile the drafts")
                draft[dst_key][name] = value
    return draft


def _copy_crops(doc: Dict[str, Any], paper_root: Path, output_root: Path, paper_id: str) -> None:
    """Copy only referenced clips and keep their links relative to the result."""
    def visit(item: Any) -> None:
        if isinstance(item, list):
            for child in item:
                visit(child)
        elif isinstance(item, dict):
            for key, val in item.items():
                if key in {"crop_path", "image_path"} and isinstance(val, str) and val:
                    src = Path(val).resolve()
                    if src.is_file() and src.is_relative_to(paper_root):
                        relative = Path("translation", "sources", paper_id) / src.relative_to(paper_root)
                        dest = output_root / relative
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        if dest.resolve() != src:
                            shutil.copyfile(src, dest)
                        item[key] = relative.as_posix()
                elif isinstance(val, (list, dict)):
                    visit(val)
    visit(doc)


def _source_document(manifest: Dict[str, Any], output_root: Path) -> Dict[str, Any]:
    """Give independent papers disjoint block/table IDs before segmenting them."""
    papers = manifest["papers"]
    document: Dict[str, Any] = {
        "source_file": ", ".join(p["source_file"] for p in papers),
        "blocks": [],
        "tables": [],
        "uncertainties": list(manifest["issues"]),
        "sources": [],
    }
    available = []
    for paper in papers:
        path = Path(paper["document_json"])
        doc = _load(path)
        _copy_crops(doc, path.parent.resolve(), output_root, paper["paper_id"])
        prefix = paper["paper_id"] + "_" if len(papers) > 1 else ""
        for row in doc.get("blocks", []) + doc.get("tables", []):
            for key in ("block_id", "continued_by", "continuation_of", "table_id"):
                if row.get(key):
                    row[key] = prefix + row[key]
        document["blocks"].extend(doc.get("blocks", []))
        document["tables"].extend(doc.get("tables", []))
        document["uncertainties"].extend({"source": paper["source_file"], **u} for u in doc.get("uncertainties", []))
        document["sources"].append({
            key: paper[key] for key in ("paper_id", "source_file", "format", "title", "status")
        })
        available.append(paper["status"])
    if not papers or all(s == "refused" for s in available):
        status = "refused"
        if not papers and not document["uncertainties"]:
            document["uncertainties"].append({"code": "no_source_material", "detail": "No translation target could be located."})
    elif all(s in ("unverifiable", "refused") for s in available):
        status = "unverifiable"
    elif any(s not in ("success", "completed") for s in available) or manifest["issues"]:
        status = "partial"
    else:
        status = "success"
    document["status"] = status
    return document


def _attach_locators(segments: Dict[str, Any], document: Dict[str, Any]) -> None:
    blocks = {b["block_id"]: b for b in document["blocks"]}
    tables = {t["table_id"]: t for t in document["tables"]}
    for seg in segments["segments"]:
        item = blocks.get(seg["block_id"]) or tables.get(seg.get("table_id")) or {}
        where = {**item.get("source_locator", {}), **seg.get("source_locator", {})}
        if "table_id" in seg:
            where["table_id"] = seg["table_id"]
        seg["source_locator"] = where
        chain = [row["source_locator"] for row in seg.get("source_blocks", []) if row.get("source_locator")]
        if len(chain) > 1:
            seg.setdefault("source_spans", chain)


def _detect_langs(case: Dict[str, Any]) -> tuple[str, str]:
    src = str(case.get("source_lang") or "en")
    tgt = str(case.get("target_lang") or "zh-CN")
    return src, tgt


def run_translation_pipeline(
    input_path: str | Path,
    work_dir: str | Path,
    result_path: Optional[str | Path] = None,
    case_path: Optional[str | Path] = None,
    translations_json: Optional[str | Path | dict] = None,
    ocr_mode: str = "auto",
    prepare_only: bool = False,
    force_publish: bool = False,
) -> dict[str, Any]:
    work = Path(work_dir)
    stage = work / "translation"
    publish = result_path is not None and (not prepare_only or force_publish or not Path(result_path).exists())
    output_root = Path(result_path).parent if publish else work
    final = output_root / "translation"
    case = read_case(Path(input_path), case_path)
    src_lang, tgt_lang = _detect_langs(case)
    task_text = read_task_text(input_path, case_path)
    artifacts = artifact_plan(case, task_text)

    manifest = ingest_input(
        input_path, work / "ingest", case_path=case_path, ocr_mode=ocr_mode,
        save_crops=bool(case.get("save_crops") is True or case.get("visual_evidence") is True),
        excluded_dirs=(stage, final),
    )
    document = _source_document(manifest, output_root)
    overrides = (translations_json if isinstance(translations_json, dict) else
                 read_draft(translations_json) if translations_json else {})
    if not isinstance(overrides, dict):
        raise ValueError("translations JSON must be a segment map or an object containing segments")
    input_root = Path(input_path)
    glossary_root = Path(case_path).parent if case_path else (input_root if input_root.is_dir() else input_root.parent)
    file_terms, file_issues = read_glossary_files(glossary_root, case, manifest["auxiliary_files"])
    if file_issues:
        document["uncertainties"].extend(file_issues)
        if document["status"] == "success":
            document["status"] = "partial"
    custom: Dict[str, str] = {}
    for term_map in (file_terms, case.get("custom_glossary", {})):
        if not isinstance(term_map, dict) or not all(
            isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in term_map.items()
        ):
            raise ValueError("Expected a mapping from source terms to nonempty target glossary terms")
        custom.update(term_map)
    suggested = overrides.get("glossary_additions", {})
    if not isinstance(suggested, dict) or not all(isinstance(k, str) and isinstance(v, str) and v.strip()
                                                  for k, v in suggested.items()):
        raise ValueError("glossary_additions must map source terms to nonempty target terms")
    glossary = extract_glossary(document, custom_glossary=custom, recommended_terms=suggested)
    locked_terms = {e["source_term"]: e["target_zh"] for e in glossary["entries"] if e.get("status") == "locked"}
    segments = segment_document(document, locked_terms=locked_terms)
    _attach_locators(segments, document)
    segments = select_scope(segments, case, task_text=task_text)
    write_json_atomic(stage / "segments.json", segments)
    write_json_atomic(stage / "glossary.json", glossary)
    preparation = {
        "papers": document["sources"],
        "segment_count": len(segments["segments"]),
        "translatable_count": segments.get("translatable_count", len(segments["segments"])),
        "status": segments["doc_status"],
        "uncertainties": segments["uncertainties"],
        "segments_path": str(stage / "segments.json"),
        "glossary_path": str(stage / "glossary.json"),
    }
    if prepare_only and not publish:
        return {**preparation, "checkpoint_written": False}

    bilingual = apply_translations(
        segments, glossary, translations_override=overrides,
        source_lang=src_lang, target_lang=tgt_lang,
    )
    seg_by_id = {s["segment_id"]: s for s in segments["segments"]}
    for item in bilingual["segments"]:
        source = seg_by_id[item["segment_id"]]
        for key in ("source_locator", "source_spans"):
            if key in source:
                item[key] = source[key]
    qa = verify_bilingual_translation(bilingual, segments, glossary)
    report_status = bilingual["status"]
    if report_status == "completed" and not qa["passed"]:
        report_status = "partial"
    bilingual["status"] = report_status
    bilingual["qa_report"] = qa
    # Keep the full audit available for specific repairs and schema-driven exports.
    # The published bilingual rows below cover every source ID.
    save_json(stage / "document.json", document)
    save_json(stage / "bilingual_doc.json", bilingual)
    save_json(stage / "qa_full.json", qa)
    references = [
        {
            "segment_id": s["segment_id"],
            **s["source_locator"],
            "quote": s["source_text"],
            **({"source_spans": s["source_spans"]} if s.get("source_spans") else {}),
        }
        for s in bilingual["segments"]
    ]
    changes = [
        {"segment_id": s["segment_id"], "status": s["status"], "rationale": s.get("rationale", "")}
        for s in bilingual["segments"]
    ]
    case_id = case.get("case_id") if case else None
    uncertainties = public_uncertainties(bilingual)
    if case and case_id is None:
        uncertainties.append({"code": "case_id_missing", "detail": "The input case has no case_id."})
        if report_status == "completed":
            report_status = "partial"

    parse_status = (
        "refused" if document["status"] == "refused"
        else ("unverifiable" if document["status"] == "unverifiable"
              else ("partial" if document["status"] != "success" else "ok"))
    )
    case_status = (
        "refused" if report_status == "refused"
        else ("incomplete" if prepare_only else ("complete" if (report_status == "completed" and qa["passed"]) else "partial"))
    )

    contract = case.get("output_contract")
    specs = contract_specs(contract)
    compact_rows = aligned_rows(bilingual)
    qa_digest = public_qa(qa)
    tables = [{key: table[key] for key in ("table_id", "pages", "status", "caption_en", "caption_zh",
               "col_paths_en", "col_paths_zh", "rows_en", "rows_zh", "notes_zh") if key in table}
              for table in bilingual["tables_bilingual"]]

    result: Dict[str, Any] = {
        "schema_version": "reading-03-translation-result/v4",
        "challenge_id": "product-arena-01-5a9928c1",
        "case_id": case_id,
        "status": report_status,
        "parse_status": parse_status,
        "case_status": case_status,
        "source_lang": bilingual["source_lang"],
        "target_lang": bilingual["target_lang"],
        "sources": document["sources"],
        "segments": compact_rows,
        "tables_bilingual": tables,
        "glossary": glossary,
        "summary": f"{qa['metrics']['translated_count']} translated, {qa['metrics']['verbatim_count']} verbatim, "
                   f"{qa['metrics']['pending_count']} pending; "
                   f"{len(qa.get('must_fix', qa['violations']))} must_fix, {len(qa.get('warnings', []))} warnings.",
        "metrics": qa["metrics"],
        "artifacts": artifacts,
        "uncertainties": uncertainties,
        "change_records": [{"action": "align_and_verify", "translated": qa["metrics"]["translated_count"],
                            "verbatim": qa["metrics"]["verbatim_count"], "pending": qa["metrics"]["pending_count"]}],
        "verification": {
            "passed": qa["passed"],
            "check_count": len(qa["checks"]),
            "checks": qa["checks"],
            "failed_checks": [key for key, ok in qa["checks"].items() if not ok],
            "must_fix_count": len(qa.get("must_fix", qa["violations"])),
            "warnings_count": len(qa.get("warnings", [])),
        },
    }
    translation_text = "\n\n".join(s["target_text"] for s in bilingual["segments"])
    products = {
        "translation": translation_text,
        "translated_text": translation_text,
        "translation_text": translation_text,
        "bilingual_segments": compact_rows,
        "translations": compact_rows,
        "terminology": glossary["entries"],
        "evidence_map": references,
        "source_map": references,
        "change_log": changes,
        "evidence": references, "qa_report": qa_digest, "qa": qa_digest,
        **artifacts,
    }
    for key, path in artifacts.items():
        spec = specs.get(key)
        if isinstance(spec, dict) and isinstance(spec.get("const"), str):
            requested = spec["const"]
            if safe_relative_path(requested) == path:
                products[key] = requested
    for key in ("segments", "bilingual_segments", "translations"):
        if key in specs and not field_conforms(specs[key], compact_rows, contract):
            products[key] = bilingual["segments"]
            if key == "segments":
                result[key] = products[key]
    if "change_records" in specs:
        result["change_records"] = changes
    if "tables_bilingual" in specs and not field_conforms(specs["tables_bilingual"], tables, contract):
        result["tables_bilingual"] = bilingual["tables_bilingual"]
    supplied: Dict[str, Any] = {}
    if isinstance(overrides.get("contract_values"), dict):
        supplied.update(overrides["contract_values"])
    if isinstance(overrides.get("fields"), dict):
        supplied.update(overrides["fields"])

    issues = resolve_contract(result, contract, products, supplied)
    if issues:
        result["uncertainties"].extend(issues)
        result["verification"]["passed"] = False
        result["verification"]["failed_checks"].append("output_contract")
        if report_status == "completed":
            result["status"] = pick_status_value(contract, "partial") if contract else "partial"
        if case_status == "complete":
            result["case_status"] = "incomplete"

    # Omit the duplicate default row list when the schema uses its own name for it.
    if "segments" not in specs and any(result.get(k) is compact_rows for k in ("bilingual_segments", "translations")):
        result.pop("segments", None)
    view = published_fields(result, contract)
    if result_path or not prepare_only:
        qa_digest["case_status"] = result["case_status"]
        if issues:
            qa_digest["contract_issues"] = issues
            qa_digest["passed"] = False
        write_artifacts(output_root, artifacts, bilingual, document, segments, glossary, qa_digest, uncertainties)
        if result_path:
            save_json(Path(result_path), view)
    if prepare_only:
        return {
            **preparation,
            "checkpoint_written": True,
            "checkpoint_status": result["status"],
            "case_status": result["case_status"],
            "result_path": str(result_path),
        }
    return {"result": result, "bilingual": bilingual, "qa_report": qa, "glossary": glossary, "segments": segments}


def main() -> int:
    parser = argparse.ArgumentParser(description="Run evidence-linked paper translation.")
    parser.add_argument("--input", required=True, help="Source directory or a case-selected single paper")
    parser.add_argument("--work-dir", required=True)
    parser.add_argument("--result-out", help="Publish result.json and its sibling translation/ artifacts here")
    parser.add_argument("--case", help="Defaults to case.json in the input directory")
    parser.add_argument("--translations-json", help="Authored JSON draft, or directory containing one JSON per batch")
    parser.add_argument("--prepare-only", action="store_true", help="Write the locked glossary and segment index for translation")
    parser.add_argument("--summary", action="store_true", help="Print counts and QA findings instead of the full bilingual result")
    parser.add_argument("--strict", action="store_true", help="Exit 1 if verification fails")
    parser.add_argument("--ocr", choices=("auto", "always", "off"), default="auto")
    args = parser.parse_args()
    out = run_translation_pipeline(
        args.input, args.work_dir, args.result_out, args.case, args.translations_json, args.ocr, args.prepare_only
    )
    if args.prepare_only:
        print(json.dumps(out, ensure_ascii=False))
        return 0 if out["segment_count"] else 1
    result = out["result"]
    qa = out["qa_report"]
    report = result if not args.summary else {
        "case_id": result["case_id"],
        "status": result["status"],
        "parse_status": result.get("parse_status"),
        "case_status": result.get("case_status"),
        "summary": result["summary"],
        "verification": result["verification"],
        "first_findings": qa.get("must_fix", qa["violations"])[:10],
        "warnings": qa.get("warnings", [])[:8],
        "result_path": args.result_out,
    }
    print(json.dumps(report, ensure_ascii=False))
    if args.strict and not out["result"]["verification"]["passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
