#!/usr/bin/env python3
"""Extract domain terms, scoped acronym lifecycle checks, custom glossary conflicts, and drift audits."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from text_utils import write_json_atomic

PAREN_ACR_RE = re.compile(r"[(（]([^()（）\n]{2,140})[)）]")
TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9]{1,5}(?:'s|’s|s)?(?![A-Za-z0-9])")
CHEM_ACR_RE = re.compile(r"\b([A-Z]{2,8}(?:-[A-Z0-9][A-Za-z0-9]+)*)\b")
STOP_ACRS = {"PDF", "URL", "DOI", "THE", "AND", "FOR", "FIG", "TAB", "HTTP", "HTTPS", "JSON", "DOCX", "UTF"}
STAT_SYMBOLS = frozenset({"SD", "SE", "CI"})
UNIVERSAL_ALLOWLIST = frozenset({
    "AIDS", "DNA", "HIV", "IQ", "RNA", "mRNA", "EU", "UK", "UN", "US", "USA",
    "BA", "BSc", "MA", "MD", "MSc", "PhD", "AM", "PM",
    "DOI", "ISBN", "ISSN", "ORCID", "PDF", "URL", "HTTP", "HTTPS", "JSON", "DOCX", "UTF",
    "GHz", "GPa", "MHz", "MPa", "kHz", "kPa",
})
ELEMENTS = frozenset(
    "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As "
    "Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu "
    "Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np "
    "Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og".split()
)
_ELEMENT_PART = re.compile(r"([A-Z][a-z]?)\d*")
_ROMAN_UP_TO_39 = re.compile(r"^(?:X{0,3})(?:IX|V?I{0,3}|IV)$")
_STAGE_ROMAN = re.compile(r"^(?:[IVXLC]+)(?:[A-Da-d]\d?)?$")
_NUMBERING_CTX = re.compile(
    r"(?i:\b(?:table|figure|fig\.?|box|section|chapter|part|appendix|volume|phase|stage|"
    r"grade|type|class|level|tier|category|study|experiment)\s*(?:[IVXLC]+[A-Da-d]?\d?[\s,&/-]*(?:and|or|to|through)?\s*)*|第\s*)$"
)
_STAGE_AFTER = re.compile(r"^\s*[期级型类]")

_EXAMPLE_LEAD = re.compile(r"^(?:e\.?\s*g\.?|see|cf\.|for\s+example|for\s+instance|such\s+as|including|例如|比如|诸如|包括|参见|详?见\s*第)\b", re.I)
_NAMING_OR_RESTATE = re.compile(r"^(?:i\.?\s*e\.?|namely|that\s+is|hereafter|abbreviated\s+as|aka|referred\s+to\s+as|以下简称|简称|即|亦即)\s*[:：,，]?\s*", re.I)

_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
_TABLE_LINE_RE = re.compile(r"^\s*\|")
_CAPTION_LINE_RE = re.compile(r"^\s*(?:Figure|Fig\.?|Table|Scheme|Box|附?[图表])\s*(?:\d+|[IVXLCM]+|[一二三四五六七八九十]+)\s*[.:：|]", re.I)
_REF_HEADINGS = {"references", "reference list", "bibliography", "works cited", "literature cited", "参考文献", "引用文献"}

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


def _strip_plural_possessive(tok: str) -> str:
    if tok.endswith(("'s", "’s")):
        tok = tok[:-2]
    elif tok.endswith("s") and len(tok) >= 3:
        base = tok[:-1]
        if sum(c.isupper() for c in base) >= 2:
            return base
    return tok


def _is_chem_formula(token: str) -> bool:
    if not any(c.isdigit() for c in token):
        return False
    parts = list(_ELEMENT_PART.finditer(token))
    return "".join(m.group(0) for m in parts) == token and all(m.group(1) in ELEMENTS for m in parts)


def _is_candidate_acronym(token: str, *, allow_extra: set[str] | None = None) -> bool:
    base = _strip_plural_possessive(token)
    if not (2 <= len(base) <= 6 and base.isascii() and base.isalnum() and base[0].isalpha()):
        return False
    upper = sum(c.isupper() for c in base)
    lower = sum(c.islower() for c in base)
    if upper < 2 or lower > upper:
        return False
    if base in STAT_SYMBOLS or base in UNIVERSAL_ALLOWLIST or (allow_extra and base in allow_extra):
        return False
    if _is_chem_formula(base):
        return False
    if _ROMAN_UP_TO_39.fullmatch(base) and base != "IV":
        return False
    return True


def _words_spell_acronym(phrase: str, acr: str) -> bool:
    parts = [p for p in re.split(r"[\s-]+", phrase.strip()) if p]
    if not parts:
        return False
    target = acr.upper().replace("-", "")
    for start in range(len(parts)):
        window = parts[start:]
        significant = [w for w in window if w.lower() not in {"of", "and", "for", "the", "in", "to", "a", "an"}]
        for grp in (window, significant):
            initials = "".join(w[0].upper() for w in grp if w and w[0].isalpha())
            if initials == target:
                return True
    return False


def _partition_scopes(text: str) -> Dict[str, List[Tuple[int, str]]]:
    """Split manuscript lines into body, abstract_en, and abstract_zh scopes while masking code/refs/tables."""
    scopes: Dict[str, List[Tuple[int, str]]] = {"abstract_en": [], "abstract_zh": [], "body": []}
    lines = text.splitlines()
    in_frontmatter = len(lines) > 0 and lines[0].strip() == "---"
    in_fence = False
    cur_scope = "body"
    cur_level = 9
    excluded = False

    for idx, raw in enumerate(lines, 1):
        s = raw.strip()
        if idx == 1 and in_frontmatter:
            continue
        if in_frontmatter:
            if s in ("---", "..."):
                in_frontmatter = False
            continue
        if _FENCE_RE.match(raw):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        hm = _HEADING_RE.match(raw)
        if hm:
            lvl = len(hm.group(1))
            title = hm.group(2).strip().casefold()
            excluded = title in _REF_HEADINGS
            if not excluded:
                if title in {"abstract", "english abstract", "英文摘要"}:
                    cur_scope, cur_level = "abstract_en", lvl
                elif title in {"摘要", "中文摘要", "chinese abstract"}:
                    cur_scope, cur_level = "abstract_zh", lvl
                elif cur_scope != "body" and lvl <= cur_level:
                    cur_scope, cur_level = "body", 9
                elif lvl <= 2 and title not in {"abstract", "摘要"}:
                    cur_scope, cur_level = "body", 9
            continue
        if excluded or _TABLE_LINE_RE.match(raw) or _CAPTION_LINE_RE.match(raw):
            continue
        clean = re.sub(r"<!--.*?-->|`[^`]*`|\$\$[^$]+\$\$|\$[^$\n]+\$|https?://\S+", " ", raw)
        clean = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", clean)
        if clean.strip():
            scopes[cur_scope].append((idx, clean))
    return scopes


def _scan_scoped_acronyms(text: str) -> List[Dict[str, Any]]:
    """Audit acronym definition-before-use, multiple definition, and undefined usage per scope."""
    findings: List[Dict[str, Any]] = []
    scopes = _partition_scopes(text)
    for scope_name, scoped_lines in scopes.items():
        if not scoped_lines:
            continue
        defs: Dict[str, List[int]] = {}
        uses: Dict[str, List[int]] = {}

        for lno, line in scoped_lines:
            masked_spans: List[Tuple[int, int]] = []
            for pm in PAREN_ACR_RE.finditer(line):
                inner = pm.group(1).strip()
                if _EXAMPLE_LEAD.match(inner):
                    continue
                items = [re.sub(r"""^['"“”‘’「」*_\s]+|['"“”‘’「」*_\s]+$""", "", p) for p in re.split(r"[,，;；]", inner) if p.strip()]
                if not items:
                    continue
                last = _NAMING_OR_RESTATE.sub("", items[-1]).strip()
                base = _strip_plural_possessive(last)
                if not _is_candidate_acronym(base):
                    continue
                prefix = line[:pm.start()].rstrip()
                has_en_exp = bool(len(items) >= 2 and _words_spell_acronym(items[-2], base))
                has_pre_en = bool(re.search(r"([A-Za-z][A-Za-z-]*(?:\s+[A-Za-z][A-Za-z-]*){0,9})\s*$", prefix) and _words_spell_acronym(prefix.split("。")[-1].split(".")[-1], base))
                has_pre_zh = bool(re.search(r"[\u4e00-\u9fff]{2,}\s*$", prefix))
                has_naming = bool(_NAMING_OR_RESTATE.search(inner))
                if has_en_exp or has_pre_en or has_pre_zh or has_naming:
                    defs.setdefault(base, []).append(lno)
                    masked_spans.append((pm.start(), pm.end()))

            for tm in TOKEN_RE.finditer(line):
                if any(s <= tm.start() and tm.end() <= e for s, e in masked_spans):
                    continue
                raw_tok = tm.group(0)
                base = _strip_plural_possessive(raw_tok)
                if _STAGE_ROMAN.fullmatch(base) and (
                    _NUMBERING_CTX.search(line[:tm.start()]) or _STAGE_AFTER.match(line[tm.end():])
                ):
                    continue
                if _is_candidate_acronym(base):
                    uses.setdefault(base, []).append(lno)

        all_acrs = sorted(set(defs) | set(uses))
        for acr in all_acrs:
            d_lines = defs.get(acr, [])
            u_lines = uses.get(acr, [])
            if not d_lines and u_lines:
                findings.append({
                    "kind": "undefined_acronym",
                    "scope": scope_name,
                    "acronym": acr,
                    "lines": u_lines[:10],
                    "message": f"[{scope_name}] '{acr}' used (lines {u_lines[:5]}) without a parenthetical definition in this scope.",
                })
            elif d_lines and u_lines and min(u_lines) < min(d_lines):
                findings.append({
                    "kind": "acronym_used_before_definition",
                    "scope": scope_name,
                    "acronym": acr,
                    "first_bare_line": min(u_lines),
                    "first_definition_line": min(d_lines),
                    "message": f"[{scope_name}] '{acr}' used at line {min(u_lines)} before its definition at line {min(d_lines)}.",
                })
            if len(d_lines) > 1:
                findings.append({
                    "kind": "acronym_defined_again",
                    "scope": scope_name,
                    "acronym": acr,
                    "lines": d_lines,
                    "message": f"[{scope_name}] '{acr}' defined {len(d_lines)} times at lines {d_lines}.",
                })
    return findings


def _abbreviation_definitions(text: str):
    """Only infer a definition when its initials explain the abbreviation."""
    for line in text.splitlines():
        for match in re.finditer(r"\(([A-Z][A-Z0-9\-]{1,10})\)", line):
            acr = match[1]
            words = re.search(r"((?:[A-Za-z][A-Za-z-]*[ \t]+){0,10}[A-Za-z][A-Za-z-]*)\s*$", line[:match.start()])
            if not words:
                continue
            tokens = words[1].split()
            for start in range(len(tokens) - 1, -1, -1):
                candidate = " ".join(tokens[start:])
                if _words_spell_acronym(candidate, acr):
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
                observed.setdefault(form, []).extend(hits)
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
        if tok in STOP_ACRS or not _is_candidate_acronym(tok):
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
    acronym_findings = _scan_scoped_acronyms(manuscript_text)

    return {
        "schema_version": "writing-02-glossary/v3",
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
        lines.append("### Scoped Acronym Audit Findings")
        for f in glossary["acronym_findings"]:
            lines.append(f"- **{f['kind']}** (`{f['acronym']}`, {f.get('scope', 'body')}): {f['message']}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract locked terminology glossary and audit drift/acronyms.")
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
    print(json.dumps({
        "entry_count": res["entry_count"],
        "conflicts": len(res["conflicts"]),
        "drift_count": len(res["drift_findings"]),
        "acronym_findings": len(res["acronym_findings"]),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
