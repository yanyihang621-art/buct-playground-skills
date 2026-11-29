#!/usr/bin/env python3
"""Prepare scientific PDF/multi-format parsing artifacts, case_brief.md, index.json, and initial result.json."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from evidence import has_hedge, has_negation, section_title_map, source_elements
from ingest_source import CASE_FILE_KEYS, ingest_input
from output_contract import (
    build_skeleton,
    contract_specs,
    format_contract_tree,
    is_closed_contract,
    pick_status_value,
    required_contract_fields,
)
from pdf_utils import write_json_atomic, write_text_lf
from structured_sources import INLINE_KEYS
from validate_output import _independent_word_recall

_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)")
_ARXIV_RE = re.compile(r"\barXiv:\s*(\d{4}\.\d{4,5}(?:v\d+)?)\b", re.I)
_LIMIT_CUE_RE = re.compile(
    r"\b(?:limitation|limit(?:ed|s)?|drawback|future\s+work|not\s+reported|only\s+(?:on|produce|evaluate)|"
    r"fail(?:s|ed)?\s+to|outperform(?:s|ed)?\s+the\s+other|further\s+research|caveat|shortcoming)\b|"
    r"(?:局限|不足|未报告|仅在|未来工作)",
    re.I,
)
_SKIP_BRIEF_KEYS = {
    "case_id", "output_contract", "expected_output", "schema",
    *CASE_FILE_KEYS, *INLINE_KEYS,
}


def _file_sha256(path: Path) -> str:
    if not path.is_file():
        return ""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _extract_identifiers(doc: Dict[str, Any]) -> Dict[str, str]:
    meta = doc.get("metadata", {}) or {}
    # A citation in the abstract/body can name a different paper and year. Limit
    # inferred bibliographic metadata to the publication imprint and cover.
    imprint = [b.get("text") or "" for b in doc.get("blocks", [])
               if b.get("role") == "publication_notice" and (b.get("page") or 1) == 1]
    imprint += [h.get("text") or "" for h in doc.get("headers_footers", [])
                if (h.get("page") or 1) == 1]
    margins = [m.get("text") or "" for m in doc.get("marginalia", []) if (m.get("page") or 1) == 1]
    cover = []
    for block in doc.get("blocks", []):
        if (block.get("page") or 1) > 1 or block.get("role") in ("abstract", "heading", "reference"):
            break
        line = (block.get("text") or "").strip()
        if re.match(r"^(?:doi\s*:|https?://(?:dx\.)?doi\.org/|arxiv\s*:|published as |proceedings of |©)", line, re.I):
            cover.append(line)
    metadata_lines = imprint + margins + cover
    blob = "\n".join(metadata_lines)

    doi = str(meta.get("doi") or "").strip()
    match = _DOI_RE.search(blob)
    if not doi and match:
        doi = match.group(1).rstrip(".,;)]")
    arxiv_id = str(meta.get("arxiv_id") or "").strip()
    match = _ARXIV_RE.search(blob)
    if not arxiv_id and match:
        arxiv_id = match.group(1)

    version = str(meta.get("version") or "").strip()
    match = re.search(r"(v\d+)$", arxiv_id, re.I)
    if not version and match:
        version = match.group(1)

    year = str(meta.get("year") or "").strip()
    venue = str(meta.get("venue") or "").strip()
    publication = re.compile(r"(?:\b(?:published|accepted|conference|proceedings|copyright)\b|©)[^.;\n]{0,70}?"
                             r"(?<!\d)((?:19|20)\d{2})(?!\d)", re.I)
    for line in imprint + cover:
        match = publication.search(line)
        if match:
            year = year or match.group(1)
            if not venue and match.group(0).lower().startswith(("published", "proceedings", "conference")):
                venue = match.group(0)
            break
    if not year and arxiv_id:
        # The date printed next to a versioned stamp may be a later revision.
        # Use the first-deposit year encoded in the actual identifier.
        match = re.match(r"^(\d{2})(?:0[1-9]|1[0-2])\.\d{4,5}(?:v\d+)?$", arxiv_id, re.I)
        if match:
            year = str(2000 + int(match.group(1)))

    url = str(meta.get("url") or "").strip()
    return {
        "doi": doi,
        "arxiv_id": arxiv_id,
        "year": year,
        "version": version,
        "venue": venue,
        "url": url,
    }


def _export_paper_artifacts(pid: str, doc: Dict[str, Any], doc_json_path: Path, work_dir: Path) -> Dict[str, Any]:
    titles, outline = section_title_map(doc)
    meta = doc.get("metadata", {}) or {}
    title = (meta.get("title") or "").strip() or pid
    src_file = doc.get("source_file") or ""
    page_count = doc.get("diagnostics", {}).get("page_count", 0)
    ids = _extract_identifiers(doc)

    block_by_id = {b["block_id"]: b for b in doc.get("blocks", []) if b.get("block_id")}
    notes = doc.get("footnotes") or []
    note_blocks = {span.get("block_id") for note in notes
                   for span in note.get("source_spans", [note])}
    fig_caption_texts = {(b.get("text") or "").strip() for b in doc.get("blocks", []) if b.get("role") == "figure_caption"}

    lines: List[str] = [f"# {pid}: {title} (source: {Path(src_file).name}, {page_count} pages)", ""]
    if meta.get("authors"):
        lines.append(f"Authors: {', '.join(meta['authors'])}")
    if meta.get("affiliations"):
        lines.append(f"Affiliations: {'; '.join(meta['affiliations'][:4])}")
    meta_parts = [f"{k}={v}" for k, v in (
        ("year", ids["year"]), ("doi", ids["doi"]), ("arxiv", ids["arxiv_id"]),
        ("version", ids["version"]), ("venue", ids["venue"]),
    ) if v]
    if meta_parts:
        lines.append("Metadata: " + " | ".join(meta_parts))
    lines.append("")

    outline_lookup = {item["section_id"]: item for item in outline}
    sec_chars: Dict[str, int] = {}
    sec_tables: Dict[str, List[str]] = {}
    sec_figures: Dict[str, List[str]] = {}
    index_entries: List[Dict[str, Any]] = []
    signals: Dict[str, List[str]] = {"limitations": [], "negations": [], "hedges": []}
    cur_sec: Optional[str] = "__init__"

    table_map = {t["table_id"]: t for t in doc.get("tables", [])}
    for kind, eid, text, sec_id, page, bbox, native in source_elements(doc):
        clean_text = (text or "").replace("\x00", "?").strip()
        if not clean_text:
            continue
        sec_key = sec_id or "frontmatter"
        sec_title = titles.get(sec_key, "Frontmatter" if sec_key == "frontmatter" else sec_key)

        if kind == "table":
            sec_tables.setdefault(sec_key, []).append(eid)
        elif kind == "figure":
            sec_figures.setdefault(sec_key, []).append(eid)

        blk_info = block_by_id.get(eid, {}) if kind == "block" else {}
        role = blk_info.get("role") if kind == "block" else kind
        index_entries.append({
            "paper_id": pid,
            "anchor": eid,
            "kind": kind,
            "role": role,
            "page": page,
            "printed_page": blk_info.get("printed_page"),
            "section_id": sec_key,
            "section_title": sec_title,
            "text": clean_text,
            "bbox": bbox,
            "native_locator": native,
            **({"caption": table_map[eid].get("caption"), "pages": table_map[eid].get("pages", [])}
               if kind == "table" and eid in table_map else {}),
            "continuation_of": blk_info.get("continuation_of"),
            "continued_by": blk_info.get("continued_by"),
        })

        # Keep figure_text & publication_notice in index.json for provenance, skip from reader/*.md
        if kind == "block" and (role in {"figure_text", "publication_notice"} or eid in note_blocks):
            continue

        if kind == "block" and role not in {"reference", "heading", "title", "authors"}:
            snip = clean_text[:96].replace("\n", " ")
            if len(signals["limitations"]) < 10 and _LIMIT_CUE_RE.search(clean_text):
                signals["limitations"].append(f"[{eid} p.{page or '?'}] {snip}")
            if len(signals["negations"]) < 10 and has_negation(clean_text):
                signals["negations"].append(f"[{eid} p.{page or '?'}] {snip}")
            if len(signals["hedges"]) < 10 and has_hedge(clean_text):
                signals["hedges"].append(f"[{eid} p.{page or '?'}] {snip}")

        if kind == "figure" and clean_text in fig_caption_texts:
            continue

        if sec_key != cur_sec:
            cur_sec = sec_key
            info = outline_lookup.get(sec_key)
            if info and info.get("page_start"):
                ps, pe = info["page_start"], info.get("page_end") or info["page_start"]
                prange = f" [p{ps}–{pe}]" if pe != ps else f" [p{ps}]"
            elif page:
                prange = f" [p{page}]"
            else:
                prange = ""
            lines.append(f"## §{sec_key} {sec_title}{prange}")
            lines.append("")

        sec_chars[sec_key] = sec_chars.get(sec_key, 0) + len(clean_text)

        if kind == "block" and clean_text.lower() == sec_title.lower():
            continue

        if kind == "block":
            ftag = f" footnote p{page}" if role == "footnote" and page is not None else (" footnote" if role == "footnote" else "")
            lines.append(f"[{eid}{ftag}] {clean_text}")
        else:
            p_tag = f" p{page}" if page is not None else ""
            lines.append(f"[{eid}{p_tag}] {clean_text}")
        lines.append("")

    # A single PDF text block can contain several notes. Keep their original
    # block anchors for verification and expose the finer boxes to readers.
    if notes:
        lines.extend(["## Footnotes", ""])
    for ordinal, note in enumerate(notes, 1):
        bid = note.get("block_id")
        if not bid:
            continue
        spans = note.get("source_spans") or [note]
        location = ", ".join(f"{span.get('block_id', bid)} p{span.get('page', '?')}" for span in spans)
        marker = note.get("marker") or ""
        anchor = f"fn_{ordinal}"
        lines.append(f"[{anchor} footnote {marker} | {location}] {note.get('text', '')}")
        index_entries.append({"kind": "footnote", "role": "footnote", "anchor": anchor, "block_id": bid,
                              "paper_id": pid, "page": note.get("page"), "printed_page": note.get("printed_page"),
                              "marker": marker, "source_spans": spans, "bbox": note.get("bbox"),
                              "text": note.get("text", "")})

    # Also index marginal entries so find.py can inspect them.
    for hf_idx, hf in enumerate(doc.get("headers_footers", []), start=1):
        htxt = (hf.get("text") or "").strip()
        if htxt:
            index_entries.append({
                "paper_id": pid,
                "anchor": f"hf_{hf_idx}",
                "kind": "header_footer",
                "role": hf.get("role", "footer"),
                "page": hf.get("page"),
                "printed_page": hf.get("printed_page"),
                "section_id": "headers_footers",
                "section_title": "Headers & Footers",
                "text": htxt,
                "bbox": hf.get("bbox"),
            })

    reader_path = work_dir / "reader" / f"{pid}.md"
    write_text_lf(reader_path, "\n".join(lines).rstrip() + "\n")

    for item in outline:
        sid = item["section_id"]
        item["chars"] = sec_chars.get(sid, 0)
        if sec_tables.get(sid):
            item["tables"] = sec_tables[sid]
        if sec_figures.get(sid):
            item["figures"] = sec_figures[sid]
    if "frontmatter" in sec_chars and "frontmatter" not in outline_lookup:
        outline.insert(0, {
            "section_id": "frontmatter",
            "level": 1,
            "number": "",
            "title": "Frontmatter / Abstract",
            "page_start": 1,
            "page_end": 1,
            "chars": sec_chars["frontmatter"],
        })

    warnings: List[Dict[str, Any]] = []
    for u in doc.get("uncertainties", []):
        if isinstance(u, dict):
            warnings.append({"code": u.get("code"), "severity": u.get("severity"), "pages": u.get("pages", []), "message": u.get("message")})
    diag = doc.get("diagnostics", {}) or {}
    if diag.get("encrypted"):
        warnings.append({"code": "encrypted_pdf", "severity": "high", "pages": [], "message": "PDF is encrypted and unreadable without credentials."})
    if diag.get("corrupt"):
        warnings.append({"code": "corrupt_pdf", "severity": "high", "pages": [], "message": "PDF appears corrupt."})

    advisories = list(doc.get("advisories", []))
    recall = _independent_word_recall(Path(src_file), doc) if src_file.lower().endswith(".pdf") else None

    tables_summary = [
        {
            "table_id": t.get("table_id"),
            "label": t.get("label"),
            "pages": t.get("pages"),
            "bbox": t.get("bbox"),
            "bboxes_by_page": t.get("bboxes_by_page", {}),
            "section_id": t.get("section_id"),
            "caption": t.get("caption") or t.get("label"),
            "col_paths": t.get("col_paths", []),
            "n_rows": t.get("n_rows", 0),
            "n_cols": t.get("n_cols", 0),
            "is_cross_page_merged": bool(t.get("is_cross_page_merged")),
            "is_image_table": bool(t.get("is_image_table")),
            "crop_path": t.get("crop_path"),
            "status": t.get("status", "extracted"),
        }
        for t in doc.get("tables", [])
    ]
    figures_summary = [
        {
            "figure_id": f.get("figure_id"),
            "label": f.get("label"),
            "page": f.get("page"),
            "printed_page": f.get("printed_page"),
            "section_id": f.get("section_id"),
            "caption_bbox": f.get("caption_bbox"),
            "image_bbox": f.get("image_bbox"),
            "caption": (f.get("caption") or "")[:200],
        }
        for f in doc.get("figures", [])
    ]
    equations_summary = [
        {
            "eq_id": e.get("eq_id"),
            "label": e.get("label"),
            "page": e.get("page"),
            "printed_page": e.get("printed_page"),
            "section_id": e.get("section_id"),
            "bbox": e.get("bbox"),
            "structured_text": (e.get("structured_text") or "")[:180],
            "has_complex_2d_layout": bool(e.get("has_complex_2d_layout")),
            "crop_path": e.get("crop_path"),
        }
        for e in doc.get("formulas", {}).get("display_equations", [])
    ]
    refs = doc.get("references", [])
    ref_pages = sorted({int(r["page"]) for r in refs if r.get("page")})

    paper_meta = {
        "paper_id": pid,
        "title": title,
        "authors": meta.get("authors") or [],
        "affiliations": meta.get("affiliations") or [],
        "abstract": meta.get("abstract"),
        "keywords": meta.get("keywords") or [],
        "year": ids["year"] or "not_reported",
        "doi": ids["doi"] or "not_reported",
        "arxiv_id": ids["arxiv_id"] or "not_reported",
        "version": ids["version"] or "not_reported",
        "venue": ids["venue"] or "not_reported",
        "url": ids["url"] or "not_reported",
        "source_file": src_file,
        "sha256": _file_sha256(Path(src_file)) if src_file else "",
        "document_json": str(doc_json_path),
        "page_count": page_count,
        "status": doc.get("status", "partial"),
        "reader_path": str(reader_path),
        "outline": outline,
        "tables": tables_summary,
        "figures": figures_summary,
        "equations": equations_summary,
        "inline_formula_count": len(doc.get("formulas", {}).get("inline_formula_spans", [])),
        "references_count": len(refs),
        "references_pages": ref_pages,
        "headers_footers_count": len(doc.get("headers_footers", [])),
        "footnotes_count": len(doc.get("footnotes", [])),
        "marginalia_count": len(doc.get("marginalia", [])),
        "independent_pypdf_recall": recall,
        "signals": signals,
        "warnings": warnings,
        "advisories": advisories,
    }
    return {"meta": paper_meta, "index_entries": index_entries}


def _build_case_brief(
    case_id: str,
    case_data: Dict[str, Any],
    task_md_path: Optional[Path],
    contract: Any,
    papers_meta: List[Dict[str, Any]],
    global_uncertainties: List[Dict[str, Any]],
) -> str:
    lines: List[str] = [f"# Case Brief — {case_id}", ""]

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
    if contract:
        lines.append("")
        lines.append("<details><summary>Raw output_contract JSON</summary>")
        lines.append("")
        lines.append("```json")
        lines.append(json.dumps(contract, ensure_ascii=False, indent=2))
        lines.append("```")
        lines.append("</details>")
    lines.append("")

    lines.append(f"## 3. Parsed Document Structure ({len(papers_meta)})")
    for p in papers_meta:
        lines.append(f"### `{p['paper_id']}`: {p['title']}")
        lines.append(
            f"- Authors: {', '.join(p['authors']) or 'not_reported'} | Year: {p['year']} | "
            f"DOI: {p['doi']} | arXiv: {p['arxiv_id']} | Venue: {p['venue']}"
        )
        lines.append(
            f"- Source: `{p['source_file']}` | Pages: {p['page_count']} | Parse Status: `{p['status']}` | "
            f"pypdf recall: `{p['independent_pypdf_recall']}` | Reader: `{p['reader_path']}`"
        )
        lines.append(
            f"- Counts: sections={len(p['outline'])}, tables={len(p['tables'])}, figures={len(p['figures'])}, "
            f"display_eqs={len(p['equations'])}, references={p['references_count']}, "
            f"headers_footers={p['headers_footers_count']}, footnotes={p['footnotes_count']}"
        )
        if p["warnings"]:
            lines.append("- Parsing Warnings:")
            for w in p["warnings"]:
                lines.append(f"  - `[{w.get('code')}]` pages={w.get('pages')}: {w.get('message')}")
        if p["advisories"]:
            lines.append(f"- Advisories: {len(p['advisories'])} complex 2D formula crop(s) saved for visual check if needed.")
        if p["outline"]:
            lines.append("- Section Outline:")
            for sec in p["outline"]:
                ps = sec.get("page_start") or "?"
                pe = sec.get("page_end") or ps
                extras = []
                if sec.get("tables"):
                    extras.append("tables=" + ",".join(sec["tables"]))
                if sec.get("figures"):
                    extras.append("figures=" + ",".join(sec["figures"]))
                ext_s = f" [{'; '.join(extras)}]" if extras else ""
                lines.append(f"  - `{sec['section_id']}`: {sec['title']} (p.{ps}-{pe}, {sec.get('chars', 0)} chars){ext_s}")
        if p["tables"]:
            lines.append("- Tables:")
            for t in p["tables"]:
                cols = ", ".join(t["col_paths"][:8])
                lines.append(
                    f"  - `{t['table_id']}` ({t.get('label')}, p.{t['pages']}, §{t.get('section_id') or '?'}, "
                    f"{t['n_rows']}x{t['n_cols']}): {t['caption']} | cols=[{cols}]"
                )
        if p["figures"]:
            lines.append("- Figures:")
            for f in p["figures"]:
                lines.append(f"  - `{f['figure_id']}` (p.{f['page']}, §{f.get('section_id') or '?'}): {f['caption']}")
        sigs = p.get("signals") or {}
        if any(sigs.values()):
            lines.append("- Reading Signals (verify in reader before citing):")
            for label in ("limitations", "negations", "hedges"):
                for item in sigs.get(label, [])[:5]:
                    lines.append(f"  - `{label}`: {item}")
        lines.append("")

    if global_uncertainties:
        lines.append("## 4. Ingest Uncertainties")
        for u in global_uncertainties:
            lines.append(f"- `[{u.get('code')}]` {u.get('message')}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _compute_parse_status(papers_meta: List[Dict[str, Any]], global_uncertainties: List[Dict[str, Any]], all_unreadable: bool) -> str:
    if not papers_meta:
        return "failed"
    statuses = {p.get("status") for p in papers_meta}
    if statuses == {"refused"}:
        return "refused"
    if all_unreadable:
        return "unverifiable"
    if any(s in {"partial", "unverifiable", "refused", "failed"} for s in statuses) or global_uncertainties:
        return "partial"
    return "ok"


def _build_initial_checkpoint(
    case_id: str,
    contract: Any,
    parse_status: str,
    all_unreadable: bool,
    global_uncertainties: List[Dict[str, Any]],
    papers_meta: List[Dict[str, Any]],
) -> Dict[str, Any]:
    status_intent = "unable" if all_unreadable else "partial"
    skeleton = build_skeleton(contract, case_id, status_intent=status_intent)
    if not is_closed_contract(contract):
        skeleton["parse_status"] = parse_status
        skeleton["case_status"] = "refused" if parse_status == "refused" else ("blocked" if all_unreadable else "incomplete")
        skeleton["status"] = pick_status_value(contract, status_intent)
        skeleton["status_reason"] = (
            "input unreadable or missing; see uncertainties"
            if all_unreadable
            else "initial parsing complete; awaiting agent evidence synthesis and finalize.py verification"
        )
        if global_uncertainties:
            skeleton["uncertainties"] = global_uncertainties
        if papers_meta:
            skeleton["document_structure"] = {
                p["paper_id"]: {
                    "title": p["title"],
                    "authors": p["authors"],
                    "page_count": p["page_count"],
                    "parse_status": p["status"],
                }
                for p in papers_meta
            }
    elif isinstance(skeleton.get("uncertainties"), list) and global_uncertainties:
        props = (contract or {}).get("properties", {}) if isinstance(contract, dict) else {}
        u_items = (props.get("uncertainties") or {}).get("items", {}) if isinstance(props.get("uncertainties"), dict) else {}
        if isinstance(u_items, dict) and u_items.get("type") == "string":
            skeleton["uncertainties"] = [f"{u.get('code')}: {u.get('message')}" for u in global_uncertainties]
        else:
            skeleton["uncertainties"] = global_uncertainties
    return skeleton


def run_prepare(
    input_dir: Path,
    case_path: Path,
    work_dir: Path,
    out_dir: Path,
    ocr_mode: str = "auto",
    save_crops: bool = True,
    max_pages: Optional[int] = None,
    explicit_pdfs: Optional[Sequence[Path]] = None,
) -> Dict[str, Any]:
    t0 = time.monotonic()
    input_dir, case_path = input_dir.resolve(), case_path.resolve()
    work_dir, out_dir = work_dir.resolve(), out_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    case_data: Dict[str, Any] = {}
    if case_path.is_file():
        case_data = json.loads(case_path.read_text(encoding="utf-8-sig"))
    case_id = str(case_data.get("case_id") or "unknown_case")
    contract = case_data.get("output_contract")

    # Immediately write honest early skeleton before full PDF layout/OCR
    early_skeleton = _build_initial_checkpoint(case_id, contract, "pending", False, [], [])
    write_json_atomic(out_dir / "result.json", early_skeleton)

    # If --pdf was explicitly passed, ingest those files; otherwise discover all materials in input_dir + case.json
    if explicit_pdfs:
        resolved_pdfs = []
        base = case_path.parent if case_path.is_file() else input_dir
        for p in explicit_pdfs:
            cand = p if p.is_absolute() else (base / p)
            resolved_pdfs.append(cand.resolve())
        manifest: Dict[str, Any] = {"paper_count": 0, "papers": [], "uncertainties": []}
        from parse_pdf import run_parse_pipeline
        ing_dir = work_dir / "ingested" / "papers"
        for idx, pdf_p in enumerate(dict.fromkeys(resolved_pdfs), start=1):
            pid = f"paper_{idx}"
            p_out = ing_dir / pid
            doc = run_parse_pipeline(pdf_p, p_out, ocr_mode=ocr_mode, save_crops=save_crops, max_pages=max_pages)
            write_json_atomic(p_out / "document.json", doc)
            manifest["papers"].append({
                "paper_id": pid,
                "source_file": str(pdf_p),
                "title": doc.get("metadata", {}).get("title") or pdf_p.stem,
                "status": doc.get("status", "partial"),
                "page_count": doc.get("diagnostics", {}).get("page_count", 0),
                "document_json": str(p_out / "document.json"),
            })
        manifest["paper_count"] = len(manifest["papers"])
    else:
        manifest = ingest_input(
            input_dir,
            work_dir / "ingested",
            case_path=case_path if case_path.is_file() else None,
            ocr_mode=ocr_mode,
            save_crops=save_crops,
            max_pages=max_pages,
        )

    all_index: List[Dict[str, Any]] = []
    papers_meta: List[Dict[str, Any]] = []
    for entry in manifest.get("papers", []):
        doc_path = Path(entry["document_json"])
        doc = json.loads(doc_path.read_text(encoding="utf-8-sig"))
        exported = _export_paper_artifacts(entry["paper_id"], doc, doc_path, work_dir)
        papers_meta.append(exported["meta"])
        all_index.extend(exported["index_entries"])

    global_uncertainties = list(manifest.get("uncertainties", []))
    all_unreadable = (
        not papers_meta
        or all(p.get("status") in {"refused", "unverifiable", "failed"} for p in papers_meta)
        or not all_index
    )
    parse_status = _compute_parse_status(papers_meta, global_uncertainties, all_unreadable)

    meta_payload = {
        "case_id": case_id,
        "case_path": str(case_path),
        "input_dir": str(input_dir),
        "work_dir": str(work_dir),
        "out_dir": str(out_dir),
        "parse_status": parse_status,
        "elapsed_seconds": round(time.monotonic() - t0, 2),
        "papers": papers_meta,
        "uncertainties": global_uncertainties,
    }
    write_json_atomic(work_dir / "index.json", all_index)
    write_json_atomic(work_dir / "meta.json", meta_payload)

    post_skeleton = _build_initial_checkpoint(
        case_id, contract, parse_status, all_unreadable, global_uncertainties, papers_meta
    )
    write_json_atomic(out_dir / "result.json", post_skeleton)

    answer_template = {
        "fields": build_skeleton(contract, case_id, status_intent="success"),
        "evidence": {},
        "table_checks": [],
        "derived_values": [],
        "missing_information": [],
        "uncertainties": [],
        "case_status": "blocked" if all_unreadable else "complete",
        "status_reason": "",
    }
    write_json_atomic(work_dir / "answer_template.json", answer_template)

    task_md = (case_path.parent / "task.md") if case_path.is_file() else (input_dir / "task.md")
    if not task_md.is_file() and (input_dir / "task.md").is_file():
        task_md = input_dir / "task.md"
    brief_text = _build_case_brief(case_id, case_data, task_md, contract, papers_meta, global_uncertainties)
    brief_path = work_dir / "case_brief.md"
    write_text_lf(brief_path, brief_text)

    summary_lines = [
        f"CASE_ID: {case_id} | PARSE_STATUS: {parse_status} | ELAPSED: {meta_payload['elapsed_seconds']}s",
        f"CASE_BRIEF: {brief_path} (READ THIS IN FULL, plus {case_path} and {task_md if task_md.is_file() else 'task.md'})",
        f"ANSWER_TEMPLATE: {work_dir / 'answer_template.json'}",
        "--- CONTRACT SUMMARY ---",
        format_contract_tree(contract, max_len=4500),
        f"--- PAPERS ({len(papers_meta)}) ---",
    ]
    for p in papers_meta:
        summary_lines.append(
            f"* {p['paper_id']}: {p['title']} | pages={p['page_count']} | parse={p['status']} | "
            f"tables={len(p['tables'])} | figs={len(p['figures'])} | eqs={len(p['equations'])} | "
            f"refs={p['references_count']} | recall={p['independent_pypdf_recall']} | reader={p['reader_path']}"
        )
        if p["warnings"]:
            warn_brief = "; ".join(f"{w.get('code')}:{w.get('message')}" for w in p["warnings"][:4])
            summary_lines.append(f"  warnings: {warn_brief[:240]}")
        for sec in p["outline"][:24]:
            ps = sec.get("page_start") or "?"
            pe = sec.get("page_end") or ps
            summary_lines.append(f"  - {sec['section_id']}: {sec['title']} (p.{ps}-{pe}, {sec.get('chars', 0)} chars)")
        if len(p["outline"]) > 24:
            summary_lines.append(f"  ... ({len(p['outline']) - 24} more sections in {brief_path})")
        for t in p["tables"][:12]:
            summary_lines.append(f"  [table] {t['table_id']} ({t.get('label')}, p.{t['pages']}): {str(t['caption'])[:110]}")

    summary_lines.extend([
        "--- NEXT ---",
        f"Checkpoint written to {out_dir / 'result.json'} (case_status=incomplete).",
        f"1. Read {brief_path} for full instructions, output_contract, and document structure.",
        f"2. Inspect sections/tables/cells with find.py --work {work_dir} (use --cells --readback for table verification).",
        f"3. Write {work_dir / 'answer.json'} (based on answer_template.json), then run finalize.py --work {work_dir} --case {case_path} --out {out_dir}.",
    ])
    summary = "\n".join(summary_lines)
    if len(summary) > 12000:
        summary = summary[:11940] + f"\n...(truncated; read full details in {brief_path})"
    print(summary)
    return meta_payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare parsed document artifacts, case_brief.md, index.json, and initial checkpoint.")
    parser.add_argument("--input", default="/input", help="Input directory or file (default /input)")
    parser.add_argument("--case", default="/input/case.json", help="Case JSON path (default /input/case.json)")
    parser.add_argument("--work", default="/app/work/r01", help="Working directory (default /app/work/r01)")
    parser.add_argument("--out", default="/app/output", help="Output directory (default /app/output)")
    parser.add_argument("--ocr", choices=("auto", "always", "off"), default="auto")
    parser.add_argument("--no-crops", action="store_true", help="Disable PNG crop generation")
    parser.add_argument("--max-pages", type=int, default=None, help="Optional page limit per PDF")
    parser.add_argument("--pdf", action="append", type=Path, default=None, help="Optional explicit PDF path(s)")
    args = parser.parse_args()

    run_prepare(
        Path(args.input),
        Path(args.case),
        Path(args.work),
        Path(args.out),
        ocr_mode=args.ocr,
        save_crops=not args.no_crops,
        max_pages=args.max_pages,
        explicit_pdfs=args.pdf,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
