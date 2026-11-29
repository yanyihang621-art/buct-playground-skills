#!/usr/bin/env python3
"""Deterministic tiered QA verifier (must_fix vs warnings) for bilingual literature translations."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from decimal import Decimal, DecimalException
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from apply_translation import VERBATIM_ROLES, align_sentences, clause_order, copied_prose, verbatim_allowed
from extract_terms import load_seed_glossary
from pdf_utils import write_json_atomic
from segment_and_protect import CROSS_REF_RE, UNIT_EXPR, sentence_spans

LEFTOVER_TOKEN_RE = re.compile(r"__(?:EQ|CIT|REF|NUM)_\d+__")
PLACEHOLDER_RE = re.compile(r"\b(?:TODO|TBD|FIXME|PLACEHOLDER)\b|\[UNTRANSLATED\]", re.I)
NUMBER_RE = re.compile(r"[+\-−]?(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)(?:[eE][+\-−]?\d+)?")
EN_CLAUSE = re.compile(r"(?<=[.!?;])\s+(?=[A-Z])|,\s*(?:but|whereas|while)\s+", re.I)
ZH_CLAUSE = re.compile(r"[。！？；]|[，,]\s*(?:而|但(?:是)?|却)")
ZH_ANY_CLAUSE = re.compile(r"[。！？；，,]+")
MODAL_RULE = {
    "en_patterns": [r"\b(?:may|might|possibly)\b"],
    "zh_markers": ["可能", "也许", "或许", "或能", "可望", "或可", "有望", "可以", "可"],
    "certainty_inversions": ["必然", "必定", "确定无疑", "毫无疑问", "绝对"],
}

_LOCALIZED_PREFIXES = {
    "figure": ("图", "Figure", "Fig.", "Fig"),
    "table": ("表", "Table", "Tab.", "Tab"),
    "section": ("第", "节", "Section", "Sec.", "Sec"),
    "equation": ("式", "公式", "方程", "Eq.", "Eq", "Equation", "("),
    "scheme": ("方案", "流程", "图式", "Scheme"),
}


SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺", "0123456789-+")
POWER = re.compile(r"(?:(?P<mantissa>[+\-]?(?:\d+(?:\.\d+)?|\.\d+))\s*(?:×|[x*·]|\\times)\s*)?10\s*\^\s*\{?(?P<exponent>[+\-]?\d+)\}?")
WORD_COUNTS = {word: str(n) for n,word in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
WORD_COUNTS.update({word: str(n) for n,word in enumerate("first second third fourth fifth".split(), 1)})
ZH_DIGITS = dict(zip("零一二两三四五六七八九十", ("0","1","2","2","3","4","5","6","7","8","9","10")))
MEASURE = re.compile(rf"(?<![A-Za-z0-9])({NUMBER_RE.pattern})\s*({UNIT_EXPR})(?![A-Za-z0-9_])")


def _norm_num(raw: str) -> str:
    try:
        val = Decimal(raw.replace("−", "-").replace(",", ""))
        # Remove insignificant trailing zeroes without rounding long identifiers.
        sign, digits, power = val.as_tuple()
        digits = list(digits)
        while len(digits) > 1 and digits[-1] == 0:
            digits.pop()
            power += 1
        return str(Decimal((sign, digits, power))) if val else "0"
    except (ValueError, DecimalException):
        return raw


def _notation(text: str) -> str:
    text = text.replace("−", "-").replace("％", "%")
    text = re.sub(r"10([⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)", lambda m: "10^" + m[1].translate(SUPERSCRIPTS), text)
    return POWER.sub(lambda m: (m["mantissa"] or "1") + "e" + m["exponent"], text)


def numbers(text: str) -> Counter:
    return Counter(_norm_num(n) for n in NUMBER_RE.findall(_notation(text)))


def _word_counts(text: str) -> Counter:
    values = [WORD_COUNTS[w.lower()] for w in re.findall(r"\b(?:" + "|".join(WORD_COUNTS) + r")\b", text, re.I)]
    counts = r"[零一二两三四五六七八九十]+"
    for match in re.finditer(rf"第({counts})|({counts})(?=\s*[个组种轮步次项套份类层对条名级])", text):
        word = match[1] or match[2]
        if word in ZH_DIGITS:
            values.append(ZH_DIGITS[word])
        elif word.count("十") == 1:
            tens, units = word.split("十")
            if tens in ("", *ZH_DIGITS) and units in ("", *ZH_DIGITS):
                values.append(str(10 * int(ZH_DIGITS.get(tens, "1")) + int(ZH_DIGITS.get(units, "0"))))
    return Counter(_norm_num(v) for v in values)


def _quantity_difference(source: str, target: str) -> tuple[Counter, Counter]:
    """Only match written number words against an explicit digit on the other side.
    Indefinites and lexicalized expressions alone do not establish measured quantities."""
    expected, actual = numbers(source), numbers(target)
    source_words, target_words = _word_counts(source), _word_counts(target)
    missing_digits, added_digits = expected - actual, actual - expected
    missing = missing_digits - target_words
    added = added_digits - source_words
    residual_source, residual_target = source_words - added_digits, target_words - missing_digits
    # English articles and Chinese classifiers, and words such as 统一/每一层,
    # can introduce a written "one" without referring to an extra quantity.
    residual_source.pop("1", None)
    residual_target.pop("1", None)
    if residual_source and residual_target:
        missing.update(residual_source - residual_target)
        added.update(residual_target - residual_source)
    return missing, added


def _measures(text: str) -> Counter:
    surface = re.sub(r"\$+(" + NUMBER_RE.pattern + r")\$+", r"\1", _notation(text))
    # Only an explicit point unit or an absolute delta on a percentage scale is
    # interchangeable with 百分点. A relative improvement stated as % stays a %.
    point_suffix = r"(?:个\s*)?百分点|(?:%|percent(?:age)?)\s*[- ]?points?\b|%\s*absolute\s+(?:improvement|gain|increase|decrease|difference)\b"
    point_prefix = r"(?:absolute\s+(?:improvement|gain|increase|decrease|difference)\s+(?:of\s+)?|绝对(?:提高|提升|增加|降低|减少|差值)(?:了|为)?)"
    surface = re.sub(rf"({NUMBER_RE.pattern})\s*(?:{point_suffix})", r"\1 PPOINT", surface, flags=re.I)
    surface = re.sub(rf"{point_prefix}\s*({NUMBER_RE.pattern})\s*%", r"\1 PPOINT", surface, flags=re.I)
    measures = Counter((_norm_num(n), unit.replace("µ", "μ")) for n, unit in MEASURE.findall(surface))
    measures.update((_norm_num(n), "percentage_point") for n in re.findall(rf"({NUMBER_RE.pattern})\s+PPOINT", surface))
    return measures


COMPARISONS = {
    "≤": r"<=|≤|at most|no more than|不超过|至多|不高于|小于等于",
    "≥": r">=|≥|at least|no less than|不少于|不低于|至少|大于等于",
    "<": r"<|less than|below|低于|小于",
    ">": r">|greater than|above|高于|大于|超过",
    "±": r"±|\+/-|正负",
    "~": r"≈|~|approximately|about|大约|约为|约",
}


def _bounds(text: str) -> Counter:
    patterns = "|".join("(?P<op%d>%s)" % (i, pattern) for i, pattern in enumerate(COMPARISONS.values()))
    regex = re.compile(rf"(?:{patterns})\s*为?\s*(?P<num>{NUMBER_RE.pattern})", re.I)
    keys = list(COMPARISONS)
    matches = Counter()
    for hit in regex.finditer(_notation(text)):
        op = next(keys[i] for i in range(len(keys)) if hit.group(f"op{i}") is not None)
        matches[(op, _norm_num(hit["num"]))] += 1
    return matches


def _citation_surface(text: str) -> str:
    text = text.translate(str.maketrans("（）［］，；、–—", "()[],;,--"))
    text = re.sub(r"\s*([()[\],;\-])\s*", r"\1", text)
    # Allow list punctuation variants, keeping every author, year, suffix and its position.
    text = re.sub(r"\[([\d,;\-]+)\]", lambda m: "[" + m[1].replace(";", ",") + "]", text)
    return re.sub(r"(\d{4}[a-z]?)[;,](?=[A-Z])", r"\1;", text)


def _crossref_preserved(kind: str, num: str, raw: str, target: str) -> bool:
    if raw in target:
        return True
    num_esc = re.escape(num)
    if kind == "table":
        return bool(re.search(rf"(?:表|Tables?|Tabs?\.?)\s*{num_esc}(?![0-9A-Za-z])", target, re.I))
    if kind == "figure":
        return bool(re.search(rf"(?:图|Figures?|Figs?\.?)\s*{num_esc}(?![0-9A-Za-z])", target, re.I))
    if kind == "section":
        return bool(re.search(rf"(?:第\s*{num_esc}\s*[节章节]|{num_esc}\s*节|(?:Sections?|Secs?\.?)\s*{num_esc}(?![0-9A-Za-z]))", target, re.I))
    if kind == "equation":
        return bool(re.search(rf"(?:(?:公?式|方程|Eqs?\.?|Equations?)\s*\(?{num_esc}\)?|\(\s*{num_esc}\s*\))", target, re.I))
    if kind == "scheme":
        return bool(re.search(rf"(?:方案|流程|图式|Schemes?)\s*{num_esc}(?![0-9A-Za-z])", target, re.I))
    return num in target


def _semantic_source(source: str) -> str:
    # The additive "not only ... but also" implies neither negation nor exclusivity.
    return re.sub(r"\b(?:not\s+(?:only|merely|just)|no\s+(?:more|less)\s+than)\b", "", source, flags=re.I)


def scope_preserved(source: str, target: str, rule: Dict[str, Any], terms=()) -> bool:
    def matches(clause: str) -> bool:
        return any(re.search(p, clause, re.I) for p in rule["en_patterns"])

    source = _semantic_source(source)
    if not matches(source):
        return True
    markers = rule["zh_markers"]
    if not any(m in target for m in markers):
        return False
    left = [part.strip() for part in EN_CLAUSE.split(source) if part.strip()]
    right = [part.strip() for part in ZH_CLAUSE.split(target) if part.strip()]
    order = clause_order(left, right, terms)
    if order is not None:
        return all(not matches(en) or any(m in right[j] for m in markers) for en, j in zip(left, order))
    return True


def verify_bilingual_translation(
    bilingual_doc: Dict[str, Any],
    segments_data: Dict[str, Any],
    glossary_data: Dict[str, Any],
    seed_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Run tiered 7-check deterministic QA and return structured must_fix + warnings report."""
    seed = load_seed_glossary(seed_path)
    negation_pairs = seed.get("negation_pairs") or [
        {
            "en_patterns": [r"\bnot\b", r"\bnever\b", r"\bno\s+", r"\bwithout\b", r"\bunable\s+to\b", r"\bfailed\s+to\b"],
            "zh_markers": ["不", "未", "无", "没有", "非", "不能", "无法", "未能", "缺乏"],
        }
    ]
    target_lang = str(bilingual_doc.get("target_lang") or "zh-CN")
    terms = glossary_data.get("entries", [])
    src_segs = segments_data.get("segments", [])
    bi_segs = bilingual_doc.get("segments", [])
    doc_status = bilingual_doc.get("status", "completed")
    input_doc_status = segments_data.get("doc_status", "completed")

    violations: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    human_review: List[Dict[str, Any]] = []

    # 1. Status honesty
    status_ok = True
    uncertainties = bilingual_doc.get("uncertainties", [])
    has_high_scan_issue = any(
        u.get("code") in ("ocr_unavailable", "scanned_no_text", "garbled_font_cid") or u.get("severity") == "high"
        for u in uncertainties
    )
    if input_doc_status == "refused" and doc_status != "refused":
        status_ok = False
        violations.append({"check": "status_honesty", "message": "Refused/encrypted source must produce status='refused'."})
    elif (input_doc_status == "partial" or has_high_scan_issue or (doc_status != "refused" and len(bi_segs) == 0)) and doc_status == "completed":
        status_ok = False
        violations.append({"check": "status_honesty", "message": "Partial/scanned/empty source cannot claim status='completed'."})

    if doc_status == "refused":
        return {
            "schema_version": "reading-03-qa/v2",
            "passed": status_ok,
            "doc_status": doc_status,
            "metrics": {
                "segment_count": 0,
                "translated_count": 0,
                "verbatim_count": 0, "pending_count": 0, "verified_sentence_pairs": 0,
                "alignment_completeness": 1.0 if len(src_segs) == len(bi_segs) == 0 else 0.0,
                "protected_token_fidelity": 1.0,
                "terminology_consistency": 1.0,
                "negation_preservation": 1.0,
                "locked_term_count": glossary_data.get("entry_count", 0),
                "uncertainty_count": len(bilingual_doc.get("uncertainties", [])),
            },
            "checks": {"status_honesty": status_ok},
            "violations": violations,
            "must_fix": violations,
            "warnings": [],
            "human_review_items": bilingual_doc.get("uncertainties", []),
        }

    # 2. Alignment completeness (1-to-1 ordered IDs, non-empty target)
    src_ids = [s["segment_id"] for s in src_segs]
    bi_ids = [s["segment_id"] for s in bi_segs]
    source_by_id = {seg["segment_id"]: seg for seg in src_segs}
    wrong_sources = [
        seg["segment_id"] for seg in bi_segs if seg["segment_id"] in source_by_id
        and any(seg.get(k) != source_by_id[seg["segment_id"]].get(k)
                for k in ("source_text", "page", "block_id", "role"))
    ]
    empty_targets = [s["segment_id"] for s in bi_segs if not str(s.get("target_text", "")).strip()]
    align_ok = (src_ids == bi_ids) and (len(set(bi_ids)) == len(bi_ids)) and (len(empty_targets) == 0) and not wrong_sources
    for issue in uncertainties:
        if issue.get("code") in ("duplicate_translation_id", "unknown_translation_id", "conflicting_sentence_targets",
                                 "invalid_sentence_targets", "malformed_translation_row"):
            align_ok = False
            violations.append({"check": "alignment_completeness", **issue})
    if not align_ok:
        violations.append(
            {
                "check": "alignment_completeness",
                "missing_or_extra": list(set(src_ids) ^ set(bi_ids)),
                "empty_targets": empty_targets,
                "wrong_source_anchors": wrong_sources,
            }
        )

    # 3. Protected token fidelity (equations, citations, cross-refs with Chinese localization, unit-bearing numbers)
    total_tokens = 0
    preserved_tokens = 0
    for seg in bi_segs:
        original = source_by_id.get(seg["segment_id"], {})
        tokens = original.get("protected_tokens") or {}
        tgt = str(seg.get("target_text", ""))
        src = str(original.get("source_text", ""))
        measures_ok = _measures(src) == _measures(tgt) and _bounds(src) == _bounds(tgt)
        digit_values_ok = not any(_quantity_difference(src, tgt))
        src_citations = _citation_surface(src)
        tgt_citations = _citation_surface(tgt)
        for key, val in tokens.items():
            total_tokens += 1
            if key.startswith("__CIT_"):
                canonical = _citation_surface(val)
                if tgt_citations.count(canonical) == src_citations.count(canonical) > 0:
                    preserved_tokens += 1
                    continue
            if key.startswith("__REF_"):
                m = CROSS_REF_RE.search(val)
                if m:
                    from segment_and_protect import _crossref_kind
                    kind = _crossref_kind(m.group(1))
                    if _crossref_preserved(kind, m.group(2), val, tgt):
                        preserved_tokens += 1
                        continue
            if key.startswith("__NUM_"):
                if measures_ok and digit_values_ok:
                    preserved_tokens += 1
                    continue
            if key.startswith("__EQ_") and re.fullmatch(r"\$+\s*" + NUMBER_RE.pattern + r"\s*\$+", _notation(val)):
                if measures_ok and digit_values_ok:
                    preserved_tokens += 1
                    continue
            expected_count = src.count(val)
            actual_count = tgt.count(val)
            if actual_count >= 1 and actual_count == expected_count:
                preserved_tokens += 1
            else:
                violations.append(
                    {
                        "check": "protected_token_fidelity",
                        "segment_id": seg["segment_id"],
                        "token_value": val,
                        "expected_count": expected_count,
                        "actual_count": actual_count,
                    }
                )
    token_fidelity = 1.0 if total_tokens == 0 else round(preserved_tokens / total_tokens, 4)
    tokens_ok = (preserved_tokens == total_tokens)

    # 4. Numeric fidelity
    quantities_ok = True
    for seg in bi_segs:
        original = source_by_id.get(seg["segment_id"], {})
        source_text, target_text = original.get("source_text", ""), seg.get("target_text", "")
        missing, added = _quantity_difference(source_text, target_text)
        if missing or added:
            quantities_ok = False
            violations.append({
                "check": "numeric_fidelity",
                "segment_id": seg["segment_id"],
                "missing": list(missing.elements()), "added": list(added.elements()),
            })
        elif _measures(source_text) != _measures(target_text):
            quantities_ok = False
            violations.append({"check": "numeric_fidelity", "segment_id": seg["segment_id"],
                               "message": "A measured quantity is attached to a different unit."})
        elif _bounds(source_text) != _bounds(target_text):
            quantities_ok = False
            violations.append({"check": "numeric_fidelity", "segment_id": seg["segment_id"],
                               "message": "Confirm the comparison, approximation or uncertainty associated with the value."})

    # 5. Sentence alignment & omission / swapped-quantity detection
    sentence_ok = True
    paired_sentences = 0
    for seg in bi_segs:
        original = source_by_id.get(seg["segment_id"])
        if (not original or seg.get("role") not in {"body", "abstract", "caption", "footnote", "table_cell", "table_note"}
                or seg.get("status") not in {"translated", "uncertain"}):
            continue
        src, tgt = original["source_text"], seg["target_text"]
        spans = sentence_spans(src)
        pairs = seg.get("sentence_alignment") or align_sentences(original, tgt, terms=terms)
        parts = [p.get("target_text", "").strip() for p in pairs]
        natural_parts = [s.strip() for s in re.findall(r"[^。！？]+[。！？]*", tgt) if s.strip()]
        reordered = (Counter(parts) == Counter(natural_parts) and
                     clause_order([src[a:b] for a,b in spans], natural_parts, terms) is not None)
        if not pairs or len(pairs) != len(spans) or (
            not reordered and "".join(parts).replace(" ", "")
            != tgt.strip().replace(" ", "")
        ):
            # Distinguish natural clause merging from genuine sentence omission
            zh_clauses = [c.strip() for c in ZH_ANY_CLAUSE.split(tgt) if c.strip()]
            explicit_bad_map = bool(seg.get("sentence_alignment")) and len(seg["sentence_alignment"]) != len(spans)
            # A short Chinese rendering alone does not establish an omission.
            # If every separate Chinese sentence maps to a distinct measured source
            # sentence and a further independent observation has no slot, request its translation.
            quantified = [numbers(src[a:b]) for a,b in spans if numbers(src[a:b])]
            unaccounted = (len(spans) > len(natural_parts) >= 2
                           and len(quantified) == len(natural_parts) == len(zh_clauses)
                           and all(q == numbers(t) for q,t in zip(quantified, natural_parts)))
            if explicit_bad_map or unaccounted:
                sentence_ok = False
                violations.append({
                    "check": "sentence_alignment",
                    "segment_id": seg["segment_id"],
                    "source_sentence_count": len(spans),
                    "target_clause_count": len(zh_clauses),
                    "message": "Suspected omitted sentence or mismatched sentence_targets; reconcile against source sentences.",
                })
            else:
                warnings.append({
                    "check": "sentence_alignment",
                    "segment_id": seg["segment_id"],
                    "source_sentence_count": len(spans),
                    "message": "Chinese sentence boundaries differ; review source propositions against the combined wording.",
                })
            continue
        for pair, (a, b) in zip(pairs, spans):
            target = str(pair.get("target_text", ""))
            reason = ""
            if (pair.get("source_start"), pair.get("source_end"), pair.get("source_text")) != (a, b, src[a:b]) or not target.strip():
                reason = "Missing translation or incorrect source offset."
            elif len(spans) > 1 and any(_quantity_difference(src[a:b], target)):
                reason = "Quantity or identifier is missing, changed or attached to a different sentence."
            elif len(spans) > 1 and any(
                any(re.search(p, _semantic_source(src[a:b]), re.I) for p in rule["en_patterns"])
                and not scope_preserved(src[a:b], target, rule, terms)
                for rule in negation_pairs
            ):
                reason = "Check which sentence contains this negation or qualifier."
            if reason:
                sentence_ok = False
                violations.append({
                    "check": "sentence_alignment",
                    "segment_id": seg["segment_id"],
                    "sentence_id": pair.get("sentence_id"),
                    "source_text": src[a:b],
                    "message": reason,
                })
            else:
                paired_sentences += 1

    # 6. Terminology consistency across all translatable segments
    locked_entries = [e for e in glossary_data.get("entries", []) if e.get("status") in ("locked", "keep_verbatim")]
    term_checks = 0
    term_hits = 0
    recommendation_misses = {}
    for seg in bi_segs:
        if seg.get("role") in VERBATIM_ROLES or seg.get("status") == "verbatim":
            continue
        src = str(seg.get("source_text", ""))
        tgt = str(seg.get("target_text", ""))
        for entry in terms:
            variants = [entry["source_term"]] + list(entry.get("aliases", []))
            appeared = any(
                re.search(rf"(?<![A-Za-z0-9\-]){re.escape(v)}(?![A-Za-z0-9\-])", src, re.IGNORECASE)
                for v in variants
            )
            if not appeared:
                continue
            core = entry.get("core_zh") or entry["target_zh"]
            full = entry["target_zh"]
            hit = full in tgt or (core and core in tgt)
            if entry.get("status") == "proposed":
                if not hit:
                    seen = recommendation_misses.setdefault(entry["source_term"], [])
                    if len(seen) < 3:
                        seen.append(seg["segment_id"])
                continue
            term_checks += 1
            if hit:
                term_hits += 1
            else:
                violations.append(
                    {
                        "check": "terminology_consistency",
                        "segment_id": seg["segment_id"],
                        "source_term": entry["source_term"],
                        "expected_zh": entry["target_zh"],
                    }
                )
    term_consistency = 1.0 if term_checks == 0 else round(term_hits / term_checks, 4)
    terms_ok = (term_hits == term_checks)
    for term, ids in recommendation_misses.items():
        warnings.append({"check": "recommended_term", "term": term, "sample_segments": ids,
                         "message": "Reference rendering differs. Confirm the chosen meaning and consistent usage."})

    # 7. Negation, scope, and modal certainty-inversion check
    neg_checks = 0
    neg_hits = 0
    for seg in bi_segs:
        if seg.get("role") in VERBATIM_ROLES or seg.get("status") == "verbatim":
            continue
        src = str(seg.get("source_text", ""))
        tgt = str(seg.get("target_text", ""))
        masked_src = seg.get("masked_text", src)
        masked_tgt = tgt
        for key, value in seg.get("protected_tokens", {}).items():
            masked_tgt = masked_tgt.replace(value, key)

        for pair in negation_pairs:
            has_en_neg = any(re.search(p, _semantic_source(src), re.IGNORECASE) for p in pair.get("en_patterns", []))
            if not has_en_neg:
                continue
            neg_checks += 1
            if scope_preserved(masked_src, masked_tgt, pair, terms):
                neg_hits += 1
                source_clauses = [s for s in EN_CLAUSE.split(masked_src) if s.strip()]
                target_clauses = [s for s in ZH_CLAUSE.split(masked_tgt) if s.strip()]
                if len(source_clauses) > 1 and clause_order(source_clauses, target_clauses, terms) is None:
                    warnings.append({"check": "polarity_scope_review", "segment_id": seg["segment_id"],
                                     "message": "A qualifier is present; confirm the subject and clause it governs."})
            else:
                violations.append(
                    {
                        "check": "negation_and_scope_preservation",
                        "segment_id": seg["segment_id"],
                        "message": "Source negation/scope qualifier missing corresponding target marker.",
                    }
                )

        # Modal check: certainty inversion is a blocking violation; mild omission is a warning
        has_modal = any(re.search(p, src, re.IGNORECASE) for p in MODAL_RULE["en_patterns"])
        if has_modal and not scope_preserved(masked_src, masked_tgt, MODAL_RULE):
            neg_checks += 1
            if any(inv in tgt for inv in MODAL_RULE["certainty_inversions"]):
                violations.append(
                    {
                        "check": "negation_and_scope_preservation",
                        "segment_id": seg["segment_id"],
                        "message": "Tentative modal (may/might/possibly) was inverted into certainty expression.",
                    }
                )
            else:
                neg_hits += 1
                warnings.append(
                    {
                        "check": "modal_hedge_caution",
                        "segment_id": seg["segment_id"],
                        "message": "Tentative modal (may/might/possibly) has no explicit Chinese hedging marker; verify tone.",
                    }
                )
        elif has_modal:
            neg_checks += 1
            neg_hits += 1

    neg_ratio = 1.0 if neg_checks == 0 else round(neg_hits / neg_checks, 4)
    neg_ok = not any(v.get("check") == "negation_and_scope_preservation" for v in violations)

    # 8. Placeholder & untranslated prose leakage check
    leak_ok = True
    for seg in bi_segs:
        tgt = str(seg.get("target_text", ""))
        if LEFTOVER_TOKEN_RE.search(tgt) or PLACEHOLDER_RE.search(tgt):
            leak_ok = False
            violations.append(
                {
                    "check": "placeholder_and_leakage_check",
                    "segment_id": seg["segment_id"],
                    "message": "Unresolved placeholder token or TODO marker remained in target_text.",
                }
            )
        original = source_by_id.get(seg["segment_id"], {})
        if original and (seg.get("status") == "untranslatable" or copied_prose(original, tgt, locked_entries, target_lang=target_lang)):
            leak_ok = False
            violations.append({"check": "placeholder_and_leakage_check", "segment_id": seg["segment_id"],
                               "message": "Translation missing or source prose copied."})
        if seg.get("status") == "verbatim" and original and not verbatim_allowed(original, locked_entries, target_lang):
            status_ok = False
            violations.append({"check": "status_honesty", "segment_id": seg["segment_id"],
                               "message": "Prose marked verbatim needs a translation."})
        if doc_status == "completed" and seg.get("status") in ("uncertain", "untranslatable"):
            status_ok = False
            violations.append({"check": "status_honesty", "segment_id": seg["segment_id"],
                               "message": "Pending segments prevent a completed result."})

    for t in bilingual_doc.get("tables_bilingual", []):
        if t.get("is_image_table") or t.get("status") not in ("extracted", "ok"):
            human_review.append(
                {
                    "item": t.get("table_id"),
                    "pages": t.get("pages", []),
                    "reason": f"Image or partial table (`{t.get('status')}`) requires human visual verification.",
                }
            )
    for u in bilingual_doc.get("uncertainties", []):
        human_review.append(u)

    checks = {
        "status_honesty": status_ok,
        "alignment_completeness": align_ok,
        "protected_token_fidelity": tokens_ok,
        "numeric_fidelity": quantities_ok,
        "sentence_alignment": sentence_ok,
        "terminology_consistency": terms_ok,
        "negation_and_scope_preservation": neg_ok,
        "placeholder_and_leakage_check": leak_ok,
    }
    passed = all(checks.values())

    return {
        "schema_version": "reading-03-qa/v2",
        "passed": passed,
        "doc_status": doc_status,
        "metrics": {
            "segment_count": len(bi_segs),
            "translated_count": sum(1 for s in bi_segs if s.get("status") == "translated"),
            "verbatim_count": sum(1 for s in bi_segs if s.get("status") == "verbatim"),
            "verified_sentence_pairs": paired_sentences,
            "pending_count": sum(1 for s in bi_segs if s.get("status") in ("uncertain", "untranslatable")),
            "alignment_completeness": 1.0 if align_ok else 0.0,
            "protected_token_fidelity": token_fidelity,
            "terminology_consistency": term_consistency,
            "negation_preservation": neg_ratio,
            "locked_term_count": len(locked_entries),
            "uncertainty_count": len(bilingual_doc.get("uncertainties", [])),
        },
        "checks": checks,
        "violations": violations,
        "must_fix": violations,
        "warnings": warnings,
        "human_review_items": human_review,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify bilingual literature translation quality & fidelity.")
    parser.add_argument("--bilingual", required=True, help="Path to bilingual_doc.json")
    parser.add_argument("--segments", required=True, help="Path to segments.json")
    parser.add_argument("--glossary", required=True, help="Path to glossary.json")
    parser.add_argument("--out", required=True, help="Output qa_report.json path")
    args = parser.parse_args()

    bi = json.loads(Path(args.bilingual).read_text(encoding="utf-8"))
    segs = json.loads(Path(args.segments).read_text(encoding="utf-8"))
    glos = json.loads(Path(args.glossary).read_text(encoding="utf-8"))

    report = verify_bilingual_translation(bi, segs, glos)
    write_json_atomic(Path(args.out), report)
    print(json.dumps({"passed": report["passed"], "checks": report["checks"], "must_fix_count": len(report["must_fix"]), "warnings_count": len(report["warnings"])}, ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
