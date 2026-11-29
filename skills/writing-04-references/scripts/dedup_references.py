#!/usr/bin/env python3
"""Explainable bibliographic deduplication with bilingual support, overrides, and field provenance."""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from io_utils import CJK_RE, first_author_surname, is_valid_doi_syntax, normalize_title, title_similarity, write_json_atomic


def _is_preprint(rec: Dict[str, Any]) -> bool:
    return (
        rec.get("entry_type") == "preprint"
        or "arxiv" in (rec.get("venue") or "").lower()
        or bool(rec.get("arxiv_id") and rec.get("entry_type") in {"misc", "electronic"})
    )


def _richness_score(rec: Dict[str, Any]) -> Tuple[int, int, int, int]:
    """Rank published journal/conference versions over preprints and richer metadata."""
    is_published = int(bool(rec.get("venue")) and not _is_preprint(rec) and rec.get("entry_type") not in ("electronic", "misc"))
    has_doi = 1 if rec.get("doi") else 0
    field_score = sum(
        1 for k in ("venue", "publisher", "volume", "issue", "pages", "year", "abstract") if rec.get(k)
    ) + len(rec.get("authors", []))
    fmt_bonus = 1 if rec["source_provenance"][0].get("format") == "bibtex" else 0
    return (is_published, has_doi, field_score, fmt_bonus)


def _norm_pages(pages: Optional[str]) -> str:
    return re.sub(r"[\s–—-]+", "-", str(pages or "").strip()).lower()


def _evaluate_pair(a: Dict[str, Any], b: Dict[str, Any]) -> Tuple[bool, str, float, str]:
    """Return (should_merge, rule, title_sim, explanation)."""
    doi_a, doi_b = a.get("doi"), b.get("doi")
    arx_a, arx_b = a.get("arxiv_id"), b.get("arxiv_id")
    sim = title_similarity(a.get("title", ""), b.get("title", ""))
    fa_a = first_author_surname(a.get("authors", []))
    fa_b = first_author_surname(b.get("authors", []))
    same_first_author = bool(fa_a and fa_b and fa_a == fa_b)
    ya, yb = a.get("year"), b.get("year")

    if doi_a and doi_b and doi_a.lower() != doi_b.lower():
        return False, "distinct_doi_guard", sim, "Distinct DOIs prevent merging."

    arx_a = re.sub(r"v\d+$", "", arx_a.lower()) if arx_a else None
    arx_b = re.sub(r"v\d+$", "", arx_b.lower()) if arx_b else None
    if arx_a and arx_b and arx_a != arx_b:
        return False, "distinct_arxiv_guard", sim, "Different arXiv identifiers; retained separate records."

    if doi_a and doi_b and doi_a.lower() == doi_b.lower():
        if not is_valid_doi_syntax(doi_a):
            return False, "identifier_conflict", sim, "Malformed shared identifier requires review."
        titles = [r.get("title") or "" for r in (a, b)]
        same_script = bool(CJK_RE.search(titles[0])) == bool(CJK_RE.search(titles[1]))
        if all(titles) and same_script and (sim < 0.26 or (sim < 0.48 and not same_first_author)):
            return False, "identifier_conflict", sim, "Shared DOI conflicts with titles; check the underlying records."
        return True, "doi_exact", sim, f"Exact normalized DOI match ({doi_a})."

    if arx_a and arx_b and arx_a.lower() == arx_b.lower():
        return True, "arxiv_exact", sim, f"Exact arXiv ID match ({arx_a})."

    # Cross-script / bilingual duplicate check (CJK vs Latin)
    t_a, t_b = a.get("title") or "", b.get("title") or ""
    if t_a and t_b and bool(CJK_RE.search(t_a)) != bool(CJK_RE.search(t_b)):
        alt_a, alt_b = a.get("alt_title") or "", b.get("alt_title") or ""
        alt_sim = max(
            title_similarity(alt_a, t_b) if alt_a else 0.0,
            title_similarity(t_a, alt_b) if alt_b else 0.0,
        )
        if alt_sim >= 0.85:
            return True, "bilingual_alt_title", alt_sim, f"Cross-script alt_title match (similarity {alt_sim})."
        pa, pb = _norm_pages(a.get("pages")), _norm_pages(b.get("pages"))
        va, vb = str(a.get("volume") or "").strip(), str(b.get("volume") or "").strip()
        if ya and yb and ya == yb and va and vb and va == vb and pa and pb and pa == pb:
            return (
                True,
                "bilingual_exact_locator",
                sim,
                f"Bilingual pair shares year {ya}, volume {va}, and pages {pa} with compatible identifiers.",
            )
        if ya and yb and ya == yb and ((pa and pb and pa == pb) or (va and vb and va == vb)):
            return (
                False,
                "bilingual_candidate",
                sim,
                f"Bilingual records share year {ya} and partial locator (vol/pages); confirm via manual_merges if identical.",
            )

    if sim < 0.72:
        if same_first_author and ya == yb and ya is not None:
            return False, "anti_false_merge_same_author_year", sim, "Same first author & year but divergent titles; kept separate."
        return False, "title_divergent", sim, "Title similarity below merge threshold."

    pre_a = _is_preprint(a)
    pre_b = _is_preprint(b)
    if (pre_a != pre_b) and sim >= 0.85 and same_first_author:
        return (
            True,
            "preprint_to_published",
            sim,
            f"Preprint and published record share first author '{fa_a or fa_b}' and title similarity {sim}.",
        )

    year_ok = ya is None or yb is None or abs(ya - yb) <= 1
    if sim >= 0.90 and year_ok and same_first_author and (sim == 1 or (ya and yb)):
        return (
            True,
            "title_author_year_fuzzy",
            sim,
            f"Normalized title similarity {sim} with compatible year ({ya}/{yb}) and first author ({fa_a or fa_b}).",
        )

    if sim >= 0.87:
        return False, "possible_duplicate", sim, "Similar titles with incomplete or contradictory author/year information."
    return False, "no_match", sim, "Criteria not met."


def _candidate_keys(rec: Dict[str, Any]) -> List[Tuple[Any, ...]]:
    """Index records by DOI, arXiv, author, year+volume/pages, and title fragments."""
    keys: List[Tuple[Any, ...]] = []
    if rec.get("doi"):
        keys.append(("doi", rec["doi"].casefold()))
    if rec.get("arxiv_id"):
        keys.append(("arxiv", re.sub(r"v\d+$", "", rec["arxiv_id"].casefold())))
    surname = first_author_surname(rec.get("authors", []))
    if surname:
        keys.append(("author", surname))
    if rec.get("year") and rec.get("pages"):
        keys.append(("yr_pg", rec["year"], _norm_pages(rec["pages"])))
    if rec.get("year") and rec.get("volume"):
        keys.append(("yr_vol", rec["year"], str(rec["volume"]).strip()))
    for raw_t in (rec.get("title"), rec.get("alt_title")):
        title = normalize_title(raw_t)
        if title:
            keys.append(("title", title))
            words = title.split()
            if len(words) > 3:
                keys.extend([("opening", tuple(words[:3])), ("ending", tuple(words[-3:]))])
    return keys


def _pair_key(k1: str, k2: str) -> Tuple[str, str]:
    return (k1, k2) if k1 <= k2 else (k2, k1)


def deduplicate_library(
    raw_library: Dict[str, Any],
    *,
    overrides: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Cluster duplicate records, apply agent overrides, merge metadata, and emit field provenance."""
    overrides = overrides or {}
    manual_split_pairs: Set[Tuple[str, str]] = set()
    for item in overrides.get("manual_splits") or []:
        if isinstance(item, dict) and isinstance(item.get("keys"), list) and len(item["keys"]) >= 2:
            keys_list = [str(x) for x in item["keys"]]
            for i in range(len(keys_list)):
                for j in range(i + 1, len(keys_list)):
                    manual_split_pairs.add(_pair_key(keys_list[i], keys_list[j]))

    manual_merge_groups: List[Dict[str, Any]] = []
    for item in overrides.get("manual_merges") or []:
        if isinstance(item, dict) and isinstance(item.get("keys"), list) and len(item["keys"]) >= 2:
            manual_merge_groups.append(item)

    metadata_patches = overrides.get("metadata_patches") or {}

    records = raw_library.get("records", [])
    clusters: List[List[Dict[str, Any]]] = []
    cluster_reasons: List[List[Dict[str, Any]]] = []
    rejected_same_author: List[Dict[str, Any]] = []
    review_pairs: List[Dict[str, Any]] = []
    candidate_index: Dict[Tuple[Any, ...], Set[int]] = defaultdict(set)

    for rec in records:
        matches = []
        keys = _candidate_keys(rec)
        candidates = set().union(*(candidate_index[k] for k in keys))
        for ci in sorted(candidates):
            cluster = clusters[ci]
            rep = max(cluster, key=_richness_score)
            if any(_pair_key(m["raw_key"], rec["raw_key"]) in manual_split_pairs for m in cluster):
                review_pairs.append({
                    "pair": [rep["raw_id"], rec["raw_id"]],
                    "keys": [rep["raw_key"], rec["raw_key"]],
                    "rule": "manual_split_guard",
                    "title_similarity": title_similarity(rep.get("title", ""), rec.get("title", "")),
                    "reason": "Separated by manual_splits override.",
                })
                continue
            should_merge, rule, sim, expl = _evaluate_pair(rep, rec)
            if should_merge and len(cluster) > 1:
                for member in cluster:
                    _, other_rule, _, other_explanation = _evaluate_pair(member, rec)
                    if other_rule in {"distinct_doi_guard", "identifier_conflict", "distinct_arxiv_guard"}:
                        should_merge, rule, expl = False, other_rule, other_explanation
                        break
            if should_merge:
                matched_info = {
                    "merged_raw_id": rec["raw_id"],
                    "merged_raw_key": rec["raw_key"],
                    "into_raw_id": rep["raw_id"],
                    "rule": rule,
                    "title_similarity": sim,
                    "explanation": expl,
                }
                matches.append((ci, matched_info))
                continue
            if rule in ("identifier_conflict", "possible_duplicate", "bilingual_candidate") or (
                rule in ("distinct_doi_guard", "distinct_arxiv_guard") and sim >= 0.85
            ):
                review_pairs.append({
                    "pair": [rep["raw_id"], rec["raw_id"]],
                    "keys": [rep["raw_key"], rec["raw_key"]],
                    "rule": rule,
                    "title_similarity": sim,
                    "reason": expl,
                })
            if rule == "anti_false_merge_same_author_year" or (
                first_author_surname(rep.get("authors", []))
                and first_author_surname(rep.get("authors", [])) == first_author_surname(rec.get("authors", []))
                and rep.get("year") is not None
                and rep.get("year") == rec.get("year")
                and sim < 0.72
            ):
                rejected_same_author.append({
                    "pair": [rep["raw_key"], rec["raw_key"]],
                    "rule": rule,
                    "title_similarity": sim,
                    "explanation": expl,
                })
        strong_matches = [m for m in matches if m[1]["rule"] in ("doi_exact", "arxiv_exact")]
        matches = strong_matches or matches
        if len(matches) == 1:
            matched_idx, matched_info = matches[0]
            clusters[matched_idx].append(rec)
            cluster_reasons[matched_idx].append(matched_info)
        else:
            if len(matches) > 1:
                review_pairs.append({
                    "record": rec["raw_id"],
                    "rule": "multiple_candidate_clusters",
                    "candidate_raw_ids": [m["into_raw_id"] for _, m in matches],
                })
            matched_idx = len(clusters)
            clusters.append([rec])
            cluster_reasons.append([])
        for key in keys:
            candidate_index[key].add(matched_idx)

    # Apply manual_merges overrides on resulting clusters
    for spec in manual_merge_groups:
        target_keys = [str(k) for k in spec["keys"]]
        reason = str(spec.get("reason") or "Confirmed identical work by reviewer.")
        force = bool(spec.get("force", False))
        idxs = []
        for idx, cl in enumerate(clusters):
            if any(r["raw_key"] in target_keys for r in cl):
                idxs.append(idx)
        idxs = sorted(set(idxs))
        if len(idxs) <= 1:
            continue
        primary_idx = idxs[0]
        primary_rep = max(clusters[primary_idx], key=_richness_score)
        for other_idx in idxs[1:]:
            other_rep = max(clusters[other_idx], key=_richness_score)
            da, db = primary_rep.get("doi"), other_rep.get("doi")
            if da and db and da.lower() != db.lower() and not force:
                review_pairs.append({
                    "pair": [primary_rep["raw_id"], other_rep["raw_id"]],
                    "keys": [primary_rep["raw_key"], other_rep["raw_key"]],
                    "rule": "manual_merge_blocked_distinct_doi",
                    "reason": f"Distinct DOIs ({da} vs {db}) blocked manual merge without force=true.",
                })
                continue
            for r in clusters[other_idx]:
                clusters[primary_idx].append(r)
                cluster_reasons[primary_idx].append({
                    "merged_raw_id": r["raw_id"],
                    "merged_raw_key": r["raw_key"],
                    "into_raw_id": primary_rep["raw_id"],
                    "rule": "agent_confirmed_merge",
                    "title_similarity": title_similarity(primary_rep.get("title", ""), r.get("title", "")),
                    "explanation": reason,
                })
            clusters[other_idx] = []
            cluster_reasons[other_idx] = []

    nonempty = [(c, r) for c, r in zip(clusters, cluster_reasons) if c]
    canonical_records: List[Dict[str, Any]] = []
    merged_groups: List[Dict[str, Any]] = []
    seen_keys: set[str] = set()

    tracked_fields = (
        "title", "alt_title", "authors", "editors", "year", "venue", "publisher", "address",
        "edition", "volume", "issue", "pages", "article_number", "doi", "arxiv_id",
        "pmid", "isbn", "issn", "url", "access_date", "abstract",
    )

    for idx, (cluster, reasons) in enumerate(nonempty, start=1):
        primary = max(cluster, key=_richness_score)
        base_key = primary["raw_key"]
        cite_key = base_key
        suffix = 2
        while cite_key in seen_keys:
            cite_key = f"{base_key}_{suffix}"
            suffix += 1
        seen_keys.add(cite_key)

        aliases = list(dict.fromkeys([cite_key, *(r["raw_key"] for r in cluster)]))
        provenance = [point for r in cluster for point in r.get("source_provenance", [])]
        ordered = [primary, *(r for r in cluster if r is not primary)]
        same_version = [r for r in ordered if _is_preprint(r) == _is_preprint(primary)]

        metadata: Dict[str, Any] = {}
        field_sources: Dict[str, Any] = {}
        field_conflicts: List[Dict[str, Any]] = []
        for field in tracked_fields:
            pool = ordered if field in ("title", "alt_title", "abstract") else same_version
            source = next((r for r in pool if r.get(field)), None)
            default: Any = [] if field in ("authors", "editors") else "" if field == "title" else None
            metadata[field] = source[field] if source else default
            if source:
                field_sources[field] = {"raw_id": source["raw_id"], **source["source_provenance"][0]}
            if field in ("year", "volume", "issue", "pages", "venue") and len(same_version) > 1:
                vals = []
                for r in same_version:
                    v = r.get(field)
                    if v and str(v) not in [str(x["value"]) for x in vals]:
                        vals.append({"raw_key": r["raw_key"], "value": v})
                if len(vals) > 1:
                    field_conflicts.append({"field": field, "values": vals})

        # Apply reviewer metadata patches (with explicit provenance)
        patch = None
        for ak in aliases:
            if isinstance(metadata_patches.get(ak), dict):
                patch = metadata_patches[ak]
                break
        if patch:
            pfields = patch.get("fields") if isinstance(patch.get("fields"), dict) else {
                k: v for k, v in patch.items() if k not in ("source", "reason")
            }
            psrc = str(patch.get("source") or "agent_metadata_patch")
            preason = str(patch.get("reason") or "Verified metadata correction")
            for k, v in pfields.items():
                if k in tracked_fields and v not in (None, "", []):
                    metadata[k] = v
                    field_sources[k] = {"raw_id": "agent_patch", "source_file": psrc, "reason": preason}

        keywords = list(dict.fromkeys(k for member in same_version for k in member.get("keywords", [])))
        missing = [field for field in ("title", "authors", "year") if not metadata[field]]
        if not metadata["venue"] and not metadata["arxiv_id"] and not metadata["publisher"]:
            missing.append("venue")
        if not any(metadata[k] for k in ("doi", "arxiv_id", "url", "pmid", "isbn")):
            missing.append("identifier")

        ref_id = f"ref_{idx:04d}"
        rec_out = {
            "ref_id": ref_id,
            "cite_key": cite_key,
            "aliases": aliases,
            "entry_type": primary.get("entry_type", "article"),
            **metadata,
            "keywords": keywords,
            "language": primary.get("language", "en"),
            "missing_fields": missing,
            "source_provenance": provenance,
            "field_sources": field_sources,
        }
        if field_conflicts:
            rec_out["field_conflicts"] = field_conflicts
        canonical_records.append(rec_out)

        if len(cluster) > 1:
            merged_groups.append({
                "canonical_ref_id": ref_id,
                "canonical_key": cite_key,
                "aliases": aliases,
                "primary_selected_from": primary["source_provenance"][0],
                "merges": reasons,
                "field_conflicts": field_conflicts,
                "source_versions": [
                    {k: r.get(k) for k in ("raw_id", "raw_key", "entry_type", "title", "year", "doi", "arxiv_id")}
                    for r in cluster
                ],
            })

    canonical_lib = {
        "schema_version": "writing-04-canonical-library/v1",
        "record_count": len(canonical_records),
        "records": canonical_records,
    }
    dedup_report = {
        "schema_version": "writing-04-dedup-report/v1",
        "raw_record_count": len(records),
        "canonical_record_count": len(canonical_records),
        "merged_duplicate_count": len(records) - len(canonical_records),
        "merged_groups": merged_groups,
        "anti_false_merge_guards": rejected_same_author,
        "review_pairs": review_pairs,
    }
    return canonical_lib, dedup_report


def main() -> int:
    parser = argparse.ArgumentParser(description="Deduplicate raw_library.json with explainable rules.")
    parser.add_argument("--raw", required=True, help="Input raw_library.json")
    parser.add_argument("--out-lib", required=True, help="Output canonical_library.json")
    parser.add_argument("--out-report", required=True, help="Output dedup_report.json")
    args = parser.parse_args()

    raw_lib = json.loads(Path(args.raw).read_text(encoding="utf-8"))
    canon, report = deduplicate_library(raw_lib)
    write_json_atomic(Path(args.out_lib), canon)
    write_json_atomic(Path(args.out_report), report)
    print(
        json.dumps(
            {
                "raw_record_count": report["raw_record_count"],
                "canonical_record_count": report["canonical_record_count"],
                "merged_duplicate_count": report["merged_duplicate_count"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
