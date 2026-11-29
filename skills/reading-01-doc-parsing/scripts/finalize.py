#!/usr/bin/env python3
"""Deterministic 7-check verifier and judge-ready publisher for reading-01-doc-parsing."""

from __future__ import annotations

import argparse
import ast
import math
import operator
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
        skip = {"evidence", "anchor", "bbox", "page", "pdf_page", "printed_page", "row", "col", "reading_order", "order", "table_id", "caption_anchor", "section_id"}
        return " ".join(_flatten_strings(v) for k, v in val.items() if k not in skip)
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return str(val)
    return ""


def _answer_value(fields: dict, pointer: str):
    """Resolve a JSON Pointer, including nested array entries, before checking its evidence."""
    current = fields
    for token in pointer.lstrip("/").split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(current, list) and token.isdigit() and int(token) < len(current):
            current = current[int(token)]
        elif isinstance(current, dict) and token in current:
            current = current[token]
        else:
            return None
    return current


def _arithmetic_matches(formula, value, input_quotes, rounding=None):
    """Recompute numeric differences, products and ratios from quoted source operands."""
    operations = {ast.Add: operator.add, ast.Sub: operator.sub,
                  ast.Mult: operator.mul, ast.Div: operator.truediv}
    def number(node):
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            token = str(node.value)
            if check_numbers(token, input_quotes):
                raise ValueError("operand absent from cited inputs")
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and type(node.op) in (ast.USub, ast.UAdd):
            return -number(node.operand) if isinstance(node.op, ast.USub) else number(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in operations:
            return operations[type(node.op)](number(node.left), number(node.right))
        raise ValueError("unsupported operation")
    try:
        expression = str(formula).strip().replace("×", "*").replace("÷", "/").replace("−", "-")
        tree = ast.parse(expression, mode="eval")
        if not input_quotes or len(list(ast.walk(tree))) > 80:
            return False
        result = number(tree.body)
        if rounding is not None:
            if not isinstance(rounding, int) or not 0 <= rounding <= 15:
                return False
            result = round(result, rounding)
        claimed = float(str(value).strip().rstrip("%"))
        return math.isfinite(result) and math.isclose(result, claimed, rel_tol=1e-10, abs_tol=1e-12)
    except (ValueError, SyntaxError, RecursionError, ArithmeticError):
        return False


def _mismatched_row_cells(value, checked):
    """Match named fields in a row-shaped answer to that exact row and headed column."""
    if isinstance(value, list):
        return [issue for item in value for issue in _mismatched_row_cells(item, checked)]
    if not isinstance(value, dict):
        return []
    norm = lambda text: re.sub(r"[^\w]+|_", "", str(text).casefold())
    row_label = norm(value.get("row_label") or "")
    columns = {norm(c["column_path"]): c for c in checked if norm(c["row_label"]) == row_label}
    issues = []
    for key, answer in value.items():
        cell = columns.get(norm(key))
        if cell and not isinstance(answer, (dict, list)) and check_numbers(str(answer), [str(cell["value"])]):
            issues.append(f"{cell['row_label']} / {cell['column_path']} = {cell['value']}, got {answer}")
        if isinstance(answer, (dict, list)):
            issues.extend(_mismatched_row_cells(answer, checked))
    return issues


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
            "equations_count": len(p.get("equations", [])),
            "equations_summary": p.get("equations", [])[:25],
            "inline_formula_count": p.get("inline_formula_count", 0),
            "references_count": p.get("references_count", 0),
            "references_pages": p.get("references_pages", []),
            "headers_footers_count": p.get("headers_footers_count", 0),
            "footnotes_count": len(doc.get("footnotes", [])) or p.get("footnotes_count", 0),
            "footnotes_preview": [
                {"page": fn.get("page"), "bbox": fn.get("bbox"), "text": (fn.get("text") or "")[:180]}
                for fn in (doc.get("footnotes") or [])[:15]
            ],
            "marginalia_count": p.get("marginalia_count", 0),
            "independent_pypdf_recall": p.get("independent_pypdf_recall"),
            "anomalies": doc.get("diagnostics", {}).get("anomalies", []),
        }
    return struct


def _render_tables_md_fallback(doc: Dict[str, Any]) -> str:
    tables = doc.get("tables", [])
    if not tables:
        return "# Extracted Tables\n\n(No tables extracted.)\n"
    parts: List[str] = ["# Extracted Tables", ""]
    for tab in tables:
        cap = str(tab.get("caption") or tab.get("label") or tab.get("table_id") or "table")
        parts.append(f"## {tab.get('table_id')}: {cap} (Pages {tab.get('pages')})")
        if tab.get("markdown"):
            parts.append(str(tab["markdown"]).strip())
        elif tab.get("is_image_table"):
            parts.append(f"- **Status:** `{tab.get('status')}` (raster image table)")
            if tab.get("crop_path"):
                parts.append(f"- **Crop:** `{tab['crop_path']}`")
            if tab.get("ocr_text"):
                parts.append(f"- **OCR preview:** {tab['ocr_text']}")
        parts.append("")
    return "\n".join(parts).rstrip() + "\n"


def _copy_parsed_artifacts(
    papers_meta: List[Dict[str, Any]],
    docs_by_pid: Dict[str, Dict[str, Any]],
    out_dir: Path,
) -> Tuple[Dict[str, Dict[str, str]], Dict[str, str]]:
    parsed_root = out_dir / "parsed"
    artifacts: Dict[str, Dict[str, str]] = {}
    crop_rel_map: Dict[str, str] = {}
    basename_paths = {}
    for p in papers_meta:
        pid = p["paper_id"]
        doc_json = Path(p.get("document_json") or "")
        src_dir = doc_json.parent
        if not src_dir.is_dir():
            continue
        dst_dir = parsed_root / pid
        dst_dir.mkdir(parents=True, exist_ok=True)
        copied: Dict[str, str] = {}
        for fname in ("document_summary.json", "full_text.md", "tables.json", "tables.html", "tables.md", "formulas.json"):
            sf = src_dir / fname
            if sf.is_file():
                shutil.copy2(sf, dst_dir / fname)
                copied[fname.replace(".", "_")] = f"parsed/{pid}/{fname}"
        if "tables_md" not in copied and pid in docs_by_pid:
            write_text_lf(dst_dir / "tables.md", _render_tables_md_fallback(docs_by_pid[pid]))
            copied["tables_md"] = f"parsed/{pid}/tables.md"
        crops_src = src_dir / "crops"
        if crops_src.is_dir():
            crop_files = list(crops_src.glob("*.png"))
            if crop_files:
                crops_dst = dst_dir / "crops"
                crops_dst.mkdir(parents=True, exist_ok=True)
                for cf in crop_files:
                    shutil.copy2(cf, crops_dst / cf.name)
                    rel = f"parsed/{pid}/crops/{cf.name}"
                    basename_paths.setdefault(cf.name, []).append(rel)
                    crop_rel_map[f"{pid}/crops/{cf.name}"] = rel
                    crop_rel_map[str(cf)] = rel
                    crop_rel_map[cf.as_posix()] = rel
                copied["crops_dir"] = f"parsed/{pid}/crops"
                # A supplementary Markdown/JSON file resolves its clips relative to its own folder.
                for artifact in (dst_dir / Path(v).name for k, v in copied.items()
                                 if k != "crops_dir" and v.endswith((".md", ".json", ".html"))):
                    text = artifact.read_text(encoding="utf-8")
                    for cf in crop_files:
                        local = f"crops/{cf.name}"
                        for ref in {str(cf), cf.as_posix(), str(cf).replace(chr(92), chr(92)*2)}:
                            text = text.replace(ref, local)
                    write_text_lf(artifact, text)
        artifacts[pid] = copied
    crop_rel_map.update({k: v[0] for k, v in basename_paths.items() if len(v) == 1})
    return artifacts, crop_rel_map


def _relativize_crop_items(items, crop_rel_map):
    if isinstance(items, list):
        for item in items:
            _relativize_crop_items(item, crop_rel_map)
    elif isinstance(items, dict):
        for key, val in items.items():
            if key in {"crop_path", "image_path"} and isinstance(val, str) and val:
                path = val.replace(chr(92), "/")
                parts = path.split("/")
                qualified = "/".join(parts[-3:])
                local = crop_rel_map.get(path) or crop_rel_map.get(qualified)
                if not local and items.get("paper_id"):
                    local = crop_rel_map.get(f"{items['paper_id']}/crops/{parts[-1]}")
                if local or parts[-1] in crop_rel_map:
                    items[key] = local or crop_rel_map[parts[-1]]
            elif isinstance(val, (list, dict)):
                _relativize_crop_items(val, crop_rel_map)


def _preview_val(val: Any, limit: int = 240) -> str:
    txt = val if isinstance(val, str) else json.dumps(val, ensure_ascii=False)
    txt = re.sub(r"\s+", " ", txt).strip().replace("|", "\\|")
    return (txt[:limit] + "...") if len(txt) > limit else txt


def _render_report_md(
    result: Dict[str, Any],
    papers_meta: List[Dict[str, Any]],
    *,
    authored_fields: Dict[str, Any],
    verified_evidence: Dict[str, List[Dict[str, Any]]],
    table_checks_verified: List[Dict[str, Any]],
    derived_list: List[Dict[str, Any]],
    missing_info: List[Dict[str, Any]],
    combined_uncertainties: List[Dict[str, Any]],
    copied_artifacts: Dict[str, Dict[str, str]],
    doc_struct: Dict[str, Any],
    all_footnotes: List[Dict[str, Any]],
) -> str:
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

    if ver.get("warnings"):
        lines.append("### Warnings")
        for w in ver["warnings"]:
            lines.append(f"- **[{w.get('code')}]** {w.get('message')}")
        lines.append("")

    if authored_fields:
        lines.append("## Authored Answers & Key Outputs")
        lines.append("| Field | Output Preview |")
        lines.append("|---|---|")
        for k, v in authored_fields.items():
            lines.append(f"| `{k}` | {_preview_val(v, 280)} |")
        lines.append("")

    if verified_evidence:
        lines.append("## Provenance & Verbatim Evidence Citations")
        lines.append("| Field | Paper | Anchor | Page | BBox | Match | Verbatim Quote |")
        lines.append("|---|---|---|---:|---|---|---|")
        for fp, ev_list in verified_evidence.items():
            for ev in ev_list:
                pg = f"p.{ev.get('pdf_page')}" + (f" (printed {ev['printed_page']})" if ev.get("printed_page") else "")
                if ev.get("native_locator"):
                    pg = _preview_val(ev["native_locator"], 100)
                elif ev.get("span_anchors"):
                    pg = ", ".join(f"p.{span['pdf_page']} {span['anchor']} {span['bbox']}" for span in ev["span_anchors"])
                lines.append(
                    f"| `{fp}` | `{ev.get('paper_id')}` | `{ev.get('anchor')}` | {pg} | `{ev.get('bbox')}` | `{ev.get('match')}` | {_preview_val(ev.get('quote', ''), 140)} |"
                )
        lines.append("")

    if table_checks_verified:
        lines.append("## Verified Table Cell Readbacks")
        lines.append("| Paper | Table | Row | Column | Value | Page | Readback |")
        lines.append("|---|---|---|---|---|---:|---|")
        for tc in table_checks_verified:
            place = f"p.{tc['pdf_page']}" if tc.get("pdf_page") else _preview_val(tc.get("native_locator", {}), 100)
            method = ("source table" if tc.get("method") == "source_table"
                      else ("PDF verified" if tc.get("matches_original") else "PDF mismatch"))
            lines.append(
                f"| `{tc.get('paper_id')}` | {tc.get('table_label')} (`{tc.get('table_id')}`) | {_preview_val(tc.get('row_label', ''), 50)} | "
                f"{_preview_val(tc.get('column_path', ''), 50)} | `{tc.get('value')}` | {place} | `{method}` |"
            )
        lines.append("")

    if derived_list:
        lines.append("## Derived Calculations")
        for dv in derived_list:
            lines.append(f"- `{dv.get('field')}` = `{dv.get('value')}` (formula: `{dv.get('formula')}`)")
        lines.append("")

    lines.append("## Document Structure & Parsed Artifacts")
    for p in papers_meta:
        pid = p["paper_id"]
        st = doc_struct.get(pid, {})
        arts = copied_artifacts.get(pid, {})
        fn_cnt = st.get("footnotes_count", 0)
        lines.append(
            f"- **{pid}** (`{Path(p.get('source_file') or '').name}`): {st.get('title') or p.get('title')} — "
            f"{p.get('page_count')} pages, {len(p.get('outline', []))} sections, {len(p.get('tables', []))} tables, "
            f"{len(p.get('figures', []))} figures, {len(p.get('equations', []))} display eqs, "
            f"{fn_cnt} footnotes, {p.get('references_count', 0)} refs, recall=`{p.get('independent_pypdf_recall')}`"
        )
        if arts:
            links = [f"[{k}]({v})" for k, v in arts.items() if k != "crops_dir"]
            if arts.get("crops_dir"):
                links.append(f"`crops/`: `{arts['crops_dir']}/`")
            lines.append(f"  - Artifacts: {' | '.join(links)}")
    lines.append("")

    if all_footnotes:
        lines.append("## Extracted Footnotes Preview")
        for fn in all_footnotes[:15]:
            lines.append(f"- `{fn.get('paper_id', 'paper_1')}` p.{fn.get('page')} (`{fn.get('bbox')}`): {_preview_val(fn.get('text', ''), 180)}")
        lines.append("")

    if missing_info or combined_uncertainties:
        lines.append("## Missing Information, Anomalies & Manual Takeover")
        for m in missing_info:
            crop = m.get("crop_path") or m.get("image_path")
            if crop:
                lines.append(f"- [Inspect missing field image]({crop})")
            lines.append(f"- **Missing [`{m.get('field', '?')}`] ({m.get('reason', 'not_reported')})**: {m.get('detail') or json.dumps(m, ensure_ascii=False)}")
        for u in combined_uncertainties:
            code = u.get("code", "uncertainty")
            pages = u.get("pages")
            crop = u.get("crop_path") or u.get("image_path")
            hint = ""
            if code == "encrypted_pdf":
                hint = " -> Manual takeover: supply decryption password or an unlocked copy of the PDF; never guess contents."
            elif code == "image_based_table":
                hint = (f" -> Manual takeover: [inspect image]({crop}) at bbox {u.get('bbox')}." if crop
                        else " -> Manual takeover: inspect the table in the source PDF on the indicated page.")
            elif code in {"scanned_no_text", "ocr_unavailable", "garbled_font_cid"}:
                hint = f" -> Manual takeover: review rendered page image `{crop or f'pages {pages}'}` or run local OCR."
            lines.append(f"- **[{code}]** (pages={pages}): {u.get('message', '')}{hint}")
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
    all_footnotes: List[Dict[str, Any]] = []
    all_headers_footers: List[Dict[str, Any]] = []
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
        for sec in (p.get("outline") or doc.get("sections", [])):
            cs = dict(sec)
            if multi_paper:
                cs["paper_id"] = pid
            all_sections.append(cs)
        for fn in doc.get("footnotes", []):
            cfn = dict(fn)
            if multi_paper:
                cfn["paper_id"] = pid
            all_footnotes.append(cfn)
        for hf in doc.get("headers_footers", []):
            chf = dict(hf)
            if multi_paper:
                chf["paper_id"] = pid
            all_headers_footers.append(chf)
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

    formulas_obj = {
        "display_equations": all_display_eqs,
        "inline_formula_spans": all_inline_eqs,
        "stats": {
            "display_count": len(all_display_eqs),
            "inline_block_count": len(all_inline_eqs),
            "complex_2d_count": sum(1 for e in all_display_eqs if e.get("has_complex_2d_layout")),
        },
    }
    catalog: Dict[str, Any] = {
        "case_id": case_id,
        "title": primary_meta.get("title"),
        "authors": primary_meta.get("authors", []),
        "affiliations": primary_meta.get("affiliations", []),
        "abstract": primary_meta.get("abstract"),
        "keywords": primary_meta.get("keywords", []),
        "metadata": primary_meta,
        "sections": all_sections,
        "parsed_sections": all_sections,
        "tables": all_tables_compact,
        "parsed_tables": all_tables_compact,
        "extracted_tables": all_tables_compact,
        "figures": all_figures,
        "formulas": formulas_obj,
        "extracted_formulas": all_display_eqs,
        "display_equations": all_display_eqs,
        "equations": all_display_eqs,
        "references": all_references,
        "bibliography": all_references,
        "footnotes": all_footnotes,
        "headers_footers": all_headers_footers,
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
            if k in {"case_id", "status", "parse_status", "case_status", "verification", "artifacts", "change_log_summary"}:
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
            if v.get("match") not in {"exact", "relocated"}:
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
            if not str(docs_by_pid.get(pid, {}).get("source_file", "")).lower().endswith(".pdf"):
                native = entry.get("native_locator") or {"anchor": eid}
                if bbox and str(docs_by_pid[pid].get("source_file")).lower().endswith((".md", ".txt")):
                    native = {**native, "line_range": [int(bbox[1]), int(bbox[3])]}
                rec.update(native_locator=native, pdf_page=None, printed_page=None, bbox=None)
            if v.get("span_anchors"):
                rec["span_anchors"] = [
                    {"paper_id": pid, "anchor": f"{pid}:{anchor}" if multi_paper else anchor,
                     "pdf_page": (store.get(pid, anchor) or {}).get("page"),
                     "bbox": (store.get(pid, anchor) or {}).get("bbox")}
                    for anchor in v["span_anchors"]
                ]
            if entry.get("kind") == "footnote" and entry.get("source_spans"):
                rec["span_anchors"] = [
                    {"paper_id": pid, "anchor": f"{pid}:{span['block_id']}" if multi_paper else span['block_id'],
                     "pdf_page": span["page"], "bbox": span["bbox"]} for span in entry["source_spans"]
                ]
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
        if not all(tc.get(key) is not None and str(tc[key]).strip() for key in ("row", "column", "value")) or not (tc.get("table") or tc.get("table_id")):
            table_quad_ok = False
            must_fix.append({"code": "table_check_incomplete", "message": "Specify table, row, column and value."})
            continue
        qres = query_cells(
            doc,
            table_id=tc.get("table") or tc.get("table_id"),
            page=tc.get("page"),
            row=tc.get("row"),
            column=tc.get("column"),
            value=str(tc["value"]),
            offset=0,
            limit=5,
        )
        if qres.get("hits") and str(doc.get("source_file", "")).lower().endswith(".pdf"):
            try:
                readback_cells(qres)
            except Exception as exc:
                qres["readback_error"] = str(exc)
        hits = qres.get("hits", [])
        if qres.get("total_matches") != 1 or not hits:
            table_quad_ok = False
            must_fix.append({
                "code": "table_check_mismatch",
                "message": f"Table quadruple must identify one cell: table={tc.get('table')!r}, row={tc.get('row')!r}, col={tc.get('column')!r}, val={tc.get('value')!r}",
            })
        else:
            top = hits[0]
            is_pdf = str(doc.get("source_file", "")).lower().endswith(".pdf")
            rb_ok = top.get("matches_original", not is_pdf)
            if not rb_ok:
                table_quad_ok = False
                must_fix.append({"code": "table_readback_failed", "paper_id": pid, "field": tc.get("field"),
                                 "message": f"Original page {top['pdf_page']} at {top['bbox']} does not confirm {top['value']!r}."})
            native_location = {}
            if not is_pdf:
                table = next(t for t in doc["tables"] if t["table_id"] == top["table_id"])
                cell = next((c for c in table.get("cells", []) if c["row"] == top["row"] and c["col"] == top["col"]), {})
                native_location = dict(cell.get("native_locator") or {"table_id": top["table_id"], "row": top["row"], "column": top["col"]})
                if top.get("bbox") and str(doc.get("source_file")).lower().endswith((".md", ".txt")):
                    native_location["table_line_range"] = [int(top["bbox"][1]), int(top["bbox"][3])]
            table_checks_verified.append({
                "paper_id": pid,
                "table_id": top["table_id"],
                "table_label": top["table_label"],
                "row_label": top["row_label"],
                "column_path": top["column_path"],
                "value": top["value"],
                "pdf_page": top["pdf_page"] if is_pdf else None,
                "bbox": top["bbox"] if is_pdf else None,
                **({"native_locator": native_location} if native_location else {}),
                "matches_original": bool(rb_ok) if is_pdf else None,
                "original_text": top.get("original_text"),
                "method": "pdf_bbox_readback" if is_pdf else "source_table",
                **({"field": tc["field"]} if tc.get("field") else {}),
            })

    numeric_unit_ok = True
    derived_list = list(answers.get("derived_values", [])) if answers else []
    derived_by_field: Dict[str, List[str]] = {}
    for dv in derived_list:
        if not isinstance(dv, dict):
            numeric_unit_ok = False
            must_fix.append({"code": "invalid_derived_value", "message": "Calculation record must be an object."})
            continue
        df = str(dv.get("field") or "").lstrip("/")
        verified_inputs = []
        inputs = dv.get("inputs") or []
        for inp in inputs:
            if not isinstance(inp, dict) or not inp.get("anchor") or not inp.get("quote"):
                break
            match = verify_quote(str(inp["quote"]), str(inp["anchor"]), default_pid, store)
            if match.get("match") not in {"exact", "relocated"}:
                break
            verified_inputs.append(str(inp["quote"]))
        claimed_field = _answer_value(authored_fields, df)
        if (claimed_field is None or check_numbers(str(dv.get("value")), [_flatten_strings(claimed_field)])
                or len(verified_inputs) != len(inputs)
                or not _arithmetic_matches(dv.get("formula"), dv.get("value"), verified_inputs, dv.get("rounding"))):
            numeric_unit_ok = False
            must_fix.append({"code": "unverified_calculation", "field": df,
                             "message": "Check the field pointer, quoted operands, numeric formula and result."})
            continue
        dval = str(dv["value"])
        derived_by_field.setdefault(df, []).append(dval)

    for fp, evs in verified_evidence.items():
        fpath = fp.lstrip("/")
        value = _answer_value(authored_fields, fpath)
        if value is None:
            continue
        val_txt = _flatten_strings(value)
        if not val_txt.strip():
            continue
        # A value from another paper/table must not validate this answer.
        tables_cited = {(e["paper_id"], e["anchor"].split(":")[-1]) for e in evs}
        scoped_cells = [t for t in table_checks_verified if (t["method"] == "source_table" or t["matches_original"]) and
                     (t["paper_id"], t["table_id"]) in tables_cited and
                     str(t.get("field", fp)).lstrip("/") == fpath]
        for conflict in _mismatched_row_cells(value, scoped_cells):
            numeric_unit_ok = False
            must_fix.append({"code": "table_answer_mismatch", "field": fp, "message": conflict})
        ev_texts = [e["quote"] for e in evs] + [t["value"] for t in scoped_cells]
        for path, vals in derived_by_field.items():
            if path == fpath or path.startswith(fpath + "/"):
                ev_texts.extend(vals)
        missing_nums = check_numbers(val_txt, ev_texts)
        if missing_nums:
            numeric_unit_ok = False
            must_fix.append({
                "code": "ungrounded_number_in_answer",
                "field": fp,
                "numbers": missing_nums,
                "message": f"Numbers {missing_nums} in '{fp}' were not found verbatim in cited quotes or derived_values.",
            })
        unit_issues = check_units(val_txt, ev_texts)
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

    # Separate nested evidence pointers must not lend an unrelated sibling their support.
    covered = {fp.strip("/") for fp, entries in verified_evidence.items() if entries}
    covered.update(derived_by_field)
    def uncovered_claims(path, value):
        if path in covered or path in missing_fields:
            return
        if any(ref.startswith(path + "/") for ref in covered | missing_fields):
            if isinstance(value, (dict, list)):
                entries = value.items() if isinstance(value, dict) else enumerate(value)
                for key, child in entries:
                    pointer_key = str(key).replace("~", "~0").replace("/", "~1")
                    yield from uncovered_claims(f"{path}/{pointer_key}", child)
                return
        numbers = check_numbers(_flatten_strings(value), [])
        if numbers:
            yield path, numbers

    for name, val in authored_fields.items():
        if name in runtime_meta_fields or name in deferred_evidence_keys or (name in catalog and catalog[name] == val):
            continue
        for path, numbers in uncovered_claims(name, val):
            numeric_unit_ok = False
            must_fix.append({"code": "ungrounded_number_in_answer", "field": path, "numbers": numbers,
                             "message": f"Add a source anchor and quote for the numeric answer {path!r}."})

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
            "total_footnotes": len(all_footnotes),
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

    copied_artifacts, crop_rel_map = _copy_parsed_artifacts(papers_meta, docs_by_pid, out_dir)
    for issue in combined_uncertainties:
        if issue.get("code") != "image_based_table":
            continue
        matches = [t for t in docs_by_pid.get(issue.get("paper_id"), {}).get("tables", [])
                   if t.get("is_image_table") and (t["table_id"] == issue.get("table_id") or
                       re.search(rf"\b{re.escape(t['table_id'])}\b", issue.get("message", "")))]
        if len(matches) == 1:
            issue.update({k: matches[0][k] for k in ("table_id", "bbox", "crop_path") if matches[0].get(k)})
    _relativize_crop_items(result, crop_rel_map)
    _relativize_crop_items(doc_struct, crop_rel_map)
    _relativize_crop_items(missing_info, crop_rel_map)
    _relativize_crop_items(combined_uncertainties, crop_rel_map)
    _relativize_crop_items(all_advisories, crop_rel_map)
    compact_advisories = (
        all_advisories
        if len(all_advisories) <= 15
        else [
            *all_advisories[:12],
            {
                "code": "complex_2d_formula_summary",
                "severity": "info",
                "message": f"{len(all_advisories)} total complex 2D formula advisories; see parsed/<pid>/formulas.json & parsed/<pid>/crops/.",
            },
        ]
    )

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
        if compact_advisories:
            enrichments["parse_advisories"] = compact_advisories

        for ek, ev in enrichments.items():
            existing_empty = _is_empty_val(result.get(ek))
            conforms = (ek not in specs) or field_conforms(specs[ek], ev, contract)
            if (existing_empty or ek in runtime_meta_fields) and conforms:
                result[ek] = ev
            elif ek in specs and not conforms:
                result[f"skill_{ek}"] = ev
        write_json_atomic(out_dir / "result.json", result)
        report_md = _render_report_md(
            result,
            papers_meta,
            authored_fields=authored_fields,
            verified_evidence=verified_evidence,
            table_checks_verified=table_checks_verified,
            derived_list=derived_list,
            missing_info=missing_info,
            combined_uncertainties=combined_uncertainties,
            copied_artifacts=copied_artifacts,
            doc_struct=doc_struct,
            all_footnotes=all_footnotes,
        )
    else:
        allowed = set(contract["properties"].keys())
        if "case_id" in allowed:
            result["case_id"] = case_id
        if "status" in allowed:
            result["status"] = overall_status
        runtime_values = {"parse_status": parse_status, "case_status": case_status, "status_reason": status_reason,
                          "verification": verification, "change_log_summary": dict(change_counts),
                          "artifacts": {"parsed": copied_artifacts, "report_md": "parsed_report.md"}}
        result.update({k: v for k, v in runtime_values.items() if k in allowed})
        published = {k: v for k, v in result.items() if k in allowed}
        publication_issues = contract_issues(contract, published)
        if publication_issues:
            for issue in publication_issues:
                if issue not in must_fix:
                    must_fix.append(issue)
            verification["passed"] = False
            checks_map["contract_schema_compliance"] = False
            if case_status == "complete":
                case_status = "incomplete"
                overall_status = pick_status_value(contract, "partial")
                status_reason = "Final fields failed the declared output contract."
                for k, v in (("case_status", case_status), ("status", overall_status), ("status_reason", status_reason)):
                    if k in allowed:
                        published[k] = v
            # The sidecar retains full diagnostics even if the schema cannot express partial.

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
        report_md = _render_report_md(
            manifest_payload,
            papers_meta,
            authored_fields=authored_fields,
            verified_evidence=verified_evidence,
            table_checks_verified=table_checks_verified,
            derived_list=derived_list,
            missing_info=missing_info,
            combined_uncertainties=combined_uncertainties,
            copied_artifacts=copied_artifacts,
            doc_struct=doc_struct,
            all_footnotes=all_footnotes,
        )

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
