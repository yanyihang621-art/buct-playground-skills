#!/usr/bin/env python3
"""Apply glossary-locked bilingual translation and render JSON / Markdown / HTML views."""

from __future__ import annotations

import argparse
import html as html_lib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from pdf_utils import write_json_atomic, write_text_lf
from segment_and_protect import VERBATIM_ROLES, sentence_spans

HAN_RE = re.compile(r"[\u3400-\u9fff]")
LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]*")
SENTENCE_BREAK = re.compile(r"(?<!et al)(?<!e\.g)(?<!i\.e)(?<=[.!?])\s+|[。！？]")
_PLACEHOLDER_OR_CITE_RE = re.compile(
    r"__(?:EQ|CIT|REF|NUM)_\d+__|\([^()]{0,240}\b(?:19|20)\d{2}[a-z]?\b[^()]{0,240}\)|https?://\S+"
)


def verbatim_allowed(seg: Dict[str, Any], glossary_entries: List[Dict[str, Any]], target_lang="zh-CN") -> bool:
    """Identify source-only material such as references, bare formulae or locked identifiers."""
    if seg.get("role") in VERBATIM_ROLES:
        return True
    text = seg.get("masked_text", seg.get("source_text", ""))
    if target_lang.lower().startswith("en") and HAN_RE.search(text):
        return False
    if any(e.get("status") == "locked" for e in _find_locked_terms_in_source(text, glossary_entries)):
        return False
    if seg.get("auto_verbatim"):
        return True
    text = re.sub(r"__(?:EQ|CIT|REF|NUM)_\d+__", "", text)
    for entry in glossary_entries:
        if entry.get("status") == "keep_verbatim":
            text = re.sub(rf"(?<![\w-]){re.escape(entry['source_term'])}(?![\w-])", "", text)
    if not LATIN_WORD_RE.search(text):
        return True
    single = text.strip(" .()[]")
    return bool(re.fullmatch(r"[A-Z]{1,5}\d*|(?:[A-Z][a-z]?\d*){2,}|(?:[A-Z][a-z]?\d*)+(?:[-/](?:[A-Z][a-z]?\d*)+)+|[a-zA-Z](?:[_^]\w+)?", single))


def copied_prose(
    seg: Dict[str, Any],
    target: str,
    glossary_entries: List[Dict[str, Any]],
    target_lang: str = "zh-CN",
) -> bool:
    if verbatim_allowed(seg, glossary_entries, target_lang):
        return False
    if target_lang.lower().startswith("en"):
        if not re.search(r"[A-Za-z]{2,}", target):
            return True
        if HAN_RE.search(seg.get("source_text", "")) and len(HAN_RE.findall(target)) >= 6:
            return True
        return False
    if not HAN_RE.search(target):
        return True
    normalized = " ".join(_PLACEHOLDER_OR_CITE_RE.sub(" ", target).casefold().split())
    masked_src = seg.get("masked_text") or seg["source_text"]
    cleaned_src = _PLACEHOLDER_OR_CITE_RE.sub(" ", masked_src)
    for part in SENTENCE_BREAK.split(cleaned_src):
        sentence = " ".join(part.strip(" .!?;").casefold().split())
        if len(LATIN_WORD_RE.findall(sentence)) >= 4 and sentence in normalized:
            return True
    return False


def restore_protected_tokens(text: str, protected_tokens: Dict[str, str]) -> str:
    out = text
    for key, val in protected_tokens.items():
        out = out.replace(key, val)
    return out


def clause_order(sources, targets, terms=()):
    """Match distinct clause subjects via shared identifiers or attested bilingual terms, independently of quantities."""
    if len(sources) < 2 or len(sources) != len(targets):
        return None
    order = []
    for i, source in enumerate(sources):
        anchors = []
        for identifier in re.findall(r"(?<![A-Za-z0-9])[A-Z][A-Z0-9_-]*(?![A-Za-z0-9])", source):
            if identifier in {"I", "THE"} or (identifier == "A" and source.startswith("A ")):
                continue
            anchors.append((identifier, identifier))
        for term in terms:
            if term.get("core_zh") or term.get("target_zh"):
                anchors.append((term["source_term"], term.get("core_zh") or term["target_zh"]))
        possible = set()
        for en, translated in anchors:
            token = re.compile(rf"(?<![A-Za-z0-9-]){re.escape(en)}(?![A-Za-z0-9-])", re.I if len(en) > 1 else 0)
            if not token.search(source) or any(token.search(other) for j, other in enumerate(sources) if i != j):
                continue
            match_target = re.compile(re.escape(translated) if HAN_RE.search(translated) else
                                      rf"(?<![A-Za-z0-9-]){re.escape(translated)}(?![A-Za-z0-9-])")
            locations = [j for j, tgt in enumerate(targets) if match_target.search(tgt)]
            if len(locations) == 1:
                possible.add(locations[0])
        if len(possible) != 1:
            return None
        order.append(possible.pop())
    return order if len(set(order)) == len(targets) else None


def align_sentences(seg, target, authored=None, terms=()):
    """Align prose with source offsets; an authored clause may span several Chinese sentences."""
    if seg.get("role") not in {"body", "abstract", "caption", "footnote", "table_cell", "table_note"}:
        return []
    src = seg["source_text"]
    spans = sentence_spans(src)
    if not spans or not target:
        return []
    if authored is not None:
        parts = authored
    elif len(spans) == 1:
        parts = [target]
    else:
        parts = [s.strip() for s in re.findall(r"[^。！？]+[。！？]*", target) if s.strip()]
    if len(parts) != len(spans) or any(not part.strip() for part in parts):
        return []
    source_parts = [src[a:b] for a, b in spans]
    order = None if authored is not None else clause_order(source_parts, parts, terms)
    if order is not None:
        parts = [parts[i] for i in order]
    return [{"sentence_id": f"{seg['segment_id']}.s{i}", "source_start": a, "source_end": b,
             "source_text": src[a:b], "target_text": zh}
            for i, ((a, b), zh) in enumerate(zip(spans, parts), 1)]


def sentence_offsets(seg):
    """Return exact source/target ranges for established sentence pairs in source order."""
    rows, occupied = [], set()
    for pair in seg.get("sentence_alignment", []):
        target = pair.get("target_text")
        if not target:
            return []
        match = next((m for m in re.finditer(re.escape(target), seg["target_text"])
                      if m.span() not in occupied), None)
        if match is None:
            return []
        occupied.add(match.span())
        rows.append({"sentence_id": pair["sentence_id"], "source": [pair["source_start"], pair["source_end"]],
                     "target": list(match.span())})
    return rows


def _find_locked_terms_in_source(source_text: str, glossary_entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    matched: List[Dict[str, Any]] = []
    for entry in glossary_entries:
        variants = [entry["source_term"]] + list(entry.get("aliases", []))
        for v in variants:
            pat = re.compile(rf"(?<![A-Za-z0-9\-]){re.escape(v)}(?![A-Za-z0-9\-])", re.IGNORECASE)
            if pat.search(source_text):
                matched.append(entry)
                break
    return matched


def _location(seg: Dict[str, Any]) -> str:
    spans = seg.get("source_spans") or [seg.get("source_locator") or {}]
    labels = []
    for loc in spans:
        if "pdf_page" in loc:
            detail = f"PDF p.{loc['pdf_page']}"
        elif "line_start" in loc:
            detail = f"lines {loc['line_start']}–{loc.get('line_end', loc['line_start'])}"
        elif "docx_paragraph" in loc:
            detail = f"paragraph {loc['docx_paragraph']}"
        elif "json_pointer" in loc:
            detail = str(loc["json_pointer"])
        else:
            detail = str(seg.get("block_id", ""))
        if "field" in loc:
            detail += f" {loc['field']} {loc.get('index', '')}"
        if "row" in loc and "column" in loc:
            detail += f" (r{loc['row']}, c{loc['column']})"
        labels.append(" ".join(filter(None, [str(loc.get("source", "")), detail])))
    return " → ".join(labels)


def _table_markdown(table):
    columns = table.get("col_paths_zh", [])
    if not columns:
        return []
    grid = [columns, ["---"] * len(columns), *table.get("rows_zh", [])]
    return ["| " + " | ".join(str(v).replace("|", r"\|").replace("\n", " ") for v in row) + " |" for row in grid]


def _render_bilingual_markdown(doc: Dict[str, Any]) -> str:
    lines: List[str] = []
    title_zh = doc.get("title_zh") or doc.get("title_en") or "文献双语对照译文"
    lines.append(f"# {title_zh}")
    if doc.get("title_en") and doc.get("title_zh") and doc["title_en"] != doc["title_zh"]:
        lines.append(f"**原文标题 / Source Title:** {doc['title_en']}")
    lines.append(f"**翻译状态 / Status:** `{doc['status']}` | **段落数 / Segments:** {len(doc['segments'])}")
    lines.append("")

    if doc.get("uncertainties"):
        lines.append("## 待核验与异常提示 (Uncertainties & Review Notes)")
        for u in doc["uncertainties"]:
            lines.append(f"- **[{u.get('severity', 'warning')}] {u.get('code', 'uncertainty')}** {u.get('segment_id', '')} {u.get('message') or u.get('detail', '')}")
        lines.append("")

    entries = doc.get("glossary", {}).get("entries", [])
    if entries:
        lines.append("## 术语表")
        lines.append("| ID | 原文术语 | 译名 | 来源与约束 | 首次出现 |")
        lines.append("|---|---|---|---|---|")
        origin_labels = {"case": "案例指定", "translator": "译者建议", "seed": "参考词库", "source_abbreviation": "原文缩写"}
        for e in entries:
            fs = e.get("first_seen") or {}
            loc = str(fs.get("block_id", ""))
            origin = origin_labels.get(e.get("origin"), e.get("origin") or "")
            constraint = "建议" if e["status"] == "proposed" else "固定"
            lines.append(f"| {e['term_id']} | {e['source_term']} | {e['target_zh']} | {origin}（{constraint}） | {loc} |")
        lines.append("")

    lines.append("## 双语段落对照 (Bilingual Aligned Segments)")
    lines.append("")
    for seg in doc.get("segments", []):
        anchor = f"[`{seg['segment_id']}` | {_location(seg)} | `{seg['role']}` | `{seg['status']}`]"
        lines.append(f"### {anchor}")
        lines.append(f"- **SRC:** {seg['source_text']}")
        lines.append(f"- **TGT:** {seg['target_text']}")
        offsets = sentence_offsets(seg)
        if len(offsets) > 1:
            mapping = [f"s{i} {p['source'][0]}–{p['source'][1]} → {p['target'][0]}–{p['target'][1]}"
                       for i, p in enumerate(offsets, 1)]
            lines.append("- 原文 → 译文字符区间（从 0 开始，终点不含）：" + "；".join(mapping))
        if seg.get("rationale"):
            lines.append(f"- *说明:* {seg['rationale']}")
        lines.append("")

    if doc.get("tables_bilingual"):
        lines.append("## 表格双语对照")
        for t in doc["tables_bilingual"]:
            lines.append(f"### {t['table_id']} | Status: `{t['status']}`")
            lines.append(f"- **SRC Caption:** {t['caption_en']}")
            lines.append(f"- **TGT Caption:** {t['caption_zh']}")
            if t.get("col_paths_en"):
                lines.append(f"- **Columns SRC -> TGT:** `{' | '.join(t['col_paths_en'])}` -> `{' | '.join(t['col_paths_zh'])}`")
            lines.append("")

            if t.get("col_paths_zh") and t.get("rows_zh"):
                lines.extend(_table_markdown(t))
                lines.append("")
    return "\n".join(lines).strip() + "\n"


def _render_bilingual_html(doc: Dict[str, Any]) -> str:
    rows: List[str] = []
    for seg in doc.get("segments", []):
        rows.append(
            "<tr>"
            f"<td><code>{html_lib.escape(seg['segment_id'])}</code><br><small>{html_lib.escape(_location(seg))} · {html_lib.escape(seg['role'])}</small></td>"
            f"<td>{html_lib.escape(seg['source_text'])}</td>"
            f"<td>{html_lib.escape(seg['target_text'])}</td>"
            "</tr>"
        )
    title = html_lib.escape(str(doc.get("title_zh") or doc.get("title_en") or "Bilingual Translation"))
    return (
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
        f"<title>{title}</title>"
        "<style>body{font-family:system-ui,-apple-system,sans-serif;margin:24px;color:#1f2937;}"
        "table{width:100%;border-collapse:collapse;margin-top:16px;}"
        "th,td{border:1px solid #d1d5db;padding:10px;vertical-align:top;text-align:left;}"
        "th{background:#f3f4f6;}td:first-child{width:170px;background:#fafafa;}</style>"
        f"</head><body><h1>{title}</h1>"
        f"<p>Status: <code>{html_lib.escape(doc['status'])}</code> | Segments: {len(doc['segments'])}</p>"
        "<table><thead><tr><th>Anchor</th><th>Source</th><th>Translation</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></body></html>\n"
    )


def _render_zh_only(doc: Dict[str, Any]) -> str:
    lines: List[str] = []
    title_zh = doc.get("title_zh") or doc.get("title_en") or "文献中文译文"
    lines.append(f"# {title_zh}")
    lines.append("")
    first_title = True
    tables = {t["table_id"]: t for t in doc.get("tables_bilingual", [])}
    rendered_tables = set()
    for seg in doc.get("segments", []):
        role = seg.get("role", "body")
        tid = seg.get("table_id")
        if tid in tables:
            if tid not in rendered_tables:
                tab = tables[tid]
                caption_id = tab.get("translation_ids", {}).get("caption") or ""
                if caption_id.startswith(tid + "_") and tab.get("caption_zh"):
                    lines.extend([tab["caption_zh"], ""])
                lines.extend([*_table_markdown(tab), ""])
                lines.extend(note + "\n" for note in tab.get("notes_zh", []) if note)
                rendered_tables.add(tid)
            continue
        txt = seg.get("target_text") or f"〔待译：{seg['segment_id']}〕"
        if role == "title" and first_title:
            first_title = False
            continue
        if role in ("heading", "title"):
            lines.append(f"## {txt}")
        elif role == "caption":
            lines.append(f"**{txt}**")
        elif role == "footnote":
            lines.append(f"> {txt}")
        else:
            lines.append(txt)
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def apply_translations(
    segments_data: Dict[str, Any],
    glossary_data: Dict[str, Any],
    translations_override: Optional[Dict[str, Any]] = None,
    seed_path: Optional[Path] = None,
    source_lang: str = "en",
    target_lang: str = "zh-CN",
) -> Dict[str, Any]:
    """Assemble bilingual_doc.json with locked terms, restored tokens, and uncertainty status."""
    glossary_entries = glossary_data.get("entries", [])
    doc_status = segments_data.get("doc_status", "completed")
    uncertainties = list(segments_data.get("uncertainties", []))

    overrides: Dict[str, Dict[str, Any]] = {}
    if isinstance(translations_override, dict):
        if "segments" in translations_override and isinstance(translations_override["segments"], list):
            for index,item in enumerate(translations_override["segments"]):
                if isinstance(item, dict) and item.get("segment_id"):
                    key = str(item["segment_id"])
                    if key in overrides:
                        uncertainties.append({"code": "duplicate_translation_id", "segment_id": key, "severity": "high", "message": "Two draft rows share this ID."})
                    overrides[key] = item
                else:
                    uncertainties.append({"code": "malformed_translation_row", "index": index, "severity": "high",
                                          "message": "Each draft row needs an original segment_id."})
        else:
            for k, v in translations_override.items():
                if k not in ("contract_values", "glossary_additions", "fields"):
                    overrides[str(k)] = v if isinstance(v, dict) else {"target_text": v}

    unknown = set(overrides) - {seg["segment_id"] for seg in segments_data.get("segments", [])}
    for sid in sorted(unknown):
        uncertainties.append({"code": "unknown_translation_id", "segment_id": sid, "severity": "high",
                              "message": "No source segment matches this draft ID."})
    out_segments: List[Dict[str, Any]] = []
    title_en: Optional[str] = None
    title_zh: Optional[str] = None

    for seg in segments_data.get("segments", []):
        sid = seg["segment_id"]
        role = seg.get("role", "body")
        src = seg["source_text"]
        tokens = seg.get("protected_tokens", {})
        locked_used = [e["source_term"] for e in _find_locked_terms_in_source(src, glossary_entries)
                       if e.get("status") in ("locked", "keep_verbatim")]

        ov = overrides.get(sid, {})
        supplied = ov.get("target_text")
        tgt = restore_protected_tokens(supplied.strip(), tokens) if isinstance(supplied, str) else ""
        clauses = ov.get("sentence_targets")
        if clauses is not None:
            if isinstance(clauses, list) and clauses and all(isinstance(v, str) and v.strip() for v in clauses):
                clauses = [restore_protected_tokens(v.strip(), tokens) for v in clauses]
                joined = "".join(clauses)
                if tgt and re.sub(r"\s+", "", tgt) != re.sub(r"\s+", "", joined):
                    uncertainties.append({"code": "conflicting_sentence_targets", "segment_id": sid, "severity": "high",
                                          "message": "sentence_targets do not reproduce target_text."})
                    clauses = []
                elif not tgt:
                    tgt = joined
            else:
                clauses = []
            if len(clauses) != len(sentence_spans(src)):
                uncertainties.append({"code": "invalid_sentence_targets", "segment_id": sid, "severity": "high",
                                      "message": "The supplied clause map needs one nonempty part per source sentence."})
        rationale = str(ov.get("rationale") or "")
        if verbatim_allowed(seg, glossary_entries, target_lang) and not tgt:
            tgt, seg_status = src, "verbatim"
            rationale = "原样保留文献标识、公式或无需转译的内容。"
        elif not tgt or copied_prose(seg, tgt, glossary_entries, target_lang=target_lang):
            reason = "missing_translation" if not tgt else "copied_source"
            tgt, seg_status = "", "untranslatable"
            rationale = "此段缺少可用译文，保留原文供补译。"
            uncertainties.append({"code": reason, "segment_id": sid, "pages": [seg["page"]], "message": rationale})
        elif ov.get("uncertain"):
            seg_status = "uncertain"
            uncertainties.append({"code": "translator_review", "segment_id": sid, "pages": [seg["page"]], "message": rationale or "译者标记此段待复核。"})
        else:
            seg_status = "verbatim" if tgt == src and verbatim_allowed(seg, glossary_entries, target_lang) else "translated"

        if role == "title" and title_en is None:
            title_en = src
            title_zh = tgt

        out_segments.append(
            {
                "segment_id": sid,
                "block_id": seg["block_id"],
                "page": int(seg["page"]),
                "role": role,
                "section_path": seg.get("section_path", []),
                "source_text": src,
                "masked_text": seg.get("masked_text", src),
                "target_text": tgt,
                "rationale": rationale,
                "protected_tokens": tokens,
                "must_preserve": seg.get("must_preserve", {}),
                "locked_terms_used": locked_used,
                "status": seg_status,
                "source_blocks": seg.get("source_blocks", []),
                "source_locator": seg.get("source_locator", {}),
                "sentence_alignment": align_sentences(seg, tgt, clauses, glossary_entries),
                **({"table_id": seg["table_id"]} if "table_id" in seg else {}),
            }
        )

    by_id = {s["segment_id"]: s["target_text"] for s in out_segments}
    tables_bi = []
    for table in segments_data.get("tables_to_translate", []):
        ids = table.get("translation_ids", {})
        rows_en = table.get("rows_en", [])
        rows_zh: List[List[str]] = []
        for ri, row_ids in enumerate(ids.get("rows", [])):
            row_vals: List[str] = []
            en_row = rows_en[ri] if ri < len(rows_en) else []
            for ci, sid in enumerate(row_ids):
                if sid is not None:
                    row_vals.append(by_id.get(sid, ""))
                else:
                    # Preserve numeric/symbol/code cells verbatim
                    raw_val = en_row[ci] if ci < len(en_row) and en_row[ci] is not None else ""
                    row_vals.append(str(raw_val).strip())
            rows_zh.append(row_vals)
        tables_bi.append({
            **table,
            "caption_en": table.get("caption") or table.get("label") or "",
            "caption_zh": by_id.get(ids.get("caption"), ""),
            "col_paths_en": table.get("col_paths", []),
            "col_paths_zh": [by_id.get(sid, "") for sid in ids.get("columns", [])],
            "rows_zh": rows_zh,
            "notes_zh": [by_id.get(sid, "") for sid in ids.get("notes", [])],
        })
    has_unextracted_table = any(t.get("is_image_table") or t.get("status") not in ("extracted", "ok") for t in tables_bi)
    has_uncertain_seg = any(s["status"] in ("uncertain", "untranslatable") for s in out_segments)
    has_scan_uncertainty = any(
        u.get("code") in ("ocr_unavailable", "scanned_no_text", "garbled_font_cid") or u.get("severity") == "high"
        for u in uncertainties
    )

    if doc_status == "refused":
        final_status = "refused"
    elif doc_status == "partial" or has_unextracted_table or has_uncertain_seg or has_scan_uncertainty or len(out_segments) == 0:
        final_status = "partial"
    else:
        final_status = "completed"

    return {
        "schema_version": "reading-03-translation/v2",
        "status": final_status,
        "source_file": segments_data.get("source_file", ""),
        "source_lang": source_lang,
        "target_lang": target_lang,
        "title_en": title_en,
        "title_zh": title_zh,
        "glossary": glossary_data,
        "segments": out_segments,
        "tables_bilingual": tables_bi,
        "uncertainties": uncertainties,
        "qa_report": {},
    }


def write_rendered_outputs(bilingual_doc: Dict[str, Any], out_dir: Path) -> Dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    doc_p = out_dir / "bilingual_doc.json"
    md_p = out_dir / "bilingual.md"
    html_p = out_dir / "bilingual.html"
    zh_p = out_dir / "zh_only.md"
    write_json_atomic(doc_p, bilingual_doc)
    write_text_lf(md_p, _render_bilingual_markdown(bilingual_doc))
    write_text_lf(html_p, _render_bilingual_html(bilingual_doc))
    write_text_lf(zh_p, _render_zh_only(bilingual_doc))
    return {
        "bilingual_doc_json": str(doc_p),
        "bilingual_md": str(md_p),
        "bilingual_html": str(html_p),
        "zh_only_md": str(zh_p),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply locked glossary & render bilingual outputs.")
    parser.add_argument("--segments", required=True, help="Path to segments.json")
    parser.add_argument("--glossary", required=True, help="Path to glossary.json")
    parser.add_argument("--out-dir", required=True, help="Output directory for bilingual artifacts")
    parser.add_argument("--translations-json", default=None, help="Optional agent-provided translations JSON")
    args = parser.parse_args()

    segs = json.loads(Path(args.segments).read_text(encoding="utf-8"))
    glos = json.loads(Path(args.glossary).read_text(encoding="utf-8"))
    ov = None
    if args.translations_json and Path(args.translations_json).exists():
        ov = json.loads(Path(args.translations_json).read_text(encoding="utf-8"))

    bilingual = apply_translations(segs, glos, translations_override=ov)
    paths = write_rendered_outputs(bilingual, Path(args.out_dir))
    print(json.dumps({"status": bilingual["status"], "segment_count": len(bilingual["segments"]), **paths}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
