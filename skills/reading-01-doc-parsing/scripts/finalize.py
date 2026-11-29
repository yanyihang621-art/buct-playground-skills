#!/usr/bin/env python3
"""Deterministic 7-check verifier and judge-ready publisher for reading-01-doc-parsing."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from evidence import (
    IndexStore,
    check_negation_and_hedge,
    check_numbers,
    check_units,
    normalize_text,
    parse_anchor,
    verify as verify_quote,
)
from output_contract import (
    build_skeleton,
    contract_issues,
    contract_specs,
    field_conforms,
    is_closed_contract,
    pick_status_value,
    required_contract_fields,
)
from pdf_utils import write_json_atomic, write_text_lf
from query_parsed import query_cells, readback_cells

_META_KEYS = {
    "fields", "evidence", "table_checks", "derived_values",
    "missing_information", "uncertainties", "case_status", "status_reason", "status",
}


def _flatten_strings(val: Any) -> str:
    if isinstance(val, str):
        return val
    if isinstance(val, list):
        return " ".join(_flatten_strings(x) for x in val)
    if isinstance(val, dict):
        return " ".join(_flatten_strings(v) for k, v in val.items() if k not in {"evidence", "anchor", "bbox"})
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return str(val)
    return ""


def _is_empty_val(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, str):
        return not val.strip()
    if isinstance(val, (list, dict)):
        return len(val) == 0
    return False


def _valid_bbox(b: Any) -> bool:
    return (
        isinstance(b, list)
        and len(b) == 4
        and all(isinstance(v, (int, float)) for v in b)
        and b[2] >= b[0]
        and b[3] >= b[1]
    )


def _load_answers(work_dir: Path, contract: Any, explicit_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    candidates: List[Path] = []
    if explicit_path is not None:
        if explicit_path.is_file():
            candidates = [explicit_path]
        else:
            raise FileNotFoundError(f"Answers JSON not found: {explicit_path}")
    else:
        for pat in ("answer.json", "answers.json", "answer_*.json"):
            candidates.extend(sorted(p for p in work_dir.glob(pat) if p.name != "answer_template.json"))
        candidates = list(dict.fromkeys(p for p in candidates if p.is_file()))
    if not candidates:
        return None

    merged: Dict[str, Any] = {
        "fields": {},
        "evidence": {},
        "table_checks": [],
        "derived_values": [],
        "missing_information": [],
        "uncertainties": [],
        "case_status": "",
        "status_reason": "",
    }
    specs = contract_specs(contract)
    for p in candidates:
        raw = json.loads(p.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            continue
        if isinstance(raw.get("fields"), dict):
            merged["fields"].update(raw["fields"])
        for k, v in raw.items():
            if k not in _META_KEYS and (not specs or k in specs):
                merged["fields"][k] = v
        if isinstance(raw.get("evidence"), dict):
            for fp, evs in raw["evidence"].items():
                if isinstance(evs, list):
                    merged["evidence"].setdefault(fp, []).extend(evs)
                elif isinstance(evs, dict):
                    merged["evidence"].setdefault(fp, []).append(evs)
        for list_k in ("table_checks", "derived_values", "missing_information", "uncertainties"):
            if isinstance(raw.get(list_k), list):
                merged[list_k].extend(raw[list_k])
        if isinstance(raw.get("case_status"), str) and raw["case_status"].strip():
            merged["case_status"] = raw["case_status"].strip()
        elif isinstance(raw.get("status"), str) and raw["status"].strip() and not merged["case_status"]:
            merged["case_status"] = raw["status"].strip()
        if isinstance(raw.get("status_reason"), str) and raw["status_reason"].strip():
            merged["status_reason"] = raw["status_reason"].strip()
    return merged


def _compact_table(tab: Dict[str, Any], keep_cells: bool = False) -> Dict[str, Any]:
    out = {
        "table_id": tab.get("table_id"),
        "label": tab.get("label"),
        "caption": tab.get("caption"),
        "pages": tab.get("pages", []),
        "bbox": tab.get("bbox"),
        "bboxes_by_page": tab.get("bboxes_by_page", {}),
        "section_id": tab.get("section_id"),
        "section_path": tab.get("section_path", []),
        "n_rows": tab.get("n_rows", 0),
        "n_cols": tab.get("n_cols", 0),
        "header_row_count": tab.get("header_row_count", 1),
        "col_paths": tab.get("col_paths", []),
        "records": tab.get("records", []),
        "markdown": tab.get("markdown", ""),
        "notes": tab.get("notes", []),
        "is_cross_page_merged": bool(tab.get("is_cross_page_merged")),
        "is_image_table": bool(tab.get("is_image_table")),
        "status": tab.get("status", "extracted"),
        "crop_path": tab.get("crop_path"),
    }
    if keep_cells or len(tab.get("cells", [])) <= 40:
        out["cells"] = tab.get("cells", [])
    return out


def _build_document_structure(papers_meta: List[Dict[str, Any]], docs_by_pid: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    struct: Dict[str, Any] = {}
    for p in papers_meta:
        pid = p["paper_id"]
        doc = docs_by_pid.get(pid, {})
        struct[pid] = {
            "source_file": Path(p.get("source_file") or "").name,
            "page_count": p.get("page_count", 0),
            "parse_status": p.get("status", "partial"),
            "title": p.get("title"),
            "authors": p.get("authors", []),
            "affiliations": p.get("affiliations", []),
            "abstract": p.get("abstract"),
            "keywords": p.get("keywords", []),
            "identifiers": {
                "year": p.get("year"),
                "doi": p.get("doi"),
                "arxiv_id": p.get("arxiv_id"),
                "venue": p.get("venue"),
            },
            "sections_outline": p.get("outline", []),
            "tables_summary": p.get("tables", []),
            "figures_summary": p.get("figures", []),
            "equations_summary": p.get("equations", []),
            "inline_formula_count": p.get("inline_formula_count", 0),
            "references_count": p.get("references_count", 0),
            "references_pages": p.get("references_pages", []),
            "headers_footers_count": p.get("headers_footers_count", 0),
            "footnotes_count": p.get("footnotes_count", 0),
            "marginalia_count": p.get("marginalia_count", 0),
            "independent_pypdf_recall": p.get("independent_pypdf_recall"),
            "anomalies": doc.get("diagnostics", {}).get("anomalies", []),
        }
    return struct


def _copy_parsed_artifacts(papers_meta: List[Dict[str, Any]], out_dir: Path) -> Dict[str, Dict[str, str]]:
    parsed_root = out_dir / "parsed"
    artifacts: Dict[str, Dict[str, str]] = {}
    for p in papers_meta:
        pid = p["paper_id"]
        doc_json = Path(p.get("document_json") or "")
        src_dir = doc_json.parent
        if not src_dir.is_dir():
            continue
        dst_dir = parsed_root / pid
        dst_dir.mkdir(parents=True, exist_ok=True)
        copied: Dict[str, str] = {}
        for fname in ("document_summary.json", "full_text.md", "tables.json", "tables.html", "formulas.json"):
            sf = src_dir / fname
            if sf.is_file():
                shutil.copy2(sf, dst_dir / fname)
                copied[fname.replace(".", "_")] = f"parsed/{pid}/{fname}"
        crops_src = src_dir / "crops"
        if crops_src.is_dir():
            crop_files = list(crops_src.glob("*.png"))
            if crop_files:
                crops_dst = dst_dir / "crops"
                crops_dst.mkdir(parents=True, exist_ok=True)
                for cf in crop_files:
                    shutil.copy2(cf, crops_dst / cf.name)
                copied["crops_dir"] = f"parsed/{pid}/crops"
        artifacts[pid] = copied
    return artifacts


def _render_report_md(result: Dict[str, Any], papers_meta: List[Dict[str, Any]]) -> str:
    lines: List[str] = [
        f"# Document Parsing Report — {result.get('case_id')}",
        "",
        f"- **Status:** `{result.get('status')}` | **parse_status:** `{result.get('parse_status')}` | **case_status:** `{result.get('case_status')}`",
    ]
    if result.get("status_reason"):
        lines.append(f"- **Reason:** {result['status_reason']}")
    lines.append("")

    ver = result.get("verification") or {}
    checks = ver.get("checks") or {}
    lines.append("## Verification Summary (7 Checks)")
    lines.append("| Check | Result |")
    lines.append("|---|---|")
    for k, ok in checks.items():
        lines.append(f"| `{k}` | `{'PASS' if ok else 'FAIL'}` |")
    lines.append("")

    if ver.get("must_fix"):
        lines.append("### Must Fix")
        for m in ver["must_fix"]:
            lines.append(f"- **[{m.get('code')}]** {m.get('message')}")
        lines.append("")

    lines.append("## Document Structure")
    for p in papers_meta:
        lines.append(
            f"- **{p['paper_id']}** (`{Path(p.get('source_file') or '').name}`): {p.get('title')} — "
            f"{p.get('page_count')} pages, {len(p.get('outline', []))} sections, {len(p.get('tables', []))} tables, "
            f"{len(p.get('figures', []))} figures, {len(p.get('equations', []))} display eqs, "
            f"{p.get('references_count', 0)} refs, recall=`{p.get('independent_pypdf_recall')}`"
        )
    lines.append("")

    if result.get("missing_information"):
        lines.append("## Missing Information & Limitations")
        for m in result["missing_information"]:
            lines.append(f"- {json.dumps(m, ensure_ascii=False)}")
        lines.append("")

    if result.get("uncertainties"):
        lines.append("## Uncertainties")
        for u in result["uncertainties"]:
            lines.append(f"- `[{u.get('code', 'uncertainty')}]` {u.get('message', '')}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def run_finalize(
    case_path: Path,
    work_dir: Path,
    out_dir: Path,
    answers_path: Optional[Path] = None,
) -> Tuple[Dict[str, Any], int]:
    out_dir.mkdir(parents=True, exist_ok=True)
    case_data: Dict[str, Any] = {}
    if case_path.is_file():
        case_data = json.loads(case_path.read_text(encoding="utf-8-sig"))
    case_id = str(case_data.get("case_id") or "unknown_case")
    contract = case_data.get("output_contract")

    meta_path = work_dir / "meta.json"
    index_path = work_dir / "index.json"
    if not meta_path.is_file() or not index_path.is_file():
        raise FileNotFoundError(f"Missing prepare.py outputs in {work_dir}. Run prepare.py first.")

    meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
    papers_meta: List[Dict[str, Any]] = meta.get("papers", [])
    index_entries: List[Dict[str, Any]] = json.loads(index_path.read_text(encoding="utf-8-sig"))
    store = IndexStore(index_entries)
    default_pid = papers_meta[0]["paper_id"] if papers_meta else "paper_1"
    multi_paper = len(papers_meta) > 1
    page_counts = {p["paper_id"]: max(1, int(p.get("page_count") or 1)) for p in papers_meta}

    docs_by_pid: Dict[str, Dict[str, Any]] = {}
    change_counts: Counter[str] = Counter()
    all_tables_compact: List[Dict[str, Any]] = []
    all_figures: List[Dict[str, Any]] = []
    all_sections: List[Dict[str, Any]] = []
    all_references: List[Dict[str, Any]] = []
    all_display_eqs: List[Dict[str, Any]] = []
    all_inline_eqs: List[Dict[str, Any]] = []
    all_advisories: List[Dict[str, Any]] = []
    markdown_parts: List[str] = []

    for p in papers_meta:
        pid = p["paper_id"]
        dp = Path(p.get("document_json") or "")
        if not dp.is_file():
            continue
        doc = json.loads(dp.read_text(encoding="utf-8-sig"))
        docs_by_pid[pid] = doc
        for ch in doc.get("change_log", []):
            change_counts[str(ch.get("type") or "other")] += 1
        for tab in doc.get("tables", []):
            ct = _compact_table(tab)
            if multi_paper:
                ct["paper_id"] = pid
            all_tables_compact.append(ct)
        for fig in doc.get("figures", []):
            cf = dict(fig)
            if multi_paper:
                cf["paper_id"] = pid
            all_figures.append(cf)
        for sec in doc.get("sections", []):
            cs = dict(sec)
            if multi_paper:
                cs["paper_id"] = pid
            all_sections.append(cs)
        for ref in doc.get("references", []):
            cr = dict(ref)
            if multi_paper:
                cr["paper_id"] = pid
            all_references.append(cr)
        for eq in doc.get("formulas", {}).get("display_equations", []):
            ce = dict(eq)
            if multi_paper:
                ce["paper_id"] = pid
            all_display_eqs.append(ce)
        for ieq in doc.get("formulas", {}).get("inline_formula_spans", []):
            ci = dict(ieq)
            if multi_paper:
                ci["paper_id"] = pid
            all_inline_eqs.append(ci)
        for adv in p.get("advisories", []):
            all_advisories.append({"paper_id": pid, **adv})
        rp = Path(p.get("reader_path") or "")
        if rp.is_file():
            markdown_parts.append(rp.read_text(encoding="utf-8-sig"))

    doc_struct = _build_document_structure(papers_meta, docs_by_pid)
    primary_doc = docs_by_pid.get(default_pid, {})
    primary_meta = primary_doc.get("metadata", {}) or {}
    compact_evidence_catalog = [
        {
            "paper_id": e.get("paper_id"),
            "element_id": e.get("anchor"),
            "kind": e.get("kind"),
            "pdf_page": e.get("page"),
            "printed_page": e.get("printed_page"),
            "bbox": e.get("bbox"),
            "section_id": e.get("section_id"),
            "excerpt": (e.get("text") or "")[:180],
        }
        for e in index_entries
        if e.get("role") not in {"figure_text"}
    ]

    catalog: Dict[str, Any] = {
        "case_id": case_id,
        "title": primary_meta.get("title"),
        "authors": primary_meta.get("authors", []),
        "affiliations": primary_meta.get("affiliations", []),
        "abstract": primary_meta.get("abstract"),
        "keywords": primary_meta.get("keywords", []),
        "metadata": primary_meta,
        "sections": all_sections,
        "tables": all_tables_compact,
        "figures": all_figures,
        "formulas": {
            "display_equations": all_display_eqs,
            "inline_formula_spans": all_inline_eqs,
            "stats": {
                "display_count": len(all_display_eqs),
                "inline_block_count": len(all_inline_eqs),
                "complex_2d_count": sum(1 for e in all_display_eqs if e.get("has_complex_2d_layout")),
            },
        },
        "equations": all_display_eqs,
        "references": all_references,
        "document_structure": doc_struct,
        "full_text": "\n\n".join(markdown_parts),
        "markdown": "\n\n".join(markdown_parts),
        "evidence": compact_evidence_catalog,
        "sources": compact_evidence_catalog,
        "provenance": compact_evidence_catalog,
    }

    answers = _load_answers(work_dir, contract, explicit_path=answers_path)
    specs = contract_specs(contract)
    req_fields = required_contract_fields(contract)
    closed = is_closed_contract(contract)

    result: Dict[str, Any] = build_skeleton(contract, case_id, status_intent="partial")
    authored_fields: Dict[str, Any] = {}

    if answers:
        for k, v in answers.get("fields", {}).items():
            if k in {"case_id", "status", "parse_status", "case_status"}:
                continue
            result[k] = v
            authored_fields[k] = v

    # Auto-project structural catalog ONLY for contract fields not supplied by agent and schema-conforming
    # Skip `evidence`/`sources`/`provenance` here when answers supply evidence; handle them after Check 2-3.
    deferred_evidence_keys = {"evidence", "sources", "provenance"}
    runtime_meta_fields = {
        "case_id", "status", "parse_status", "case_status",
        "verification", "status_reason", "change_log_summary", "artifacts",
    }
    for key, spec in specs.items():
        if key in runtime_meta_fields or key in {"uncertainties"} or key in deferred_evidence_keys:
            continue
        if key in authored_fields and not _is_empty_val(authored_fields[key]):
            continue
        if key in catalog and not _is_empty_val(catalog[key]):
            val = catalog[key]
            if key == "formulas" and isinstance(spec, dict) and spec.get("type") == "array":
                val = all_display_eqs
            if field_conforms(spec, val, contract):
                result[key] = val

    must_fix: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    missing_info = list(answers.get("missing_information", [])) if answers else []
    missing_fields = {
        str(m.get("field")).lstrip("/")
        for m in missing_info
        if isinstance(m, dict) and m.get("field")
    }

    # Check 1: Contract schema compliance (authored + structural fields; runtime meta fields are verified after assembly)
    c_issues = contract_issues(contract, result)
    for ci in c_issues:
        code = ci.get("code", "contract_error")
        field = ci.get("field")
        if field in (runtime_meta_fields | deferred_evidence_keys):
            continue
        if code in {"missing_contract_field", "contract_field_unfilled"} and field in missing_fields:
            warnings.append({"code": "required_field_declared_missing", "field": field, "message": ci.get("message")})
        else:
            must_fix.append({"code": code, "field": field, "message": ci.get("message")})
    # Also ensure required non-structural string/object fields aren't left blank from skeleton
    structural_list_fields = {"sections", "tables", "figures", "references", "uncertainties", "evidence", "sources", "provenance"}
    for rk in sorted(req_fields):
        if rk in (runtime_meta_fields | deferred_evidence_keys) or rk in missing_fields:
            continue
        val = result.get(rk)
        spec = specs.get(rk)
        if val is None or (isinstance(val, str) and not val.strip()) or (
            isinstance(val, (list, dict)) and not val and rk not in structural_list_fields and rk not in authored_fields
        ):
            if spec and field_conforms(spec, None, contract) and rk in missing_fields:
                continue
            if not any(m.get("field") == rk for m in must_fix):
                must_fix.append({
                    "code": "contract_field_unfilled",
                    "field": rk,
                    "message": f"Required field '{rk}' is empty; populate from paper evidence or document in missing_information.",
                })
    check1_contract = not any(
        m.get("code") in {"missing_contract_field", "contract_field_unfilled", "contract_field_invalid", "contract_shape_mismatch"}
        for m in must_fix
    )

    # Check 2 & 3: Provenance anchors & verbatim quote grounding
    raw_evidence = dict(answers.get("evidence", {})) if answers else {}
    verified_evidence: Dict[str, List[Dict[str, Any]]] = {}
    anchor_valid_ok = True
    quote_grounding_ok = True

    if authored_fields:
        non_trivial_authored = [
            k for k, v in authored_fields.items()
            if k not in {"status_reason"} and not _is_empty_val(v) and k not in missing_fields
        ]
        if non_trivial_authored and not raw_evidence:
            warnings.append({
                "code": "authored_answers_without_evidence_map",
                "message": f"Authored fields {non_trivial_authored} have no top-level answer.evidence map; attach anchor+quote per field.",
            })

    for fp, evs in raw_evidence.items():
        if not isinstance(evs, list):
            evs = [evs]
        norm_list: List[Dict[str, Any]] = []
        for idx, ev in enumerate(evs):
            if not isinstance(ev, dict):
                anchor_valid_ok = False
                must_fix.append({"code": "invalid_evidence_entry", "field": fp, "message": f"{fp}[{idx}] must be an object with anchor/quote."})
                continue
            anc = str(ev.get("anchor") or "").strip()
            quote = str(ev.get("quote") or "").strip()
            if not anc:
                anchor_valid_ok = False
                must_fix.append({"code": "missing_anchor", "field": fp, "message": f"{fp}[{idx}] is missing anchor."})
                continue
            if not quote:
                quote_grounding_ok = False
                must_fix.append({"code": "missing_quote", "field": fp, "message": f"{fp}[{idx}] ({anc}) is missing verbatim quote."})
                continue
            v = verify_quote(quote, anc, default_pid, store)
            if v.get("match") not in {"exact", "relocated", "fuzzy"}:
                quote_grounding_ok = False
                must_fix.append({
                    "code": "unverified_quote",
                    "field": fp,
                    "anchor": anc,
                    "message": f"{fp} quote did not verify against {anc} (match={v.get('match')}, sim={v.get('similarity', 0)}): {quote[:80]}",
                })
                continue
            pid = str(v.get("paper_id") or default_pid)
            eid = str(v.get("anchor") or anc)
            used_anc = f"{pid}:{eid}" if multi_paper else eid
            entry = store.get(pid, eid) or {}
            page = entry.get("page")
            bbox = entry.get("bbox")
            max_p = page_counts.get(pid, 1)
            if page is not None and (not isinstance(page, int) or page < 1 or page > max_p):
                anchor_valid_ok = False
                must_fix.append({"code": "invalid_pdf_page", "field": fp, "anchor": used_anc, "message": f"Invalid pdf_page {page} for {pid}."})
            if bbox is not None and not _valid_bbox(bbox):
                anchor_valid_ok = False
                must_fix.append({"code": "invalid_bbox", "field": fp, "anchor": used_anc, "message": f"Invalid bbox {bbox} on {used_anc}."})
            rec: Dict[str, Any] = {
                "paper_id": pid,
                "anchor": used_anc,
                "pdf_page": page,
                "printed_page": entry.get("printed_page"),
                "bbox": bbox,
                "section_id": entry.get("section_id"),
                "quote": quote,
                "match": v["match"],
            }
            if v.get("relocated_from"):
                rec["relocated_from"] = v["relocated_from"]
            norm_list.append(rec)
        verified_evidence[fp] = norm_list

    # Check 5 (run first so verified table cells can ground Check 4 numbers): Table cell quadruple verification
    table_checks_verified: List[Dict[str, Any]] = []
    table_quad_ok = True
    for tc in (answers.get("table_checks", []) if answers else []):
        if not isinstance(tc, dict):
            continue
        pid = str(tc.get("paper_id") or default_pid)
        doc = docs_by_pid.get(pid)
        if doc is None:
            table_quad_ok = False
            must_fix.append({"code": "table_check_unknown_paper", "message": f"Unknown paper_id '{pid}' in table_checks."})
            continue
        qres = query_cells(
            doc,
            table_id=tc.get("table") or tc.get("table_id"),
            page=tc.get("page"),
            row=tc.get("row"),
            column=tc.get("column"),
            value=tc.get("value"),
            offset=0,
            limit=5,
        )
        if qres.get("hits") and str(doc.get("source_file", "")).lower().endswith(".pdf"):
            try:
                readback_cells(qres)
            except Exception as exc:
                qres["readback_error"] = str(exc)
        hits = qres.get("hits", [])
        if not hits:
            table_quad_ok = False
            must_fix.append({
                "code": "table_check_mismatch",
                "message": f"Table quadruple not found: table={tc.get('table')!r}, row={tc.get('row')!r}, col={tc.get('column')!r}, val={tc.get('value')!r}",
            })
        else:
            top = hits[0]
            rb_ok = top.get("matches_original", True)
            if not rb_ok and top.get("original_text"):
                rb_ok = normalize_text(str(top["value"])) in normalize_text(str(top["original_text"]))
            table_checks_verified.append({
                "paper_id": pid,
                "table_id": top["table_id"],
                "table_label": top["table_label"],
                "row_label": top["row_label"],
                "column_path": top["column_path"],
                "value": top["value"],
                "pdf_page": top["pdf_page"],
                "bbox": top["bbox"],
                "matches_original": bool(rb_ok),
                "original_text": top.get("original_text"),
            })

    verified_table_texts = [
        f"{t['value']} {t.get('original_text') or ''}"
        for t in table_checks_verified
        if t.get("matches_original", True)
    ]

    # Check 4: Numeric & SI unit grounding across authored fields & derived_values
    numeric_unit_ok = True
    derived_list = list(answers.get("derived_values", [])) if answers else []
    derived_by_field: Dict[str, List[str]] = {}
    for dv in derived_list:
        if not isinstance(dv, dict):
            continue
        df = str(dv.get("field") or "").lstrip("/")
        dval = str(dv.get("value") or "")
        inputs = dv.get("inputs") or []
        in_texts = []
        for inp in inputs:
            if isinstance(inp, dict) and inp.get("anchor") and inp.get("quote"):
                iv = verify_quote(str(inp["quote"]), str(inp["anchor"]), default_pid, store)
                if iv.get("match") not in {"exact", "relocated", "fuzzy"}:
                    numeric_unit_ok = False
                    must_fix.append({"code": "unverified_derived_input", "field": df, "message": f"Derived input quote failed for {df}: {inp['quote'][:60]}"})
                else:
                    in_texts.append(str(inp["quote"]))
        if dval:
            derived_by_field.setdefault(df, []).append(dval)

    for fp, evs in verified_evidence.items():
        field_key = fp.lstrip("/").split("/")[0]
        if field_key not in authored_fields:
            continue
        val_txt = _flatten_strings(authored_fields[field_key])
        if not val_txt.strip():
            continue
        has_tab_ref = any(e.get("anchor", "").split(":")[-1].startswith("tab_") for e in evs)
        ev_texts = [e["quote"] for e in evs] + derived_by_field.get(fp.lstrip("/"), [])
        if has_tab_ref:
            ev_texts.extend(verified_table_texts)
        missing_nums = check_numbers(val_txt, ev_texts)
        if missing_nums:
            numeric_unit_ok = False
            warnings.append({
                "code": "ungrounded_number_in_answer",
                "field": fp,
                "numbers": missing_nums,
                "message": f"Numbers {missing_nums} in '{fp}' were not found verbatim in cited quotes or derived_values.",
            })
        unit_issues = check_units(val_txt, [e["quote"] for e in evs])
        for ui in unit_issues:
            numeric_unit_ok = False
            must_fix.append({
                "code": "unit_or_dimension_conflict",
                "field": fp,
                "message": f"Unit mismatch in '{fp}': {ui}",
            })
        for e in evs:
            for nw in check_negation_and_hedge(val_txt, e["quote"]):
                warnings.append({"code": "polarity_or_hedge_caution", "field": fp, "message": nw})

    # Check 6: Document structure & recall completeness
    struct_ok = bool(papers_meta) and all(
        (p.get("status") in {"refused", "unverifiable"})
        or (
            bool(p.get("title"))
            and (len(p.get("outline", [])) > 0 or p.get("page_count", 0) <= 1)
            and (p.get("independent_pypdf_recall") is None or p["independent_pypdf_recall"] >= 0.85)
        )
        for p in papers_meta
    )
    for p in papers_meta:
        rec = p.get("independent_pypdf_recall")
        if rec is not None and rec < 0.85:
            warnings.append({
                "code": "low_pypdf_recall",
                "paper_id": p["paper_id"],
                "message": f"{p['paper_id']} independent_pypdf_recall={rec:.2%} (< 85%).",
            })

    # Check 7: Deterministic parse_status vs case_status
    parse_status = meta.get("parse_status", "partial")
    all_unreadable = (
        not papers_meta
        or all(p.get("status") in {"refused", "unverifiable", "failed"} for p in papers_meta)
        or not index_entries
    )
    has_missing_req = bool(missing_fields & req_fields)
    if parse_status == "refused":
        case_status = "refused"
        overall_status = pick_status_value(contract, "unable")
        status_reason = (answers or {}).get("status_reason") or "Input PDF is encrypted or unreadable."
    elif all_unreadable:
        case_status = "blocked"
        overall_status = pick_status_value(contract, "unable")
        status_reason = (answers or {}).get("status_reason") or "No readable text layer extracted; see uncertainties."
    elif must_fix:
        case_status = "incomplete"
        overall_status = pick_status_value(contract, "partial")
        status_reason = f"{len(must_fix)} blocking verification item(s) must be resolved."
    elif has_missing_req or parse_status == "partial" or (answers and answers.get("case_status") in {"partial", "blocked"}):
        case_status = "blocked" if (has_missing_req and not authored_fields) else "partial"
        overall_status = pick_status_value(contract, "partial")
        status_reason = (answers or {}).get("status_reason") or "Partial result with documented boundaries/uncertainties."
    else:
        case_status = "complete"
        overall_status = pick_status_value(contract, "success")
        status_reason = (answers or {}).get("status_reason") or "All contract fields and evidence verified against source documents."

    check7_status = (
        overall_status in {"success", "partial", "unverifiable", "refused", "completed", "incomplete", "blocked", "unable"}
        and not (all_unreadable and case_status == "complete")
        and not (must_fix and case_status == "complete")
    )

    checks_map = {
        "contract_schema_compliance": check1_contract,
        "provenance_anchors_valid": anchor_valid_ok,
        "verbatim_quote_grounding": quote_grounding_ok,
        "numeric_and_unit_grounding": numeric_unit_ok,
        "table_cell_quadruple_verification": table_quad_ok,
        "document_structure_completeness": struct_ok,
        "status_and_uncertainty_honesty": check7_status,
    }
    verification = {
        "passed": all(checks_map.values()) and len(must_fix) == 0,
        "checks": checks_map,
        "must_fix": must_fix,
        "warnings": warnings,
        "metrics": {
            "paper_count": len(papers_meta),
            "verified_evidence_count": sum(len(v) for v in verified_evidence.values()),
            "verified_table_checks": len(table_checks_verified),
            "total_sections": len(all_sections),
            "total_tables": len(all_tables_compact),
            "total_figures": len(all_figures),
            "total_display_equations": len(all_display_eqs),
            "total_references": len(all_references),
        },
    }

    combined_uncertainties: List[Dict[str, Any]] = list(meta.get("uncertainties", []))
    for p in papers_meta:
        for w in p.get("warnings", []):
            combined_uncertainties.append({"paper_id": p["paper_id"], **w})
    if answers:
        for u in answers.get("uncertainties", []):
            combined_uncertainties.append(u if isinstance(u, dict) else {"code": "agent_note", "message": str(u)})

    copied_artifacts = _copy_parsed_artifacts(papers_meta, out_dir)
    flat_verified_ev = [
        {"field": fp, **rec}
        for fp, ev_list in verified_evidence.items()
        for rec in ev_list
    ]
    compact_fallback_ev = [
        {k: v for k, v in e.items() if k != "excerpt"}
        for e in compact_evidence_catalog[:60]
    ]
    for dek in deferred_evidence_keys:
        if dek not in specs and dek not in authored_fields:
            continue
        spec = specs.get(dek)
        if not _is_empty_val(authored_fields.get(dek)):
            continue
        if flat_verified_ev:
            cand = verified_evidence if (spec is None or field_conforms(spec, verified_evidence, contract)) else flat_verified_ev
            if spec is None or field_conforms(spec, cand, contract):
                result[dek] = cand
        elif compact_fallback_ev and (spec is None or field_conforms(spec, compact_fallback_ev, contract)):
            result[dek] = compact_fallback_ev

    if not closed:
        result["case_id"] = case_id
        result["status"] = overall_status
        enrichments = {
            "parse_status": parse_status,
            "case_status": case_status,
            "status_reason": status_reason,
            "document_structure": doc_struct,
            "uncertainties": combined_uncertainties,
            "verification": verification,
            "change_log_summary": dict(change_counts),
            "artifacts": {"parsed": copied_artifacts, "report_md": "parsed_report.md"},
        }
        if verified_evidence:
            enrichments["answer_evidence"] = verified_evidence
        if table_checks_verified:
            enrichments["table_checks"] = table_checks_verified
        if derived_list:
            enrichments["derived_values"] = derived_list
        if missing_info:
            enrichments["missing_information"] = missing_info
        if all_advisories:
            enrichments["parse_advisories"] = all_advisories

        for ek, ev in enrichments.items():
            existing_empty = _is_empty_val(result.get(ek))
            conforms = (ek not in specs) or field_conforms(specs[ek], ev, contract)
            if existing_empty and conforms:
                result[ek] = ev
            elif ek in specs and not conforms:
                result[f"skill_{ek}"] = ev
        write_json_atomic(out_dir / "result.json", result)
        report_md = _render_report_md(result, papers_meta)
    else:
        allowed = set(contract["properties"].keys())
        if "case_id" in allowed:
            result["case_id"] = case_id
        if "status" in allowed:
            result["status"] = overall_status
        published = {k: v for k, v in result.items() if k in allowed}
        manifest_payload = {
            **result,
            "case_id": case_id,
            "status": overall_status,
            "parse_status": parse_status,
            "case_status": case_status,
            "status_reason": status_reason,
            "document_structure": doc_struct,
            "answer_evidence": verified_evidence,
            "table_checks": table_checks_verified,
            "derived_values": derived_list,
            "missing_information": missing_info,
            "uncertainties": combined_uncertainties,
            "parse_advisories": all_advisories,
            "verification": verification,
            "change_log_summary": dict(change_counts),
            "artifacts": {"parsed": copied_artifacts, "report_md": "parsed_report.md"},
        }
        write_json_atomic(out_dir / "parse_manifest.json", manifest_payload)
        write_json_atomic(out_dir / "result.json", published)
        report_md = _render_report_md(manifest_payload, papers_meta)

    write_text_lf(out_dir / "parsed_report.md", report_md)

    summary = {
        "case_id": case_id,
        "status": overall_status,
        "parse_status": parse_status,
        "case_status": case_status,
        "passed": verification["passed"],
        "checks": checks_map,
        "must_fix_count": len(must_fix),
        "must_fix": must_fix[:10],
        "warnings_count": len(warnings),
        "warnings": warnings[:10],
        "result_path": str(out_dir / "result.json"),
        "result_bytes": (out_dir / "result.json").stat().st_size,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary, (0 if not must_fix else 1)


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify document parsing answers & publish compact judge-ready result.json.")
    parser.add_argument("--case", default="/input/case.json", help="Case JSON path (default /input/case.json)")
    parser.add_argument("--work", default="/app/work/r01", help="Work directory from prepare.py (default /app/work/r01)")
    parser.add_argument("--out", default="/app/output", help="Output directory (default /app/output)")
    parser.add_argument("--answers", default=None, help="Optional explicit answer.json path")
    parser.add_argument("--strict", action="store_true", help="Exit with code 1 if any MUST_FIX item remains")
    args = parser.parse_args()

    _, code = run_finalize(
        Path(args.case),
        Path(args.work),
        Path(args.out),
        answers_path=Path(args.answers) if args.answers else None,
    )
    return code if args.strict else 0


if __name__ == "__main__":
    raise SystemExit(main())
