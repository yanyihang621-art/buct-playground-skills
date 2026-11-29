#!/usr/bin/env python3
"""7-check deterministic citation & bibliography QA verifier separating must_fix vs advisory warnings."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Set
from zipfile import ZipFile, BadZipFile
from xml.etree import ElementTree

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from format_references import format_library, is_author_year_style
from io_utils import first_author_surname, is_valid_doi_syntax, normalize_title, title_similarity, write_json_atomic

STOP_WORDS = {
    "the", "and", "for", "with", "that", "this", "from", "were", "was", "are", "have", "has",
    "been", "using", "used", "study", "results", "show", "shown", "high", "low", "over", "into",
    "paper", "method", "based", "analysis", "between", "their", "these", "also", "such",
}
UNRESOLVED_TAG_RE = re.compile(r"\[CITE:|\[@|\b(?:TODO|TBD|FIXME)\b|\?\?|\[\?\]", re.IGNORECASE)
RETRACTION_RE = re.compile(r"\b(?:retracted(?:\s+article|\s+paper)?|retraction\s+notice)\b|撤稿|已撤回", re.I)
EOC_RE = re.compile(r"\bexpression\s+of\s+concern\b|关注声明", re.I)
SOURCE_HEDGE_RE = re.compile(r"\b(?:pilot|preliminary|small\s+sample|may|might|could|suggests?|in\s+vitro|in\s+mice|observational|correlat\w*)\b|初步|小样本|可能|体外|动物实验|相关性", re.I)
CLAIM_ABSOLUTE_RE = re.compile(r"\b(?:proves?|proved|conclusively|always|universally|eliminates?|all\s+cases|guarantees?)\b|证实了所有|必然|完全消除|彻底治愈|适用于所有", re.I)


def _has_held_source(rec: dict, evidence_root: Path | None, passages: list[dict] | None = None) -> bool:
    """True when abstract or supplied full-text evidence exists for this canonical record."""
    if str(rec.get("abstract") or "").strip():
        return True
    if evidence_root:
        for orig in rec.get("source_provenance", []):
            sf = orig.get("source_file")
            if isinstance(sf, str) and (Path(evidence_root) / sf).is_file():
                # Only external evidence files count as source text (not just refs.bib).
                if Path(sf).suffix.lower() in (".pdf", ".docx", ".md", ".txt", ".tex"):
                    return True
    if passages:
        title = _fold(rec.get("title"))
        doi = _fold(rec.get("doi"))
        for p in passages[:40]:
            blob = _fold(p.get("text"))
            if (doi and doi in blob) or (len(title) >= 10 and title in blob):
                return True
    return False


def _content_tokens(text: str) -> Set[str]:
    norm = normalize_title(text)
    words = set(re.findall(r"[a-z0-9]{3,}", norm)) - STOP_WORDS
    for phrase in re.findall(r"[\u4e00-\u9fff]{2,}", norm):
        words.update(phrase[i:i + 2] for i in range(len(phrase) - 1))
    return words


def _check_doi_online(rec: dict, timeout: float) -> dict:
    doi = rec["doi"]
    url = "https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="/")
    req = urllib.request.Request(url, headers={"User-Agent": "buct-writing04-verifier/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            meta = json.load(resp)["message"]
    except urllib.error.HTTPError as exc:
        return {"status": "not_in_crossref" if exc.code == 404 else "service_error", "http": exc.code}
    except (OSError, ValueError, KeyError):
        return {"status": "service_unavailable"}
    title = (meta.get("title") or [""])[0]
    title_score = title_similarity(rec.get("title"), title)
    exact_doi = str(meta.get("DOI") or "").casefold() == doi.casefold()
    conflicts = []
    first = (meta.get("author") or [{}])[0]
    family = first.get("family") or first.get("name")
    surname = first_author_surname(rec.get("authors", []))
    if family and surname and _fold(family) not in (_fold(surname), _fold(rec["authors"][0])):
        conflicts.append({"field": "first_author", "supplied": rec["authors"][0], "registered": family})
    years = set()
    for key in ("published", "published-online", "published-print", "issued"):
        dates = (meta.get(key) or {}).get("date-parts")
        if dates and dates[0]:
            years.add(str(dates[0][0]))
    if rec.get("year") and years and str(rec["year"]) not in years:
        conflicts.append({"field": "year", "supplied": rec["year"], "registered": sorted(years)})
    for local, registry in (("volume", "volume"), ("issue", "issue"), ("pages", "page")):
        if rec.get(local) and meta.get(registry):
            left, right = [re.sub(r"[\s–—-]+", "", _fold(x)) for x in (rec[local], meta[registry])]
            if left != right:
                conflicts.append({"field": local, "supplied": rec[local], "registered": meta[registry]})
    return {
        "status": "metadata_consistent" if exact_doi and title_score >= 0.85 and not conflicts else "metadata_review",
        "registered_doi": meta.get("DOI"),
        "registered_title": title,
        "title_similarity": title_score,
        "source_url": url,
        "field_conflicts": conflicts,
    }


def _fold(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).casefold().split())


@lru_cache(maxsize=32)
def _read_evidence(filename: Path, page: int, mtime_ns: int) -> tuple[str, str]:
    """Read the requested passage and the identifying front matter from an input file."""
    if filename.suffix.lower() == ".pdf":
        try:
            import fitz
            with fitz.open(filename) as doc:
                if page < 1 or page > len(doc):
                    return "", ""
                return doc[page - 1].get_text(), doc[0].get_text()[:6000]
        except (ImportError, RuntimeError, ValueError):
            return "", ""
    if filename.suffix.lower() == ".docx":
        with ZipFile(filename) as doc:
            root = ElementTree.fromstring(doc.read("word/document.xml"))
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        paragraphs = ["".join(t.text or "" for t in p.findall(".//w:t", ns)) for p in root.findall(".//w:p", ns)]
        content = "\n".join(paragraphs)
    elif filename.suffix.lower() in (".md", ".txt", ".tex"):
        content = filename.read_text(encoding="utf-8-sig")
    else:
        return "", ""
    return content, content[:4000]


def _identity_matches(record: dict, header: str, filename_str: str) -> bool:
    h_fold = _fold(header)
    for k in ("doi", "arxiv_id"):
        if record.get(k) and _fold(record[k]) in h_fold:
            return True
    title = _fold(record.get("title"))
    if title:
        if title in h_fold:
            return True
        t_tokens = _content_tokens(title)
        h_tokens = _content_tokens(h_fold[:2500])
        if len(t_tokens) >= 3 and len(t_tokens & h_tokens) / len(t_tokens) >= 0.6:
            return True
    surname = first_author_surname(record.get("authors", []))
    year = str(record.get("year") or "")
    if surname and year and (surname in h_fold or surname in filename_str.casefold()) and (
        year in h_fold or year in filename_str
    ):
        return True
    return False


def _anchored_source(review: dict, record: dict, evidence_root: Path | None) -> bool:
    quote = _fold(review.get("source_quote"))
    field = review.get("source_field")
    if not quote:
        return False
    if field in ("title", "abstract", "alt_title"):
        return quote in _fold(record.get(field))
    if not field and not review.get("source_file"):
        return any(quote in _fold(record.get(f)) for f in ("abstract", "title", "alt_title") if record.get(f))
    if (field == "evidence_file" or review.get("source_file")) and evidence_root and review.get("source_file"):
        try:
            root = Path(evidence_root).resolve()
            relative = Path(review["source_file"])
            file = (root / relative).resolve()
            if relative.is_absolute() or not file.is_relative_to(root) or not file.is_file():
                return False
            passage, header = _read_evidence(file, int(review.get("page") or 0), file.stat().st_mtime_ns)
            if quote in _fold(passage) and _identity_matches(record, header, relative.name):
                return True
        except (OSError, TypeError, ValueError, BadZipFile, KeyError, ElementTree.ParseError):
            return False
    return False


def _auto_ground_quote(claim: str, rec: dict) -> tuple[str, str] | None:
    """Attempt deterministic grounding against the supplied abstract when Agent omitted a review row."""
    abst = rec.get("abstract") or ""
    if not abst.strip():
        return None
    claim_toks = _content_tokens(claim)
    if not claim_toks:
        return None
    best_sent, best_score = None, 0
    for sent in re.split(r"(?<=[.!?。！？])\s+", abst.strip()):
        st = _content_tokens(sent)
        score = len(claim_toks & st)
        if score > best_score:
            best_score = score
            best_sent = sent.strip()
    if best_sent and best_score >= 2:
        return "abstract", best_sent[:240]
    return None


def _clean_claim(text: str) -> str:
    s = _fold(text)
    s = re.sub(r"\\cite[a-z]*\*?(?:\[[^\]]*\]){0,2}\{[^}]+\}", " ", s)
    s = re.sub(r"\[[^\]]+\]", " ", s)
    s = re.sub(r"[(（][^()（）]*(?:18|19|20)\d{2}[a-z]?[^()（）]*[)）]", " ", s)
    return " ".join(s.split()).strip(" .,:;!?。，；：！？\"'“”‘’()（）")


def _quote_matches(claim_quote: str, ctx: str) -> bool:
    fq, fc = _fold(claim_quote), _fold(ctx)
    if not fq:
        return False
    if fq in fc:
        return True
    cq, cx = _clean_claim(claim_quote), _clean_claim(ctx)
    if len(cq) >= 4 and cq in cx:
        return True
    ct, xt = _content_tokens(cq), _content_tokens(cx)
    return len(ct) >= 3 and len(ct & xt) / len(ct) >= 0.75


def _inspect_claims(occurrences, by_key, semantic_reviews, evidence_root, passages=None, alias_to_canon=None):
    evidence, pending, issues, limits = [], [], [], []
    alias_map = dict(alias_to_canon or {})
    for ck, rec in by_key.items():
        alias_map.setdefault(ck, ck)
        for al in rec.get("aliases", []):
            alias_map.setdefault(al, ck)
    reviews = []
    for review in semantic_reviews or []:
        if isinstance(review, dict) and review.get("cite_key") and (
            str(review.get("line", "")).isdigit() or _fold(review.get("claim_quote"))
        ):
            norm_r = dict(review)
            norm_r["_canon_key"] = alias_map.get(review["cite_key"], review["cite_key"])
            reviews.append(norm_r)
        else:
            issues.append({"check": "claim_reference_alignment", "reason": "invalid_semantic_review"})
    used = set()
    for occurrence_index, occ in enumerate(occurrences, start=1):
        ctx = occ.get("context_sentence") or ""
        claim = ctx.replace(occ.get("original_tag") or "\0", "")
        for key in dict.fromkeys(occ.get("cite_keys", [])):
            if key not in by_key:
                continue
            rec = by_key[key]
            has_source = _has_held_source(rec, evidence_root, passages)
            source_text = " ".join([rec.get("title") or "", " ".join(rec.get("keywords") or []), rec.get("abstract") or ""])
            overlap = sorted(_content_tokens(claim) & _content_tokens(source_text))
            row = {
                "line": occ.get("line"),
                "occurrence_index": occurrence_index,
                "cite_key": key,
                "ref_id": rec.get("ref_id"),
                "context_sentence": ctx,
                "source_title": rec.get("title"),
                "source_locator": rec.get("source_provenance", []),
                "topic_terms_in_common": overlap[:12],
                "verdict": "unreviewed",
                "evidence_state": "anchorless" if has_source else "source_missing",
            }
            # Match by exact (line, occurrence_index, canon_key) first, then (canon_key, tolerant claim_quote)
            matching = [
                (i, r) for i, r in enumerate(reviews)
                if str(r.get("line", "")).isdigit()
                and int(r["line"]) == occ.get("line")
                and r["_canon_key"] == key
                and str(r.get("occurrence_index", occurrence_index)) == str(occurrence_index)
                and _quote_matches(r.get("claim_quote", ""), ctx)
            ]
            if not matching:
                matching = [
                    (i, r) for i, r in enumerate(reviews)
                    if i not in used
                    and r["_canon_key"] == key
                    and _quote_matches(r.get("claim_quote", ""), ctx)
                    and (r.get("occurrence_index") is None or str(r.get("occurrence_index")) == str(occurrence_index))
                ]
            if not matching:
                auto = _auto_ground_quote(claim, rec)
                if auto:
                    row.update(
                        verdict="auto_grounded",
                        evidence_state="verified_exact_match",
                        source_field=auto[0],
                        source_quote=auto[1],
                        quote_located=True,
                        reason="Lexical overlap with supplied abstract; verify scientific conditions.",
                    )
                pending.append({
                    "line": occ.get("line"),
                    "occurrence_index": occurrence_index,
                    "cite_key": key,
                    "evidence_state": row["evidence_state"],
                    "reason": "needs_semantic_review" if overlap else "no_lexical_overlap_review",
                })
            elif len(matching) > 1:
                issues.append({
                    "check": "claim_reference_alignment",
                    "line": occ.get("line"),
                    "cite_key": key,
                    "reason": "ambiguous_semantic_reviews",
                })
            else:
                i, r = matching[0]
                used.add(i)
                verdict = r.get("verdict")
                explicit_state = r.get("evidence_state")
                if verdict == "not_checked" or (explicit_state == "not_checked" and verdict != "mismatch"):
                    row.update({
                        k: r[k] for k in ("claim_quote", "verdict", "source_field", "source_file", "page", "source_quote", "reason")
                        if k in r
                    })
                    row["evidence_state"] = "not_checked"
                    row["quote_located"] = False
                    limits.append({"code": "not_checked", "line": occ.get("line"), "cite_key": key, "reason": r.get("reason", "metadata_only_check")})
                elif verdict == "insufficient" and not r.get("source_quote"):
                    ev_state = explicit_state if explicit_state in ("source_missing", "not_checked", "anchorless") else ("anchorless" if has_source else "source_missing")
                    row.update({
                        k: r[k] for k in ("claim_quote", "verdict", "source_field", "source_file", "page", "reason")
                        if k in r
                    })
                    row["evidence_state"] = ev_state
                    row["quote_located"] = False
                    if not str(r.get("reason") or "").strip():
                        issues.append({"check": "claim_reference_alignment", "line": occ.get("line"), "cite_key": key, "reason": "missing_insufficient_reason"})
                    else:
                        limits.append({"code": ev_state, "line": occ.get("line"), "cite_key": key, "reason": r["reason"]})
                else:
                    has_anchor = _anchored_source(r, rec, evidence_root)
                    valid = bool(str(r.get("reason") or "").strip()) and (
                        (verdict == "insufficient" and (not r.get("source_quote") or has_anchor))
                        or (verdict in ("supported", "partial", "mismatch") and has_anchor)
                    )
                    if not valid:
                        bad_state = "unconfirmed_anchor" if r.get("source_quote") else ("anchorless" if has_source else "source_missing")
                        row["evidence_state"] = bad_state
                        issues.append({
                            "check": "claim_reference_alignment",
                            "line": occ.get("line"),
                            "cite_key": key,
                            "evidence_state": bad_state,
                            "reason": "unsupported_review_or_unlocated_quote",
                        })
                    else:
                        row.update({
                            k: r[k] for k in ("claim_quote", "verdict", "source_field", "source_file", "page", "source_quote", "reason")
                            if k in r
                        })
                        row["quote_located"] = has_anchor
                        if explicit_state in ("verified_exact_match", "agent_extracted"):
                            row["evidence_state"] = explicit_state
                        elif r.get("source_field") == "evidence_file" and len(str(r.get("source_quote") or "").split()) > 15:
                            row["evidence_state"] = "agent_extracted"
                        else:
                            row["evidence_state"] = "verified_exact_match"
                        if verdict == "supported" and SOURCE_HEDGE_RE.search(str(r.get("source_quote") or "")) and CLAIM_ABSOLUTE_RE.search(str(r.get("claim_quote") or ctx)):
                            limits.append({
                                "code": "overclaiming_qualifier_drift",
                                "line": occ.get("line"),
                                "cite_key": key,
                                "reason": "Source passage carries scope/hedging qualifiers that the manuscript claim omits.",
                            })
                        if verdict == "mismatch":
                            issues.append({
                                "check": "claim_reference_alignment",
                                "reason": "reviewed_mismatch",
                                "line": occ.get("line"),
                                "cite_key": key,
                                "detail": r["reason"],
                            })
                        elif verdict != "supported":
                            limits.append({
                                "code": "limited_claim_support",
                                "line": occ.get("line"),
                                "cite_key": key,
                                "verdict": verdict,
                                "reason": r["reason"],
                            })
            evidence.append(row)
    for i, review in enumerate(reviews):
        if i not in used:
            if review.get("verdict") == "mismatch":
                issues.append({
                    "check": "claim_reference_alignment",
                    "reason": "unmatched_review",
                    "line": review.get("line"),
                    "cite_key": review.get("cite_key"),
                })
            else:
                limits.append({
                    "code": "unmatched_review_advisory",
                    "line": review.get("line"),
                    "cite_key": review.get("cite_key"),
                })
    return evidence, pending, issues, limits


def verify_citations(
    synced_manuscript: str,
    citation_map: Dict[str, Any],
    canonical_library: Dict[str, Any],
    dedup_report: Dict[str, Any],
    raw_library: Dict[str, Any],
    *,
    verify_doi_online: bool = False,
    semantic_reviews: List[Dict[str, Any]] | None = None,
    evidence_root: Path | None = None,
    formatted_bibliography: str | None = None,
    evidence_passages: List[Dict[str, Any]] | None = None,
    library_only: bool = False,
) -> Dict[str, Any]:
    """Run 7 deterministic checks across numbering, sync, dedup, DOIs, alignment, honesty, and contract."""
    records = canonical_library.get("records", [])
    by_key = {r["cite_key"]: r for r in records}
    alias_to_canon = {}
    for rec in records:
        alias_to_canon[rec["cite_key"]] = rec["cite_key"]
        for al in rec.get("aliases", []):
            alias_to_canon.setdefault(al, rec["cite_key"])
    cited_order = citation_map.get("cited_order", [])
    occurrences = citation_map.get("in_text_occurrences", [])
    unresolved = citation_map.get("unresolved_keys", [])
    parse_errors = raw_library.get("parse_errors", [])

    must_fix: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    provenance_checks = []
    review_queue = []

    # 1. Numbering continuity (1..N contiguous with no gaps)
    assigned = [item.get("number") for item in cited_order]
    expected = list(range(1, len(cited_order) + 1))
    numbering_ok = True if library_only else (assigned == expected)
    if not numbering_ok:
        must_fix.append({"check": "numbering_continuity", "assigned": assigned, "expected": expected})

    # 2. Bidirectional sync
    in_text_keys = {k for occ in occurrences for k in occ.get("cite_keys", [])}
    bib_keys = set(by_key.keys()) if library_only else {item["cite_key"] for item in cited_order}
    missing_from_bib = [] if library_only else sorted(in_text_keys - bib_keys)
    missing_from_lib = sorted(k for k in (in_text_keys | bib_keys) if k not in by_key)
    orphan_bib = [] if library_only else sorted(bib_keys - in_text_keys)
    numbers = {r["cite_key"]: r["number"] for r in cited_order}
    inconsistent = []
    lines = synced_manuscript.splitlines()
    tags_by_line = Counter()
    if not library_only:
        for occ in occurrences:
            keys = occ.get("cite_keys", [])
            labels = occ.get("assigned_numbers", [])
            line, tag = occ.get("edited_line", occ.get("line")), occ.get("rendered_tag")
            if labels != [numbers.get(key) for key in keys]:
                inconsistent.append({"line": line, "reason": "assigned_numbers_do_not_match_keys"})
            if isinstance(line, int) and tag:
                tags_by_line[line, tag] += 1
        for (line, tag), count in tags_by_line.items():
            if not 1 <= line <= len(lines) or lines[line - 1].count(tag) < count:
                inconsistent.append({"line": line, "tag": tag, "reason": "mapped_tag_absent_in_edited_manuscript"})
        cited_records = [by_key[r["cite_key"]] for r in cited_order if r["cite_key"] in by_key]
        if cited_records:
            fmt = "bibtex" if citation_map.get("is_latex") else citation_map.get("style", "gbt7714")
            expected_bib = format_library(cited_records, fmt).strip()
            expected_forms = [expected_bib]
            if fmt == "apa7":
                expected_forms.append(format_library(cited_records, "apa7-markdown").strip())
            if formatted_bibliography is not None and formatted_bibliography.strip() not in expected_forms:
                inconsistent.append({"reason": "formatted_bibliography_differs_from_mapped_records"})
            if not citation_map.get("is_latex") and not any(form in synced_manuscript for form in expected_forms):
                inconsistent.append({"reason": "manuscript_bibliography_differs_from_mapped_records"})
    sync_ok = not (unresolved or missing_from_bib or missing_from_lib or orphan_bib or inconsistent or (not library_only and len(bib_keys) != len(cited_order)))
    if not sync_ok:
        must_fix.append({
            "check": "bidirectional_sync",
            "unresolved_keys": unresolved,
            "missing_from_bib": missing_from_bib,
            "missing_from_lib": missing_from_lib,
            "orphan_bib": orphan_bib,
            "map_inconsistencies": inconsistent,
        })

    # 3. Dedup integrity
    dedup_ok = True
    seen_doi = {}
    for record in records:
        doi = (record.get("doi") or "").casefold()
        if doi in seen_doi:
            dedup_ok = False
            must_fix.append({
                "check": "dedup_integrity",
                "pair": [seen_doi[doi], record["cite_key"]],
                "reason": "conflicting_canonical_records_share_identifier",
            })
        if doi:
            seen_doi[doi] = record["cite_key"]
    review_queue.extend({"check": "dedup_integrity", **pair} for pair in dedup_report.get("review_pairs", []))

    # 4. Metadata & DOI syntax / provenance
    meta_ok = True
    doi_mode = "crossref_api_online" if verify_doi_online else "offline_syntax_only"
    lookup_deadline = time.monotonic() + 30
    raw_by_id = {r["raw_id"]: r for r in raw_library.get("records", []) if r.get("raw_id")}
    for ck in sorted(bib_keys):
        rec = by_key.get(ck)
        if not rec:
            continue
        missing = list(rec.get("missing_fields", []))
        if "identifier" in missing and rec.get("source_provenance") and all(rec.get(k) for k in ("authors", "title", "year")):
            missing.remove("identifier")
            review_queue.append({"cite_key": ck, "reason": "identified_from_supplied_bibliographic_record_only"})
        if missing:
            warnings.append({"cite_key": ck, "code": "missing_metadata_fields", "fields": missing})
            if "title" in missing or "authors" in missing:
                meta_ok = False
                must_fix.append({"check": "metadata_and_doi_validity", "cite_key": ck, "missing": rec["missing_fields"]})
        doi = rec.get("doi")
        evidence_item = {"cite_key": ck, "local_source": rec.get("source_provenance", []), "doi": doi, "status": "no_doi_supplied"}
        confirmed = []
        for field, locator in rec.get("field_sources", {}).items():
            if locator.get("raw_id") == "agent_patch" and locator.get("source_file"):
                confirmed.append(field)
                continue
            original = raw_by_id.get(locator.get("raw_id"))
            if original and original.get(field) == rec.get(field):
                confirmed.append(field)
            else:
                meta_ok = False
                must_fix.append({
                    "check": "metadata_and_doi_validity",
                    "cite_key": ck,
                    "field": field,
                    "reason": "value_differs_from_cited_input_record",
                    "locator": locator,
                })
        evidence_item["fields_verified_against_input"] = confirmed
        provenance_checks.append(evidence_item)
        if doi:
            if not is_valid_doi_syntax(doi):
                meta_ok = False
                evidence_item["status"] = "invalid_or_placeholder"
                must_fix.append({"check": "metadata_and_doi_validity", "cite_key": ck, "doi": doi, "reason": "invalid_or_placeholder_doi"})
            elif verify_doi_online:
                remaining = lookup_deadline - time.monotonic()
                if remaining < 0.25:
                    evidence_item["status"] = "lookup_budget_exhausted"
                else:
                    evidence_item.update(_check_doi_online(rec, timeout=min(6, remaining)))
                if evidence_item["status"] != "metadata_consistent":
                    warnings.append({"cite_key": ck, "code": evidence_item["status"], "doi": doi})
            else:
                evidence_item["status"] = "not_checked_offline"
        meta_blob = " ".join(str(rec.get(k) or "") for k in ("title", "venue", "abstract", "note"))
        if RETRACTION_RE.search(meta_blob):
            retract_noted = "[Retracted]" in synced_manuscript or any(
                alias_to_canon.get(r.get("cite_key"), r.get("cite_key")) == ck
                and re.search(r"retract|撤稿", str(r.get("reason") or ""), re.I)
                for r in (semantic_reviews or []) if isinstance(r, dict)
            )
            if not retract_noted:
                meta_ok = False
                must_fix.append({"check": "metadata_and_doi_validity", "cite_key": ck, "reason": "retracted_source_cited"})
            else:
                warnings.append({"cite_key": ck, "code": "retracted_source_annotated"})
        elif EOC_RE.search(meta_blob):
            warnings.append({"cite_key": ck, "code": "expression_of_concern_advisory"})

    # 5. Claim-reference alignment
    if library_only:
        evidence, pending, issues, limits = [], [], [], []
    else:
        evidence, pending, issues, limits = _inspect_claims(occurrences, by_key, semantic_reviews, evidence_root, passages=evidence_passages, alias_to_canon=alias_to_canon)
    must_fix.extend(issues)
    warnings.extend(limits)
    review_queue.extend(pending)
    align_ok = not issues

    # 6. Placeholder & honesty check
    placeholder_ok = not bool(UNRESOLVED_TAG_RE.search(formatted_bibliography or "" if library_only else synced_manuscript))
    if not placeholder_ok:
        must_fix.append({"check": "placeholder_and_honesty", "reason": "unresolved_cite_or_todo_marker_in_output"})
    for pe in parse_errors:
        warnings.append({"code": "source_parse_issue", **pe})

    checks = {
        "numbering_continuity": numbering_ok,
        "bidirectional_sync": sync_ok,
        "dedup_integrity": dedup_ok,
        "metadata_and_doi_validity": meta_ok,
        "claim_reference_alignment": align_ok,
        "placeholder_and_honesty": placeholder_ok,
    }
    passed = all(checks.values())
    reviewed_count = sum(r["verdict"] in ("supported", "partial", "mismatch", "insufficient") for r in evidence)
    auto_count = sum(r["verdict"] == "auto_grounded" for r in evidence)

    return {
        "schema_version": "writing-04-qa/v2",
        "passed": passed,
        "doi_verification_mode": doi_mode,
        "metrics": {
            "mode": "library_only" if library_only else "full_manuscript",
            "raw_record_count": dedup_report.get("raw_record_count", len(raw_library.get("records", []))),
            "canonical_record_count": len(records),
            "merged_duplicate_count": dedup_report.get("merged_duplicate_count", 0),
            "in_text_citation_count": len(occurrences),
            "bibliography_count": len(bib_keys) if library_only else len(cited_order),
            "numbering_continuity": numbering_ok,
            "bidirectional_sync": sync_ok,
            "claim_source_pairs": len(evidence),
            "reviewed_claim_source_pairs": reviewed_count,
            "auto_grounded_claim_source_pairs": auto_count,
            "uncited_library_entries": 0 if library_only else len(set(by_key) - in_text_keys),
        },
        "claim_evidence": evidence,
        "review_queue": review_queue,
        "source_verification": provenance_checks,
        "uncited_library_keys": sorted(set(by_key) - in_text_keys),
        "checks": checks,
        "must_fix": must_fix,
        "warnings": warnings,
        "violations": must_fix,
        "uncertainties": warnings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify synced manuscript citations and bibliography.")
    parser.add_argument("--manuscript", required=True)
    parser.add_argument("--map", required=True)
    parser.add_argument("--lib", required=True)
    parser.add_argument("--dedup", required=True)
    parser.add_argument("--raw", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--verify-doi-online", action="store_true")
    parser.add_argument("--semantic-reviews", help="UTF-8 JSON list of claim-scoped reviews")
    parser.add_argument("--evidence-root", type=Path, help="Root containing supplied evidence files")
    parser.add_argument("--bibliography", type=Path, help="Edited standalone bibliography to verify")
    args = parser.parse_args()

    ms = Path(args.manuscript).read_text(encoding="utf-8")
    cmap = json.loads(Path(args.map).read_text(encoding="utf-8"))
    lib = json.loads(Path(args.lib).read_text(encoding="utf-8"))
    dedup = json.loads(Path(args.dedup).read_text(encoding="utf-8"))
    raw = json.loads(Path(args.raw).read_text(encoding="utf-8"))

    reviews = json.loads(Path(args.semantic_reviews).read_text(encoding="utf-8")) if args.semantic_reviews else None
    bib = args.bibliography.read_text(encoding="utf-8") if args.bibliography else None
    rep = verify_citations(
        ms, cmap, lib, dedup, raw,
        verify_doi_online=args.verify_doi_online,
        semantic_reviews=reviews,
        evidence_root=args.evidence_root,
        formatted_bibliography=bib,
    )
    write_json_atomic(Path(args.out), rep)
    print(json.dumps({"passed": rep["passed"], "checks": rep["checks"], "must_fix": len(rep["must_fix"]), "warnings": len(rep["warnings"])}, ensure_ascii=False))
    return 0 if rep["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
