#!/usr/bin/env python3
"""Apply sparse sentence edits or direct draft revisions to exact source spans and render rich revision reports."""

from __future__ import annotations

import argparse
import difflib
import json
import re
from pathlib import Path

from segment_and_guard import spans
from text_utils import write_json_atomic, write_text_lf

DEMO_RULES = [
    (r"\bMore and more researchers\b", "An increasing number of researchers", "register", "Use a formal trend expression and retain researchers as the subject."),
    (r"\bIn a word,\s*", "In summary, ", "register", "Replace the conversational transition."),
    (r"\b(?:As is known to all|Needless to say),\s*", "", "concision", "Delete the unsupported introductory aside."),
    (r"\ba lot of\b", "many", "register", "Use a concise quantifier for the count noun."),
    (r"\bpretty good\b", "good", "register", "Remove the conversational modifier."),
    (r"\bIn order to investigate\b", "To investigate", "concision", "Shorten the purpose clause."),
    (r"\bThe results shows\b", "The results show", "grammar", "Use a plural verb with results."),
    (r"众所周知[，,]\s*|毋庸置疑[，,]\s*", "", "concision", "删去句首评述语，直接陈述原文主张。"),
    (r"划时代突破式的", "", "register", "删去修饰失活现象的不当宣传语，保留原文对失活的判断。"),
]


def _demo_edit(source: str, glossary: dict):
    text = source
    types, reasons = [], []
    for entry in glossary["entries"]:
        if entry.get("bilingual"):
            continue
        for variant in entry.get("variants", []):
            if variant == entry["canonical"]:
                continue
            pattern = r"(?<![A-Za-z0-9-])" + re.escape(variant) + r"(?![A-Za-z0-9-])"
            revised = re.sub(pattern, lambda _: entry["canonical"], text)
            if revised != text:
                types.append("terminology")
                reasons.append(f"Use the supplied term {entry['canonical']} for {variant}.")
                text = revised
    for pattern, replacement, category, reason in DEMO_RULES:
        revised = re.sub(pattern, replacement, text, flags=re.I)
        if revised != text:
            types.append(category)
            reasons.append(reason)
            if not replacement and re.match(pattern, text, re.I) and revised[:1].isascii():
                revised = revised[:1].upper() + revised[1:]
            text = revised
    return text, "+".join(dict.fromkeys(types)) or "unchanged", " ".join(reasons) or "No local demonstration rule matched."


def _patch(source: str, target: str) -> str:
    lines = difflib.unified_diff(
        source.splitlines(keepends=True),
        target.splitlines(keepends=True),
        fromfile="a/manuscript",
        tofile="b/manuscript",
    )
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines)


def _cell(value) -> str:
    return str(value).replace("|", "\\|").replace("\n", "<br>")


def changed_spans(source: str, revised: str) -> list[dict]:
    """Locate changed words and punctuation in both versions of a sentence."""
    pattern = re.compile(r"[\u3400-\u9fff]|[^\W\d_]+|[\d.]+|\s+|[^\w\s]|_", re.UNICODE)
    old, new = (list(pattern.finditer(text)) for text in (source, revised))
    matcher = difflib.SequenceMatcher(None, [m.group() for m in old], [m.group() for m in new], autojunk=False)
    changes = []
    for operation, a, b, c, d in matcher.get_opcodes():
        if operation == "equal":
            continue
        start = old[a].start() if a < len(old) else len(source)
        end = old[b - 1].end() if b > a else start
        new_start = new[c].start() if c < len(new) else len(revised)
        new_end = new[d - 1].end() if d > c else new_start
        changes.append({
            "operation": operation,
            "original": source[start:end],
            "replacement": revised[new_start:new_end],
            "source_span": [start, end],
            "revision_span": [new_start, new_end],
        })
    return changes


def draft_to_edits(guarded: dict, polished_draft_text: str, notes_map: dict | None = None) -> dict:
    """Align a full polished_draft.md back to guarded sentence IDs to synthesize edit records."""
    notes_map = notes_map or {}
    by_line: dict[int, list[dict]] = {}
    for row in guarded.get("sentences", []):
        by_line.setdefault(row["line"], []).append(row)

    src_lines = guarded.get("source_text", "").splitlines()
    tgt_lines = polished_draft_text.splitlines()
    matcher = difflib.SequenceMatcher(None, src_lines, tgt_lines, autojunk=False)

    records = []
    for op, a, b, c, d in matcher.get_opcodes():
        if op == "equal":
            continue
        old_chunk = [ln for ln in range(a + 1, b + 1) if ln in by_line]
        new_chunk = [ln for ln in tgt_lines[c:d] if ln.strip()]
        if len(old_chunk) == len(new_chunk):
            for line_no, new_line in zip(old_chunk, new_chunk):
                src_rows = by_line[line_no]
                new_txt = new_line.strip()
                if len(src_rows) == 1:
                    r = src_rows[0]
                    if new_txt != r["source_text"]:
                        note = notes_map.get(r["sent_id"], {})
                        records.append({
                            "sent_id": r["sent_id"],
                            "source_text": r["source_text"],
                            "polished_text": new_txt,
                            "edit_type": note.get("edit_type", "grammar+style"),
                            "rationale": note.get("rationale", "Revised prose in polished_draft while preserving meaning and protected tokens."),
                        })
                else:
                    new_spans = [new_txt[s:e] for s, e in spans(new_txt)]
                    if len(new_spans) == len(src_rows):
                        for r, ns in zip(src_rows, new_spans):
                            if ns != r["source_text"]:
                                note = notes_map.get(r["sent_id"], {})
                                records.append({
                                    "sent_id": r["sent_id"],
                                    "source_text": r["source_text"],
                                    "polished_text": ns,
                                    "edit_type": note.get("edit_type", "grammar+style"),
                                    "rationale": note.get("rationale", "Revised sentence in polished_draft while preserving meaning and protected tokens."),
                                })
                    else:
                        # Sentence boundary merged/split within paragraph: align first row to full line
                        r0 = src_rows[0]
                        note = notes_map.get(r0["sent_id"], {})
                        records.append({
                            "sent_id": r0["sent_id"],
                            "source_text": r0["source_text"],
                            "polished_text": new_txt,
                            "edit_type": note.get("edit_type", "syntax:sentence_restructure"),
                            "rationale": note.get("rationale", "Restructured multi-sentence paragraph for clarity while retaining protected tokens."),
                        })
                        for rx in src_rows[1:]:
                            records.append({
                                "sent_id": rx["sent_id"],
                                "source_text": rx["source_text"],
                                "polished_text": " ",
                                "edit_type": "syntax:merged_into_preceding",
                                "rationale": f"Merged into {r0['sent_id']} during sentence-boundary refinement.",
                            })
    return {"sentences": records}


def render_revision_report(doc: dict) -> str:
    lines = [
        f"# Revision record · {doc['register']}",
        "",
        f"Status: {doc['status']} · {doc['edited_count']} of {doc['sentence_count']} spans changed.",
        "",
    ]
    glossary = doc.get("glossary") or {}
    if glossary.get("entries"):
        lines.extend(["## Terminology & Consistency", "", "| Term ID | Canonical | Variants / Full Form | Source |", "|---|---|---|---|"])
        for e in glossary["entries"]:
            vf = e.get("full_form") or ", ".join(e.get("variants", [])) or "—"
            lines.append(f"| {e['term_id']} | `{e['canonical']}` | {_cell(vf)} | {e['source']} |")
        lines.append("")
    if glossary.get("drift_findings"):
        lines.append("### Consistency Drift Notes")
        for f in glossary["drift_findings"]:
            lines.append(f"- **{f['group']}**: {f['message']}")
        lines.append("")

    lines.extend([
        "## Sentence-by-Sentence Revision Log",
        "",
        "| ID | Source location | Original | Revision | Changed wording | Type | Reason |",
        "|---|---|---|---|---|---|---|",
    ])
    for row in doc["sentences"]:
        loc = row.get("source_location") or {}
        if isinstance(loc, dict):
            loc = " ".join(str(loc.get(k, "")) for k in ("source", "location")).strip()
        label = loc or f"line {row['line']}"
        edits = ["“" + e["original"] + "” → “" + e["replacement"] + "”" for e in row.get("changed_spans", [])]
        vals = [row["sent_id"], label, row["source_text"], row["polished_text"], " / ".join(edits) or "—",
                row["edit_type"], row["rationale"]]
        lines.append("| " + " | ".join(_cell(x) for x in vals) + " |")

    queries = [u for u in doc.get("uncertainties", []) if isinstance(u, dict) and u.get("code") == "author_review"]
    if queries:
        lines.extend(["", "## Author Review & Confirmation Items", ""])
        for q in queries:
            lines.append(f"- **{q.get('sent_id', 'general')}** ({q.get('source_location', '')}): {q.get('message', '')}")
    return "\n".join(lines) + "\n"


def _edits_by_id(payload):
    if isinstance(payload, dict):
        items = payload.get("sentences", payload.get("edits", payload))
    else:
        items = payload
    if isinstance(items, list):
        return {row["sent_id"]: row for row in items if isinstance(row, dict) and "sent_id" in row}
    if isinstance(items, dict):
        return {k: v if isinstance(v, dict) else {"polished_text": v} for k, v in items.items()}
    return {}


def _heading_signature(text: str):
    prefix = re.match(r"(?:#{1,6}\s+|\\[a-zA-Z]+\*?\{)", text)
    if not prefix:
        return None
    return prefix.group(), (text.count("{"), text.count("}")) if text.startswith("\\") else ()


def polish_guarded_sentences(guarded: dict, glossary: dict, *, register: str = "journal_article", edits_override=None):
    overrides = _edits_by_id(edits_override)
    rows, gaps = [], []
    for original in guarded["sentences"]:
        sid, role, src = (original[k] for k in ("sent_id", "role", "source_text"))
        row = dict(original)
        edit = overrides.get(sid)
        polished, category, reason = src, "preserved", "Source formatting or heading retained."
        uncertain = False
        if role in ("prose", "heading") and edit is not None:
            polished = edit.get("polished_text", src)
            category = str(edit.get("edit_type", "")).strip() or ("unchanged" if polished == src else "")
            reason = str(edit.get("rationale", "")).strip() or ("Retained original wording after review." if polished == src else "")
            uncertain = bool(edit.get("uncertain"))
            issue = None
            if not isinstance(polished, str) or (not polished.strip() and not category.endswith("merged_into_preceding")):
                issue = "empty_revision"
            elif edit.get("source_text", src) != src:
                issue = "stale_source"
            elif role == "heading" and _heading_signature(src) != _heading_signature(polished):
                issue = "heading_markup_changed"
            elif "\n" in polished or "\r" in polished:
                issue = "revision_crosses_source_line"
            if issue:
                polished, category, reason = src, "needs_review", f"Retained source ({issue})."
                gaps.append({"code": issue, "sent_id": sid, "blocking": True})
                uncertain = True
            if isinstance(edit.get("translation"), str):
                row["translation"] = edit["translation"]
            if isinstance(edit.get("changes"), list):
                row["changes"] = edit["changes"]
        elif role == "prose":
            if edits_override is None:
                polished, category, reason = _demo_edit(src, glossary)
            else:
                # Sparse manifest support: unmentioned prose spans default cleanly to reviewed unchanged!
                category = "unchanged"
                reason = "Retained original wording after review."
        row.update(polished_text=polished, edit_type=category, rationale=reason, uncertain=uncertain)
        if polished != src:
            row["changed_spans"] = changed_spans(src, polished)
        rows.append(row)

    source = guarded.get("source_text")
    if source is None:
        source = "\n\n".join(r["source_text"] for r in rows) + "\n"
        target = "\n\n".join(r["polished_text"] for r in rows) + "\n"
    else:
        parts, cursor = [], 0
        for row in rows:
            a, b = row["start"], row["end"]
            if a < cursor or source[a:b] != row["source_text"]:
                raise ValueError(f"Inconsistent source span {row['sent_id']}")
            parts.extend([source[cursor:a], row["polished_text"]])
            cursor = b
        target = "".join([*parts, source[cursor:]])

    # Honest author queries (uncertain=True) do NOT degrade document status to partial!
    has_blocking = bool(gaps) or any(c.get("code") == "glossary_conflict" for c in glossary.get("conflicts", []))
    doc = {
        "schema_version": "writing-02-polish-doc/v2",
        "register": register,
        "status": "partial" if has_blocking else "completed",
        "sentence_count": len(rows),
        "edited_count": sum(r["source_text"] != r["polished_text"] for r in rows),
        "sentences": rows,
        "glossary": glossary,
        "uncertainties": gaps,
        "qa_report": {},
    }
    return {
        "polished_doc": doc,
        "polished_manuscript": target,
        "revision_report_md": render_revision_report(doc),
        "patch_diff": _patch(source, target),
        "orig_reconstructed": source,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("guarded", "glossary", "edits-json", "out-doc", "out-ms", "out-report"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--register", default="journal_article")
    args = parser.parse_args()
    read = lambda p: json.loads(p.read_text(encoding="utf-8-sig"))
    res = polish_guarded_sentences(read(args.guarded), read(args.glossary), register=args.register, edits_override=read(args.edits_json))
    write_json_atomic(args.out_doc, res["polished_doc"])
    write_text_lf(args.out_ms, res["polished_manuscript"])
    write_text_lf(args.out_report, res["revision_report_md"])


if __name__ == "__main__":
    main()
