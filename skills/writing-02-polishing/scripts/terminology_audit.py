#!/usr/bin/env python3
"""Extract domain terms, acronyms, custom glossary conflicts, and whole-document consistency drift."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from text_utils import write_json_atomic

PAREN_ACR_RE = re.compile(r"\(([A-Z][A-Z0-9\-]{1,10})\)")
CHEM_ACR_RE = re.compile(r"\b([A-Z]{2,8}(?:-[A-Z0-9][A-Za-z0-9]+)*)\b")
STOP_ACRS = {"PDF", "URL", "DOI", "THE", "AND", "FOR", "FIG", "TAB", "HTTP", "HTTPS", "JSON", "DOCX", "UTF"}

# Whole-document spelling / hyphenation / UK-US variant groups
DRIFT_GROUPS = [
    ("hyperparameter", ["hyperparameter", "hyper-parameter", "hyper parameter"]),
    ("pretraining", ["pretraining", "pre-training", "pre training"]),
    ("finetuning", ["finetuning", "fine-tuning", "fine tuning"]),
    ("dataset", ["dataset", "data-set", "data set"]),
    ("baseline", ["baseline", "base-line", "base line"]),
    ("workflow", ["workflow", "work-flow", "work flow"]),
    ("timeframe", ["timeframe", "time-frame", "time frame"]),
    ("endpoint", ["endpoint", "end-point", "end point"]),
    ("cross-validation", ["cross-validation", "cross validation"]),
    ("trade-off", ["trade-off", "tradeoff", "trade off"]),
    ("state-of-the-art", ["state-of-the-art", "state of the art"]),
    ("real-time", ["real-time", "realtime", "real time"]),
    ("modeling/modelling", ["modeling", "modelling"]),
    ("labeling/labelling", ["labeling", "labelling"]),
    ("analyze/analyse", ["analyze", "analyse", "analyzed", "analysed", "analyzing", "analysing"]),
    ("optimize/optimise", ["optimize", "optimise", "optimized", "optimised", "optimization", "optimisation"]),
    ("color/colour", ["color", "colour", "colors", "colours"]),
    ("behavior/behaviour", ["behavior", "behaviour"]),
    ("neighbor/neighbour", ["neighbor", "neighbour", "neighbors", "neighbours"]),
    ("center/centre", ["center", "centre", "centers", "centres"]),
]


def _singular_norm(phrase: str) -> str:
    """Normalize harmless capitalization and singular/plural differences in acronym expansions."""
    words = re.sub(r"\s+", " ", phrase.strip().lower()).split()
    if words and len(words[-1]) > 3 and words[-1].endswith("s") and not words[-1].endswith("ss"):
        if words[-1].endswith("ies"):
            words[-1] = words[-1][:-3] + "y"
        else:
            words[-1] = words[-1][:-1]
    return " ".join(words)


def _abbreviation_definitions(text: str):
    """Only infer a definition when its initials explain the abbreviation."""
    for line in text.splitlines():
        for match in PAREN_ACR_RE.finditer(line):
            acr = match[1]
            words = re.search(r"((?:[A-Za-z][A-Za-z-]*[ \t]+){0,10}[A-Za-z][A-Za-z-]*)\s*$", line[:match.start()])
            if not words:
                continue
            tokens = words[1].split()
            for start in range(len(tokens) - 1, -1, -1):
                candidate = " ".join(tokens[start:])
                parts = re.split(r"[\s-]+", candidate)
                significant = [p for p in parts if p.lower() not in {"of", "and", "for", "the", "in", "to", "a", "an"}]
                if any("".join(p[0].upper() for p in group if p) == acr.replace("-", "") for group in (parts, significant)):
                    yield candidate, acr
                    break


def _scan_consistency_drift(text: str) -> List[Dict[str, Any]]:
    """Detect spelling, hyphenation, and UK/US consistency drift across the manuscript."""
    findings: List[Dict[str, Any]] = []
    lines = text.splitlines()
    for label, forms in DRIFT_GROUPS:
        observed: Dict[str, List[int]] = {}
        for form in forms:
            pat = re.compile(r"(?<![A-Za-z0-9_-])" + re.escape(form) + r"s?(?![A-Za-z0-9_-])", re.I)
            hits = [idx for idx, ln in enumerate(lines, 1) if pat.search(ln)]
            if hits:
                # Group by stem category (e.g. modeling vs modelling, analyze/analyzed vs analyse/analysed)
                key = form.lower()
                if key.endswith(("ed", "ing")) and len(key) > 5:
                    base = key.rstrip("inged")
                else:
                    base = key
                observed.setdefault(form, []).extend(hits)
        # For UK/US stem groups like analyze/analyse, compare base forms
        if "/" in label and len(observed) > 1:
            uk_variants = [k for k in observed if "ise" in k or "our" in k or "lling" in k or "tre" in k]
            us_variants = [k for k in observed if k not in uk_variants]
            if uk_variants and us_variants:
                findings.append({
                    "kind": "spelling_drift",
                    "group": label,
                    "variants": {k: sorted(set(v)) for k, v in observed.items()},
                    "message": f"Mixed US/UK variants detected for {label}: {', '.join(sorted(observed))}.",
                })
        elif "/" not in label and len(observed) > 1:
            findings.append({
                "kind": "hyphenation_or_spacing_drift",
                "group": label,
                "variants": {k: sorted(set(v)) for k, v in observed.items()},
                "message": f"Inconsistent spelling/hyphenation for {label}: {', '.join(sorted(observed))}.",
            })
    return findings


def _scan_acronym_lifecycle(text: str, entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Flag acronyms used before expansion or undefined recurring uppercase acronyms."""
    findings: List[Dict[str, Any]] = []
    lines = text.splitlines()
    for entry in entries:
        if entry.get("source") == "discovered_acronym" and entry.get("full_form"):
            acr = entry["canonical"]
            exp = entry["full_form"]
            pat_acr = re.compile(r"(?<![A-Za-z0-9_-])" + re.escape(acr) + r"(?![A-Za-z0-9_-])")
            pat_def = re.compile(re.escape(exp) + r"\s*\(" + re.escape(acr) + r"\)", re.I)
            first_acr = next((i for i, ln in enumerate(lines, 1) if pat_acr.search(ln)), None)
            first_def = next((i for i, ln in enumerate(lines, 1) if pat_def.search(ln)), None)
            if first_acr and first_def and first_acr < first_def:
                findings.append({
                    "kind": "acronym_used_before_definition",
                    "acronym": acr,
                    "first_bare_line": first_acr,
                    "first_definition_line": first_def,
                    "message": f"'{acr}' appears at line {first_acr} before its definition at line {first_def}.",
                })
        elif entry.get("source") == "recurring_symbol":
            findings.append({
                "kind": "undefined_recurring_acronym",
                "acronym": entry["canonical"],
                "lines": entry.get("source_lines", [])[:10],
                "message": f"'{entry['canonical']}' recurs without a parenthetical expansion; confirm whether definition is needed.",
            })
    return findings


def extract_manuscript_glossary(
    manuscript_text: str,
    custom_glossary: Optional[Dict[str, str]] = None,
    glossary_conflicts_check: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    """Build locked glossary, detect custom glossary conflicts, and audit whole-document consistency."""
    entries: List[Dict[str, Any]] = []
    seen_canon: set[str] = set()
    conflicts: List[Dict[str, Any]] = []

    seen_lower_map: Dict[str, str] = {}
    for k, v in (custom_glossary or {}).items():
        ks, vs = k.strip(), v.strip()
        if not ks:
            continue
        low = ks.lower()
        if low in seen_lower_map and seen_lower_map[low] != vs:
            conflicts.append({
                "code": "glossary_conflict",
                "term": ks,
                "definitions": [seen_lower_map[low], vs],
                "message": f"Conflicting custom glossary definitions for `{ks}`.",
            })
            continue
        seen_lower_map[low] = vs
        if ks not in seen_canon:
            seen_canon.add(ks)
            entries.append({
                "term_id": f"t_{len(entries) + 1:03d}",
                "canonical": vs or ks,
                "variants": [ks] if vs != ks else [],
                "source": "custom_glossary",
                "bilingual": bool(re.search(r"[\u3400-\u9fff]", ks)) != bool(re.search(r"[\u3400-\u9fff]", vs)),
                "locked": True,
            })

    for item in (glossary_conflicts_check or []):
        t = str(item.get("term", "")).strip()
        alt = str(item.get("preferred", "")).strip()
        if t and t.lower() in seen_lower_map and seen_lower_map[t.lower()] != alt:
            conflicts.append({"code": "glossary_conflict", "term": t, "definitions": [seen_lower_map[t.lower()], alt]})

    acr_expansions: Dict[str, Dict[str, str]] = {}
    for phrase, acr in _abbreviation_definitions(manuscript_text):
        norm = _singular_norm(phrase)
        acr_expansions.setdefault(acr, {}).setdefault(norm, phrase.strip())
        if acr not in seen_canon:
            seen_canon.add(acr)
            entries.append({
                "term_id": f"t_{len(entries) + 1:03d}",
                "canonical": acr,
                "full_form": phrase.strip(),
                "variants": [],
                "source": "discovered_acronym",
                "locked": True,
            })
    for acr, forms_map in acr_expansions.items():
        if len(forms_map) > 1:
            conflicts.append({
                "code": "acronym_expansion_conflict",
                "term": acr,
                "expansions": sorted(forms_map.values()),
                "message": f"Acronym '{acr}' is expanded in two incompatible ways: {sorted(forms_map.values())}.",
            })

    counts: Dict[str, int] = {}
    for tok in CHEM_ACR_RE.findall(manuscript_text):
        if tok in STOP_ACRS:
            continue
        counts[tok] = counts.get(tok, 0) + 1
    for tok, cnt in sorted(counts.items()):
        if cnt >= 2 and tok not in seen_canon:
            seen_canon.add(tok)
            entries.append({
                "term_id": f"t_{len(entries) + 1:03d}",
                "canonical": tok,
                "variants": [],
                "source": "recurring_symbol",
                "locked": True,
            })

    lines = manuscript_text.splitlines()
    for entry in entries:
        forms = [entry["canonical"], *entry["variants"]]
        if entry.get("full_form"):
            forms.append(entry["full_form"])
        entry["source_lines"] = [idx for idx, line in enumerate(lines, 1) if any(form in line for form in forms)]

    drift_findings = _scan_consistency_drift(manuscript_text)
    acronym_findings = _scan_acronym_lifecycle(manuscript_text, entries)

    return {
        "schema_version": "writing-02-glossary/v2",
        "entry_count": len(entries),
        "entries": entries,
        "conflicts": conflicts,
        "drift_findings": drift_findings,
        "acronym_findings": acronym_findings,
    }


def render_term_table_md(glossary: Dict[str, Any]) -> str:
    lines = ["## Terminology & Consistency Table", ""]
    entries = glossary.get("entries", [])
    if entries:
        lines.extend(["| Term ID | Canonical | Variants / Full Form | Source | Lines |", "|---|---|---|---|---|"])
        for e in entries:
            vf = e.get("full_form") or ", ".join(e.get("variants", [])) or "—"
            lns = ", ".join(str(x) for x in e.get("source_lines", [])[:8]) or "—"
            lines.append(f"| {e['term_id']} | `{e['canonical']}` | {vf} | {e['source']} | {lns} |")
        lines.append("")
    if glossary.get("drift_findings"):
        lines.append("### Cross-Section Consistency Findings")
        for f in glossary["drift_findings"]:
            lines.append(f"- **{f['kind']}** ({f['group']}): {f['message']}")
        lines.append("")
    if glossary.get("acronym_findings"):
        lines.append("### Acronym Lifecycle Findings")
        for f in glossary["acronym_findings"]:
            lines.append(f"- **{f['kind']}** (`{f['acronym']}`): {f['message']}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract locked terminology glossary and audit drift.")
    parser.add_argument("--manuscript", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--case", default=None)
    args = parser.parse_args()

    txt = Path(args.manuscript).read_text(encoding="utf-8", errors="replace")
    custom: Dict[str, str] = {}
    extra_conflicts: List[Dict[str, str]] = []
    if args.case and Path(args.case).exists():
        c = json.loads(Path(args.case).read_text(encoding="utf-8"))
        if isinstance(c.get("custom_glossary"), dict):
            custom = {str(k): str(v) for k, v in c["custom_glossary"].items()}
        if isinstance(c.get("glossary_overrides"), list):
            extra_conflicts = c["glossary_overrides"]

    res = extract_manuscript_glossary(txt, custom_glossary=custom, glossary_conflicts_check=extra_conflicts)
    write_json_atomic(Path(args.out), res)
    print(json.dumps({"entry_count": res["entry_count"], "conflicts": len(res["conflicts"]),
                      "drift_count": len(res["drift_findings"])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
