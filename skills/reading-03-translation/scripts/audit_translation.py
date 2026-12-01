#!/usr/bin/env python3
"""Audit sentence-aligned scientific translations without judging semantic quality automatically."""

import argparse
import csv
import json
import hashlib
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

VERSION = "1.0.0"
STATUSES = {"pending", "translated", "preserved", "uncertain", "untranslated", "excluded"}
NUM_CORE = r"[+-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?"
NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_.])(?P<number>" + NUM_CORE + r")(?P<percent>\s*%)?")
UNITS = [
    "°C", "°F", "μm", "µm", "μL", "µL", "μg", "µg", "μM", "µM", "μmol", "µmol",
    "nm", "pm", "mm", "cm", "km", "nL", "mL", "nM", "mM", "fM", "pM", "nmol", "pmol",
    "mmol", "mol", "ng", "pg", "mg", "kg", "keV", "MeV", "GeV", "TeV", "eV", "kHz", "MHz", "GHz",
    "kPa", "MPa", "GPa", "kW", "kJ", "kcal", "cal", "atm", "bar", "rpm", "Hz", "Pa",
    "mV", "mA", "ms", "min", "h", "s", "V", "A", "W", "J", "g", "L", "M", "K", "m",
]
UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(?P<number>" + NUM_CORE + r")\s*(?P<unit>" + "|".join(re.escape(unit) for unit in sorted(UNITS, key=len, reverse=True)) + r")(?![A-Za-z])"
)
CITATION_RE = re.compile(r"\[\s*\d+\s*(?:(?:[-,;])\s*\d+\s*)*\]")
CITATION_PUNCT = str.maketrans({"［": "[", "］": "]", "，": ",", "；": ";", "–": "-", "—": "-"})
EQUATION_NUMBER_RE = re.compile(r"\(\s*\d+(?:\.\d+)*[a-z]?\s*\)")
DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+", re.I)
URL_RE = re.compile(r"https?://[^\s<>]+", re.I)
MATH_RE = re.compile(r"\$\$.*?\$\$|(?<!\$)\$[^$\n]+?\$(?!\$)|\\\(.*?\\\)|\\\[.*?\\\]", re.S)
LABEL_RE = re.compile(
    r"(?:(?<![A-Za-z])(?P<english>Fig(?:ure)?s?|Tables?|Eq(?:uation)?s?)|(?P<chinese>图|表|式|方程))"
    r"\s*\.?\s*\(?(?P<number>[Ss]?\d+(?:[.\u2013-]\d+)*)"
    r"(?P<panel>[A-Za-z](?![A-Za-z0-9])|\([A-Za-z]\))?\)?", re.I
)
RELATION_RE = re.compile(
    r"\b(?:no|not|never|neither|nor|without|unless|although|though|however|but|if|only\s+if|"
    r"provided\s+that|providing\s+that|because|therefore|thus|hence|due\s+to|may|might|could|"
    r"approximately|about|at\s+least|at\s+most|up\s+to|rather\s+than|except)\b",
    re.I,
)


def parse_args():
    """Parse CLI options for deterministic translation auditing."""
    arg_parser = argparse.ArgumentParser(description=__doc__)
    arg_parser.add_argument("--units", required=True, help="Expected source units JSONL")
    arg_parser.add_argument("--translations", required=True, help="Translated units JSONL")
    arg_parser.add_argument("--glossary", required=True, help="Locked glossary CSV")
    arg_parser.add_argument("--out", required=True, help="Audit report JSON")
    arg_parser.add_argument("--require-complete", action="store_true", help="Exit 2 when nonfinal or uncertain units remain")
    return arg_parser.parse_args()


def load_jsonl(path):
    """Load strict JSONL rows, rejecting duplicate keys and non-finite numeric literals."""
    def unique_pairs(pairs):
        mapping = {}
        for key, value in pairs:
            if key in mapping:
                raise ValueError(f"Duplicate JSON key: {key}")
            mapping[key] = value
        return mapping

    def invalid_constant(value):
        raise ValueError(f"Non-finite JSON number: {value}")

    parsed_rows = []
    with Path(path).open("r", encoding="utf-8-sig") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line, object_pairs_hook=unique_pairs, parse_constant=invalid_constant)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_number}: invalid JSON: {exc.msg}") from exc
            if not isinstance(record, dict):
                raise ValueError(f"{path}:{line_number}: each JSONL row must be an object")
            record["__line__"] = line_number
            parsed_rows.append(record)
    return parsed_rows


def load_glossary(path):
    """Read UTF-8 glossary CSV and validate all required columns."""
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required_columns = {"term_id", "source", "target", "source_variants", "forbidden_targets", "basis"}
        if reader.fieldnames is None or not required_columns.issubset(set(reader.fieldnames)):
            raise ValueError(f"{path}: glossary must contain columns {sorted(required_columns)}")
        glossary_rows = []
        for line_number, row in enumerate(reader, 2):
            entry = {key: (row.get(key) or "").strip() for key in required_columns}
            entry["__line__"] = line_number
            glossary_rows.append(entry)
        return glossary_rows


def normalized_for_checks(text):
    return str(text).replace("−", "-").replace("µ", "μ")


def number_counter(text):
    values = []
    for match in NUMBER_RE.finditer(normalized_for_checks(text)):
        number = match.group("number").replace(",", "")
        if number.startswith("+"):
            number = number[1:]
        if match.group("percent"):
            number += "%"
        values.append(number)
    return Counter(values)


def unit_counter(text):
    values = []
    for match in UNIT_RE.finditer(normalized_for_checks(text)):
        number = match.group("number").replace(",", "").lstrip("+")
        values.append(number + " " + match.group("unit").replace("µ", "μ"))
    return Counter(values)


def citation_counter(text):
    return Counter(re.sub(r"\s+", "", value) for value in CITATION_RE.findall(text.translate(CITATION_PUNCT)))


def equation_number_counter(text):
    normalized = str(text).replace("（", "(").replace("）", ")")
    return Counter(re.sub(r"\s+", "", value) for value in EQUATION_NUMBER_RE.findall(normalized))


def doi_counter(text):
    return Counter(value.rstrip(".,;，。；").lower() for value in DOI_RE.findall(text))


def url_counter(text):
    return Counter(value.rstrip(".,;，。；") for value in URL_RE.findall(text))


def math_counter(text):
    return Counter(value.strip() for value in MATH_RE.findall(text))

def label_counter(text):
    labels = Counter()
    for match in LABEL_RE.finditer(str(text).replace("（", "(").replace("）", ")")):
        label = (match["english"] or match["chinese"]).lower()
        kind = "figure" if label == "图" or label.startswith("fig") else "table" if label == "表" or label.startswith("table") else "equation"
        number = match["number"].lower().replace("–", "-")
        panel = (match["panel"] or "").strip("()").lower()
        labels[f"{kind}:{number}{panel}"] += 1
    return labels


def phrase_pattern(phrase):
    escaped = re.escape(phrase.strip())
    if not escaped:
        return None
    start = r"(?<![A-Za-z0-9_])" if phrase[0].isalnum() else ""
    end = r"(?![A-Za-z0-9_])" if phrase[-1].isalnum() else ""
    return re.compile(start + escaped + end, re.I)


def term_hits(source, entry):
    variants = [entry["source"]] + [value.strip() for value in entry["source_variants"].split("|") if value.strip()]
    hits = []
    for variant in variants:
        pattern = phrase_pattern(variant)
        if pattern and pattern.search(source):
            hits.append(variant)
    return hits


def counter_dict(counter):
    return {key: counter[key] for key in sorted(counter)}


def ratio(passed, total):
    return round(passed / total, 6) if total else None


def main():
    parsed_args = parse_args()
    report_path = Path(parsed_args.out).expanduser().resolve()
    if report_path in {Path(path).expanduser().resolve() for path in (parsed_args.units, parsed_args.translations, parsed_args.glossary)}:
        print("ERROR: audit output must not overwrite its input", file=sys.stderr)
        return 1
    report_path.parent.mkdir(parents=True, exist_ok=True)
    errors, warnings = [], []
    unit_issues = defaultdict(list)

    def record_issue(unit_id, code, message, severity="error"):
        bucket = errors if severity == "error" else warnings
        bucket.append({"unit_id": unit_id, "code": code, "message": message})
        unit_issues[unit_id].append({"severity": severity, "code": code, "message": message})

    try:
        expected_rows = load_jsonl(parsed_args.units)
        translation_rows = load_jsonl(parsed_args.translations)
        glossary_rows = load_glossary(parsed_args.glossary)
    except (OSError, UnicodeError, ValueError, csv.Error) as exc:
        report = {
            "tool": "audit_translation.py", "version": VERSION, "passed": False, "complete": False,
            "summary": {"fatal_input_error": True}, "errors": [{"unit_id": "", "code": "input_error", "message": str(exc)}],
            "warnings": [], "unit_issues": {},
        }
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    expected_by_id, expected_order = {}, []
    for row in expected_rows:
        unit_id = str(row.get("unit_id") or "")
        line_no = row["__line__"]
        if not unit_id:
            record_issue(f"units.jsonl:{line_no}", "missing_unit_id", "Expected unit has no unit_id")
            continue
        if unit_id in expected_by_id:
            record_issue(unit_id, "duplicate_expected_id", f"Duplicate expected unit at line {line_no}")
            continue
        if not isinstance(row.get("source"), str) or not row.get("source"):
            record_issue(unit_id, "missing_source", "Expected unit source must be a nonempty string")
        expected_by_id[unit_id] = row
        expected_order.append(unit_id)

    translations_by_id = {}
    for row in translation_rows:
        unit_id = str(row.get("unit_id") or "")
        line_no = row["__line__"]
        if not unit_id:
            record_issue(f"translation.jsonl:{line_no}", "missing_unit_id", "Translation row has no unit_id")
            continue
        if unit_id in translations_by_id:
            record_issue(unit_id, "duplicate_translation_id", f"Duplicate translation at line {line_no}")
            continue
        translations_by_id[unit_id] = row
        if unit_id not in expected_by_id:
            record_issue(unit_id, "unknown_translation_id", "Translation ID does not occur in expected units")

    glossary_by_id = {}
    for entry in glossary_rows:
        term_id = entry["term_id"]
        if not term_id or not entry["source"] or not entry["target"]:
            record_issue(f"glossary.csv:{entry['__line__']}", "invalid_glossary_row", "term_id, source and target are required")
            continue
        if term_id in glossary_by_id:
            record_issue(term_id, "duplicate_term_id", f"Duplicate glossary term_id at line {entry['__line__']}")
        glossary_by_id[term_id] = entry

    if not expected_order:
        record_issue("", "empty_expected_units", "No expected source units were provided")
    status_counts = Counter()
    metric_counts = Counter()
    element_checks = [
        ("number_mismatch", number_counter, "Numbers/percentages"),
        ("unit_mismatch", unit_counter, "Quantity units"),
        ("citation_mismatch", citation_counter, "Bracketed numeric citations"),
        ("equation_number_mismatch", equation_number_counter, "Parenthesized equation numbers"),
        ("doi_mismatch", doi_counter, "DOIs"),
        ("url_mismatch", url_counter, "URLs"),
        ("math_mismatch", math_counter, "LaTeX math spans"),
        ("label_mismatch", label_counter, "Figure, table and equation labels"),
    ]
    for unit_id in expected_order:
        source_row = expected_by_id[unit_id]
        row = translations_by_id.get(unit_id)
        source_text = str(source_row.get("source") or "")
        source_values_by_check = {code: check_fn(source_text) for code, check_fn, _ in element_checks}
        relation_triggers = sorted({match.group(0).lower() for match in RELATION_RE.finditer(source_text)})
        term_matches = {term_id: hits for term_id, entry in glossary_by_id.items()
                        if (hits := term_hits(source_text, entry))}
        current_status = row.get("status") if row else None
        if current_status != "excluded":
            # Include untranslated/pending units in applicable denominators; preserved entries still verify literal fidelity.
            for code, values in source_values_by_check.items():
                metric_counts[code + "_total"] += bool(values)
            if current_status != "preserved":
                metric_counts["relation_total"] += bool(relation_triggers)
                metric_counts["term_total"] += len(term_matches)
        if row is None:
            status_counts["missing"] += 1
            record_issue(unit_id, "missing_translation", "Required unit has no translation row")
            continue
        for field in ("paragraph_id", "pages", "source_type", "source"):
            if field not in row:
                record_issue(unit_id, "source_field_missing", f"Required traceability field {field} is absent")
            elif row[field] != source_row.get(field):
                record_issue(unit_id, "source_field_changed", f"{field} differs from the expected source unit")
        status = str(row.get("status") or "pending")
        status_counts[status] += 1
        if status not in STATUSES:
            record_issue(unit_id, "invalid_status", f"Unsupported status: {status}")
            continue
        target_text = row.get("target") or ""
        if not isinstance(target_text, str):
            record_issue(unit_id, "invalid_target", "target must be a string")
            continue
        note = str(row.get("translation_note") or "").strip()
        uncertainty = str(row.get("uncertainty") or "").strip()
        exclusion_reason = str(row.get("exclusion_reason") or "").strip()

        if status in {"translated", "preserved", "uncertain"} and not target_text.strip():
            record_issue(unit_id, "empty_target", f"Status {status} requires a nonempty target")
        if status in {"translated", "preserved", "uncertain"} and not note:
            record_issue(unit_id, "missing_translation_note", "A concise translation basis is required")
        if status == "preserved" and target_text != source_text:
            record_issue(unit_id, "preserved_text_changed", "Preserved target must exactly equal source")
        if status == "excluded" and not exclusion_reason:
            record_issue(unit_id, "missing_exclusion_reason", "Excluded content requires a reason")
        if status == "untranslated" and "⟦UNTRANSLATED:" not in target_text:
            record_issue(unit_id, "missing_untranslated_marker", "Untranslated target must contain ⟦UNTRANSLATED: reason⟧")
        if status == "untranslated" and not uncertainty and not exclusion_reason:
            record_issue(unit_id, "missing_untranslated_reason", "Untranslated content requires uncertainty or exclusion_reason")
        if status == "uncertain":
            if not uncertainty:
                record_issue(unit_id, "missing_uncertainty", "Uncertain translation requires a specific uncertainty")
            if "⟦UNCERTAIN:" not in target_text:
                record_issue(unit_id, "missing_uncertain_marker", "Uncertain target must contain ⟦UNCERTAIN: reason⟧")
        if status in {"translated", "preserved", "excluded"} and ("⟦UNCERTAIN:" in target_text or "⟦UNTRANSLATED:" in target_text):
            record_issue(unit_id, "marker_status_mismatch", "Final status conflicts with an unresolved translation marker")
        if status == "translated" and target_text.strip() == source_text.strip():
            record_issue(unit_id, "target_equals_source", "Possible untranslated text; verify intentional identity", "warning")

        term_ids = row.get("term_ids") or []
        if not isinstance(term_ids, list) or any(not isinstance(value, str) for value in term_ids):
            record_issue(unit_id, "invalid_term_ids", "term_ids must be an array of strings")
            term_ids = []
        unknown_terms = sorted(set(term_ids) - set(glossary_by_id))
        if unknown_terms:
            record_issue(unit_id, "unknown_term_id", f"Unknown glossary IDs: {unknown_terms}")

        checkable = status in {"translated", "preserved", "uncertain"} and bool(target_text)
        if checkable:
            for code, check_fn, label in element_checks:
                source_values, target_values = source_values_by_check[code], check_fn(target_text)
                if source_values != target_values:
                    record_issue(unit_id, code, f"{label} differ; source={counter_dict(source_values)}, target={counter_dict(target_values)}")
                if source_values and source_values == target_values:
                    metric_counts[code + "_passed"] += 1

            for term_id, hits in (term_matches.items() if status != "preserved" else ()):
                entry = glossary_by_id[term_id]
                term_ok = True
                if term_id not in term_ids:
                    term_ok = False
                    record_issue(unit_id, "term_id_missing", f"Source term {hits[0]!r} requires term_ids entry {term_id}")
                if not phrase_pattern(entry["target"]).search(target_text):
                    term_ok = False
                    record_issue(unit_id, "locked_term_missing", f"Source term {hits[0]!r} requires target {entry['target']!r}")
                forbidden = [value.strip() for value in entry["forbidden_targets"].split("|") if value.strip()]
                present_forbidden = [value for value in forbidden if value in target_text]
                if present_forbidden:
                    term_ok = False
                    record_issue(unit_id, "forbidden_term_used", f"Forbidden target(s) for {term_id}: {present_forbidden}")
                if term_ok:
                    metric_counts["term_passed"] += 1

            if relation_triggers and status != "preserved":
                if row.get("relation_checked") is True:
                    metric_counts["relation_passed"] += 1
                else:
                    record_issue(unit_id, "relation_not_checked", f"Confirm relation_checked after reviewing: {relation_triggers}")

    if len(expected_order) != len(set(expected_order)):
        record_issue("", "expected_id_coverage", "Expected unit IDs are not unique")
    complete = not errors and all(status_counts.get(status, 0) == 0 for status in {"pending", "untranslated", "uncertain", "missing"})
    applicable_units = len(expected_order) - status_counts.get("excluded", 0)
    final_units = status_counts.get("translated", 0) + status_counts.get("preserved", 0)
    metric_counts["completion_total"] = applicable_units
    metric_counts["completion_passed"] = final_units
    metrics = {
        "structural_completion_rate": ratio(metric_counts["completion_passed"], metric_counts["completion_total"]),
        "locked_term_compliance_rate": ratio(metric_counts["term_passed"], metric_counts["term_total"]),
        "number_preservation_rate": ratio(metric_counts["number_mismatch_passed"], metric_counts["number_mismatch_total"]),
        "quantity_unit_preservation_rate": ratio(metric_counts["unit_mismatch_passed"], metric_counts["unit_mismatch_total"]),
        "citation_preservation_rate": ratio(metric_counts["citation_mismatch_passed"], metric_counts["citation_mismatch_total"]),
        "equation_number_preservation_rate": ratio(metric_counts["equation_number_mismatch_passed"], metric_counts["equation_number_mismatch_total"]),
        "math_span_preservation_rate": ratio(metric_counts["math_mismatch_passed"], metric_counts["math_mismatch_total"]),
        "label_preservation_rate": ratio(metric_counts["label_mismatch_passed"], metric_counts["label_mismatch_total"]),
        "doi_preservation_rate": ratio(metric_counts["doi_mismatch_passed"], metric_counts["doi_mismatch_total"]),
        "url_preservation_rate": ratio(metric_counts["url_mismatch_passed"], metric_counts["url_mismatch_total"]),
        "relation_review_confirmation_rate": ratio(metric_counts["relation_passed"], metric_counts["relation_total"]),
    }
    report = {
        "tool": "audit_translation.py",
        "version": VERSION,
        "passed": not errors,
        "complete": complete,
        "summary": {
            "expected_units": len(expected_order),
            "translation_rows": len(translation_rows),
            "glossary_terms": len(glossary_by_id),
            "status_counts": dict(sorted(status_counts.items())),
            "error_count": len(errors),
            "warning_count": len(warnings),
            "metrics": metrics,
            "metric_counts": dict(sorted(metric_counts.items())),
            "semantic_quality_certified": False,
        },
        "errors": errors,
        "warnings": warnings,
        "unit_issues": dict(unit_issues),
        # Bind report validity to exact byte hashes so render_bilingual.py rejects stale audits.
        "input_sha256": {
            key: hashlib.sha256(Path(path).read_bytes()).hexdigest()
            for key, path in (("units", parsed_args.units), ("translations", parsed_args.translations), ("glossary", parsed_args.glossary))
        },
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"out": str(report_path), "passed": not errors, "complete": complete, "errors": len(errors), "warnings": len(warnings)}, ensure_ascii=False))
    if errors:
        return 1
    if parsed_args.require_complete and not complete:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
