#!/usr/bin/env python3
"""Resolve original citation markers, then number or format by target style without destructive rollbacks."""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import unicodedata

from format_references import apa_author_family, apa_year_labels, format_library, is_author_year_style
from io_utils import CJK_RE, first_author_surname, normalize_title, write_json_atomic, write_text_lf

CJK_NAME_CH = r"[\u3400-\u4e0d\u4e0f-\u548b\u548d-\u7b48\u7b4a-\u9fff]"
LAST = rf"(?:[A-ZÀ-Þ][\w'’\-]+|{CJK_NAME_CH}{{2,6}})"
AUTHOR = rf"{LAST}(?:[ \t]+et[ \t]+al\.?|[ \t]*等人?|(?:[ \t]*[,，、][ \t]*{LAST})*[ \t]*(?:[,，、&]|[与和]|\band\b|,?[ \t]*&)[ \t]*{LAST})?"
YEAR = r"(?:18|19|20)\d{2}[a-z]?"
LOC = r"(?:pp?\.|pages?|第)\s*\d+(?:\s*[-–—]\s*\d+)?(?:页)?"
PREFIX = r"(?:(?:see|cf\.|e\.g\.|see also|参见|见)\s+|[^;()（）\n]{1,60}[,，]\s*(?:18|19|20)\d{2}[a-z]?\s*[,，]\s*(?:as cited in|转引自)\s+)?"
AY = rf"{PREFIX}{AUTHOR}[ \t]*[,，]?[ \t]*{YEAR}(?:[ \t]*[,，][ \t]*{LOC})?"
PAREN = rf"[(（](?P<names>{AY}(?:\s*[;；]\s*{AY})*)[)）]"
NARRATIVE = rf"(?P<narr_names>{AUTHOR})[ \t]*[(（](?P<narr_year>{YEAR})(?:[,，]\s*(?P<narr_loc>{LOC}))?[)）]"
ITEM = re.compile(rf"^{PREFIX}(?P<names>{AUTHOR})[ \t]*[,，]?[ \t]*(?P<year>{YEAR})(?:[ \t]*[,，][ \t]*(?P<loc>{LOC}))?$", re.I)


def _ay_fold(name: str) -> str:
    return unicodedata.normalize("NFKC", name).strip().casefold().replace("’", "'")


def source_suffixes(bibliography: str, records: list[dict]) -> dict[str, set[str]]:
    """Year letters can be mapped only to records identified in the manuscript's actual reference list."""
    suffixes = defaultdict(set)
    for line in bibliography.splitlines():
        year = re.search(r"\b((?:18|19|20)\d{2}[a-z])\b", line)
        if not year:
            continue
        title_line = " " + normalize_title(line) + " "
        matches = [
            r for r in records
            if r.get("title") and (
                " " + normalize_title(r["title"]) + " " in title_line
                or (r.get("doi") and _ay_fold(r["doi"]) in _ay_fold(line))
            )
        ]
        if len(matches) == 1:
            suffixes[year[1]].add(matches[0]["cite_key"])
    return suffixes


def parse_marker(marker, records, suffixes):
    if marker["narrative"]:
        parts = [(marker["narr_names"], marker["narr_year"], marker["narr_loc"])]
    else:
        groups = [ITEM.fullmatch(item.strip()) for item in re.split(r"[;；]", marker["names"])]
        if any(g is None for g in groups):
            return [], []
        parts = [(g["names"], g["year"], g["loc"]) for g in groups if g is not None]
    keys, locators = [], []
    for names, year, locator in parts:
        et_al = bool(re.search(r"(?:\s+et al\.?|等人?)$", names, re.I))
        stripped = re.sub(r"\s+et al\.?$|等人?$", "", names).strip()
        people = re.split(r"\s*,\s*&\s*|\s+(?:and|&)\s+|\s*,\s*|[与和、]", stripped)
        expected = [_ay_fold(n) for n in people if n.strip()]
        candidates = []
        for rec in records:
            authors = [_ay_fold(first_author_surname([a])) for a in rec.get("authors", [])]
            if str(rec.get("year")) != year[:4] or authors[:len(expected)] != expected:
                continue
            if et_al and len(authors) < 2:
                continue
            if not et_al and len(authors) != len(expected):
                continue
            if len(year) > 4 and rec["cite_key"] not in suffixes.get(year, set()):
                continue
            candidates.append(rec["cite_key"])
        keys.append(candidates[0] if len(candidates) == 1 else None)
        locators.append(locator)
    return keys, locators


REF_ANCHOR = "<<W04_REF_ANCHOR>>"
HEADING = re.compile(
    r"(?im)^[ \t]*(?:#{1,6}[ \t]+)?(?:\*\*|__)?(?:\d+(?:\.\d+)*[.、]?[ \t]+)?(?:references?(?: cited)?|bibliography|引用文献|参考文献(?:\s*[(（]references[)）])?)[:：]?(?:\*\*|__)?[ \t]*$"
)
ENTRY = re.compile(r"(?m)^[ \t]*(?:\[(\d+)\]|(\d+)[.)、])[ \t]*(\S.*)$")
TEX_BIB = re.compile(r"\\begin\{thebibliography\}.*?\\end\{thebibliography\}|\\bibliography\{[^}]+\}", re.S)
NUMERIC = r"\d+(?:\s*[-–—,，;；]\s*\d+)*"
USUP_TRANS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻–—，", "0123456789---,")
MARKER = re.compile(
    r"(?P<literal>" + r"\x60{3}[\s\S]*?\x60{3}|\x60[^\n\x60]+\x60|\$\$[\s\S]*?\$\$|\$[^\n$]+\$|\\\[[\s\S]*?\\\])"
    r"|(?P<key>\[(?:@|CITE:)[^\]\n]+\])"
    r"|(?P<tex>\\(?:cite(?:p|t|alp|author|year)?|parencite|textcite|autocite)\*?(?:\[[^]\n]*\]){0,2}\{(?P<ids>[^}\n]+)\})"
    rf"|(?P<super><sup>\s*(?:\[(?P<sup_br>{NUMERIC})\]|(?P<sup_num>{NUMERIC}))\s*</sup>)"
    r"|(?P<br_range>(?<![\w\\])\[(?P<br_start>\d+)\]\s*[-–—]\s*\[(?P<br_end>\d+)\](?!\s*[\(:]))"
    rf"|(?P<number>(?<![\w\\])\[(?P<numbers>{NUMERIC})\](?!\s*[\(:]))"
    rf"|(?P<attached>(?<=[\w])\[(?P<attached_numbers>{NUMERIC})\](?!\s*[\(:]))"
    r"|(?P<usup>(?<=[A-Za-z0-9\u4e00-\u9fff.)）\]])[¹²³⁴⁵⁶⁷⁸⁹⁰]+(?:[⁻–—,，][¹²³⁴⁵⁶⁷⁸⁹⁰]+)*)"
    rf"|(?P<author>{PAREN})|(?P<narrative>{NARRATIVE})"
)
DOI = re.compile(r"10\.\d{4,9}/[^\s<>]+", re.I)
CODE_VAR_PREFIX = re.compile(r"(?:^|[^A-Za-z0-9_])(?:arr|vec|idx|mat|dp|list|buf|row|col|[a-z])$")
NON_CITE_USUP_PREFIX = re.compile(r"(?:\d|(?:^|[^A-Za-z])(?:cm|mm|km|dm|nm|μm|um|pm|fm|mg|kg|ug|ng|pg|ml|ul|dl|mol|mmol|umol|Hz|kHz|MHz|GHz|Pa|kPa|MPa|GPa|kW|MW|mW|eV|keV|MeV|[A-Za-z]))$")


def compressed(numbers: list[int]) -> str:
    runs: list[list[int]] = []
    for n in sorted(set(numbers)):
        if runs and n == runs[-1][-1] + 1:
            runs[-1].append(n)
        else:
            runs.append([n])
    return "[" + ",".join(f"{r[0]}–{r[-1]}" if len(r) >= 3 else ",".join(map(str, r)) for r in runs) + "]"


def split_original_parts(text: str) -> tuple[str, str, str]:
    heading = HEADING.search(text)
    if not heading:
        return text, "", ""
    suffix = text[heading.end():]
    next_heading = re.search(
        r"(?im)^(?:#{1,6}\s+\S|(?:\*\*|__)?(?:appendix\b|appendices\b|附录|致谢|acknowledg(?:e)?ments?\b))",
        suffix,
    )
    end = heading.end() + next_heading.start() if next_heading else len(text)
    return text[:heading.start()], text[heading.start():end], text[end:]


def split_original(text: str) -> tuple[str, str]:
    before, mid, after = split_original_parts(text)
    return before + after, mid


def original_numbers(section: str, records: list[dict]) -> dict[str, str]:
    candidates = defaultdict(set)
    rows = list(ENTRY.finditer(section))
    for idx, match in enumerate(rows):
        entry = section[match.start():rows[idx + 1].start() if idx + 1 < len(rows) else len(section)]
        dois = {s.lower().rstrip(".,;，。") for s in DOI.findall(entry)}
        normalized = " " + normalize_title(entry) + " "
        matches = [r for r in records if r.get("doi") and r["doi"].lower() in dois]
        if not matches:
            matches = [
                r for r in records
                if len(normalize_title(r.get("title"))) >= 4 and " " + normalize_title(r["title"]) + " " in normalized
            ]
        number = match.group(1) or match.group(2)
        candidates[number].add(matches[0]["cite_key"] if len(matches) == 1 else None)
    return {number: next(iter(keys)) for number, keys in candidates.items() if len(keys) == 1 and None not in keys}


def expand_numbers(raw: str) -> list[str]:
    numbers = []
    for group in re.split(r"[,，;；]", raw):
        ends = [int(n.strip()) for n in re.split(r"[-–—]", group)]
        if ends[-1] < ends[0] or ends[-1] - ends[0] > 250:
            return []
        numbers.extend(str(i) for i in range(ends[0], ends[-1] + 1))
    return numbers


def _is_non_citation_bracket(body: str, marker: re.Match, nums: list[str], old_map: dict[str, str]) -> bool:
    """Filter obvious non-citation brackets like [0, 1], arr[2], or [2024] when not mapped."""
    if not nums:
        return True
    if any(n == "0" for n in nums):
        return True
    if all(n not in old_map for n in nums):
        if len(nums) == 1 and re.fullmatch(r"(?:18|19|20)\d{2}", nums[0]):
            return True
        if marker["attached"]:
            prefix = body[max(0, marker.start() - 24):marker.start()]
            if CODE_VAR_PREFIX.search(prefix):
                return True
    return False


def apply_edits(text: str, edits: list[dict], log: list[dict], issues: list[dict]) -> str:
    """Anchored edits must identify one source span. Ambiguous spans stay visible."""
    for edit in edits:
        if not isinstance(edit, dict):
            issues.append({"reason": "invalid_edit"})
            continue
        phrase = edit.get("target_phrase")
        keys = edit.get("cite_keys")
        if not isinstance(phrase, str) or not phrase.strip() or not isinstance(keys, list) or not keys:
            issues.append({"reason": "invalid_edit", "target_phrase": phrase})
            continue
        matches = [
            m for m in re.finditer(re.escape(phrase), text)
            if edit.get("line") is None or text.count("\n", 0, m.start()) + 1 == edit["line"]
        ]
        if len(matches) != 1:
            issues.append({"reason": "nonunique_or_missing_anchor", "target_phrase": phrase, "matches": len(matches)})
            continue
        tag = "[" + "; ".join("@" + str(k) for k in keys) + "]"
        m = matches[0]
        replacement = tag if edit.get("replace_marker") else phrase + " " + tag
        if not edit.get("replace_marker") and re.match(r"\s*(?:\[(?:@|CITE:)|\\cite)", text[m.end():]):
            issues.append({"reason": "existing_marker_at_insertion", "target_phrase": phrase})
            continue
        text = text[:m.start()] + replacement + text[m.end():]
        log.append({
            "action": "marker_replaced" if edit.get("replace_marker") else "claim_inserted",
            "from": phrase,
            "to": replacement,
            "line": text.count("\n", 0, m.start()) + 1,
        })
    return text


def compute_author_disambiguation(records: list[dict], labels: dict[str, str]) -> dict[str, int]:
    """Return expanded leading-author counts when 3+ author works collide in the same year."""
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for rec in records:
        authors = [apa_author_family(a) for a in rec.get("authors", []) if a.strip()]
        if len(authors) >= 3:
            groups[(authors[0].casefold(), labels.get(rec["cite_key"], ""))].append(rec)
    expanded: dict[str, int] = {}
    for recs in groups.values():
        if len(recs) < 2:
            continue
        lists = [[apa_author_family(a).casefold() for a in r.get("authors", []) if a.strip()] for r in recs]
        for idx, rec in enumerate(recs):
            own = lists[idx]
            need = 2
            for j, other in enumerate(lists):
                if j == idx:
                    continue
                k = 1
                while k <= min(len(own), len(other)) and own[:k] == other[:k]:
                    k += 1
                if k >= len(own):
                    need = len(own)
                else:
                    need = max(need, k)
            expanded[rec["cite_key"]] = min(need, len(own))
    return expanded


def _format_author_span(names: list[str], *, has_cjk: bool, style: str, narrative: bool, disambig_count: int | None) -> str:
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        sep = ("与" if narrative else "、") if has_cjk else (" & " if (style in ("apa7", "harvard") and not narrative) else " and ")
        return f"{names[0]}{sep}{names[1]}"
    if disambig_count and disambig_count >= len(names):
        sep = "、" if has_cjk else (", & " if (style in ("apa7", "harvard") and not narrative) else ", and ")
        return f"{'、'.join(names[:-1])}{sep}{names[-1]}" if has_cjk else f"{', '.join(names[:-1])}{sep}{names[-1]}"
    if disambig_count and 1 < disambig_count < len(names):
        shown = names[:disambig_count]
        return ("、".join(shown) + ("等" if has_cjk else ", et al.")) if has_cjk else (", ".join(shown) + ", et al.")
    return f"{names[0]}等" if has_cjk else f"{names[0]} et al."


def author_label(rec: dict, labels: dict[str, str], *, style: str = "apa7", narrative: bool = False, disambig_count: int | None = None) -> str:
    names = [apa_author_family(a) for a in rec.get("authors", []) if a.strip()]
    has_cjk = any(CJK_RE.search(n) for n in names)
    if not names:
        title = " ".join((rec.get("title") or "Untitled").split()[:6])
        name = f"“{title}”"
    else:
        name = _format_author_span(names, has_cjk=has_cjk, style=style, narrative=narrative, disambig_count=disambig_count)
    yr = labels[rec["cite_key"]]
    if style == "chicago":
        return f"{name} {yr}"
    return f"{name}，{yr}" if has_cjk else f"{name}, {yr}"


def build_block_manifest(text: str) -> dict:
    """Create stable B0001..BNNNN SHA-256 block manifest for minimal-diff patching."""
    blocks = []
    pos = 0
    for idx, chunk in enumerate(re.split(r"(\n\s*\n)", text), 0):
        start_line = text.count("\n", 0, pos) + 1
        end_line = start_line + chunk.count("\n")
        if idx % 2 == 0 and chunk.strip():
            bid = f"B{len(blocks) + 1:04d}"
            blocks.append({
                "block_id": bid,
                "start_line": start_line,
                "end_line": end_line,
                "sha256": hashlib.sha256(chunk.encode("utf-8")).hexdigest()[:16],
                "text": chunk,
                "excerpt": chunk.strip().splitlines()[0][:100],
            })
        pos += len(chunk)
    return {
        "schema_version": "writing-04-block-manifest/v1",
        "base_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
        "block_count": len(blocks),
        "blocks": [{k: v for k, v in b.items() if k != "text"} for b in blocks],
        "_chunks": [b["text"] for b in blocks],
    }


def apply_block_patches(text: str, patches: list[dict], manifest: dict | None, log: list, issues: list) -> tuple[str, dict]:
    """Fail-closed block-anchored minimal-diff patch application preserving all untouched blocks byte-for-byte."""
    cur_manifest = build_block_manifest(text)
    chunks = list(cur_manifest["_chunks"])
    by_id = {b["block_id"]: (i, b["sha256"]) for i, b in enumerate(cur_manifest["blocks"])}
    expected_hashes = {b["block_id"]: b["sha256"] for b in (manifest or {}).get("blocks", [])}
    touched: set[int] = set()
    for patch in patches or []:
        if not isinstance(patch, dict):
            issues.append({"reason": "invalid_block_patch"})
            continue
        bid = patch.get("block_id")
        new_text = patch.get("new_text")
        old_hash = patch.get("old_sha256")
        if not isinstance(bid, str) or not isinstance(new_text, str) or bid not in by_id:
            issues.append({"reason": "unknown_block_id", "block_id": bid})
            continue
        idx, live_hash = by_id[bid]
        if old_hash and old_hash != live_hash:
            issues.append({"reason": "stale_block_hash", "block_id": bid, "expected": old_hash, "actual": live_hash})
            continue
        if expected_hashes and bid in expected_hashes and expected_hashes[bid] != live_hash:
            issues.append({"reason": "manifest_block_drift", "block_id": bid})
            continue
        chunks[idx] = new_text.strip("\n")
        touched.add(idx)
        log.append({"action": "block_patched", "block_id": bid, "old_sha256": live_hash, "reason": patch.get("reason", "reviewed_patch")})
    rebuilt = "\n\n".join(chunks) + ("\n" if text.endswith("\n") else "")
    total = max(1, len(chunks))
    integrity = {
        "total_blocks": len(chunks),
        "touched_blocks": len(touched),
        "untouched_blocks_byte_preserved": len(chunks) - len(touched),
        "touched_ratio": round(len(touched) / total, 4),
    }
    return rebuilt, integrity


def context_at(body: str, start: int, end: int) -> str:
    left = list(re.finditer(r"\n|[。！？]|(?<=[a-z0-9])\.(?=\s+[A-Z])", body[:start]))
    right = re.search(r"\n|[。！？]|(?<=[a-z0-9\]])\.(?=\s|$)", body[end:])
    return body[left[-1].end() if left else 0:end + right.end() if right else len(body)].strip()


def sync_manuscript(
    manuscript_text: str,
    canonical_library: dict,
    *,
    style: str = "gbt7714",
    is_latex: bool = False,
    insert_claims: list | None = None,
    original_number_map: dict | None = None,
    text_edits: list | None = None,
    non_citations: list | None = None,
    allow_partial_sync: bool = True,
) -> dict:
    manuscript_text = manuscript_text.replace("\r\n", "\n").replace("\r", "\n")
    records = canonical_library.get("records", [])
    aliases = defaultdict(list)
    by_key = {r["cite_key"]: r for r in records}
    for record in records:
        for alias in set([record["cite_key"], *record.get("aliases", [])]):
            aliases[alias].append(record["cite_key"])
    if is_latex:
        body, old_section, after_refs = manuscript_text, "", ""
    else:
        before_refs, old_section, after_refs = split_original_parts(manuscript_text)
        body = (before_refs.rstrip() + f"\n\n{REF_ANCHOR}\n\n" + after_refs.lstrip()) if after_refs.strip() else (before_refs + after_refs)
    old_map = original_numbers(old_section, records)
    year_suffixes = source_suffixes(old_section, records)
    issues, changes, occurrences = [], [], []
    for n, key in (original_number_map or {}).items():
        if str(n) in old_map and old_map[str(n)] != key:
            issues.append({"reason": "contradictory_number_map", "raw_key": str(n)})
            del old_map[str(n)]
        elif isinstance(key, str):
            old_map[str(n)] = key
    for edit in text_edits or []:
        before, after = edit.get("before"), edit.get("after")
        if not before or not isinstance(after, str) or not edit.get("reason") or body.count(before) != 1:
            issues.append({"reason": "unanchored_text_edit", "before": before})
            continue
        body = body.replace(before, after, 1)
        changes.append({
            "action": "reviewed_text_edit",
            "from": before,
            "to": after,
            "reason": edit["reason"],
            "source": edit.get("source"),
        })
    body = apply_edits(body, insert_claims or [], changes, issues)
    order: dict[str, int] = {}
    replacements = []
    retained = []
    unsafe_number = False
    protected = {(r.get("line"), r.get("marker"), r.get("context")) for r in (non_citations or []) if r.get("reason")}
    for marker in MARKER.finditer(body):
        if marker["literal"]:
            continue
        line = body.count("\n", 0, marker.start()) + 1
        context = context_at(body, marker.start(), marker.end())
        if any(line == ln and marker[0] == token and quote and quote in context for ln, token, quote in protected):
            continue
        locators: list[str | None] = []
        if marker["key"]:
            keys = re.split(r"\s*[,;]\s*", re.sub(r"^\[(?:CITE:)?|]$", "", marker[0]).replace("@", ""))
        elif marker["tex"]:
            keys = [k.strip() for k in marker["ids"].split(",")]
        elif marker["author"] or marker["narrative"]:
            keys, locators = parse_marker(marker, records, year_suffixes)
        elif marker["br_range"]:
            nums = expand_numbers(f"{marker['br_start']}-{marker['br_end']}")
            if _is_non_citation_bracket(body, marker, nums, old_map):
                continue
            keys = [old_map.get(n) for n in nums]
        elif marker["usup"]:
            prefix = body[max(0, marker.start() - 12):marker.start()]
            if NON_CITE_USUP_PREFIX.search(prefix):
                continue
            nums = expand_numbers(marker["usup"].translate(USUP_TRANS))
            if not nums or not old_map or any(n not in old_map for n in nums):
                continue
            keys = [old_map.get(n) for n in nums]
        else:
            nums = expand_numbers(marker["numbers"] or marker["attached_numbers"] or marker["sup_br"] or marker["sup_num"])
            if not marker["super"] and _is_non_citation_bracket(body, marker, nums, old_map):
                continue
            keys = [old_map.get(n) for n in nums]
        if not keys or any(len(aliases.get(k, [])) != 1 for k in keys):
            if marker["number"] or marker["attached"] or marker["super"] or marker["br_range"] or marker["usup"]:
                unsafe_number = True
            if keys and any(len(aliases.get(k, [])) == 1 for k in keys):
                resolved = list(dict.fromkeys(aliases[k][0] for k in keys if len(aliases.get(k, [])) == 1))
                retained.append({
                    "line": line,
                    "original_tag": marker[0],
                    "context_sentence": context,
                    "cite_keys": resolved,
                    "resolution": "some_keys_resolved",
                })
            issues.append({
                "line": line,
                "original_tag": marker[0],
                "reason": "unmapped_or_ambiguous",
                "raw_keys": keys,
                "context": context,
            })
            continue
        canonical_keys = [aliases[k][0] for k in keys]
        if locators:
            grouped = defaultdict(list)
            for key, loc in zip(canonical_keys, locators):
                if loc and loc not in grouped[key]:
                    grouped[key].append(loc)
            locators = [", ".join(grouped[key]) for key in dict.fromkeys(canonical_keys)]
        keys = list(dict.fromkeys(canonical_keys))
        for k in keys:
            order.setdefault(k, len(order) + 1)
        replacements.append((marker, keys, line, context, locators))

    cited = [by_key[k] for k in order]
    ay_style = is_author_year_style(style)
    labels = apa_year_labels(cited) if ay_style else {}
    disambig = compute_author_disambiguation(cited, labels) if ay_style else {}
    parts, last = [], 0
    for m, keys, line, context, locators in replacements:
        nums = [order[k] for k in keys]
        sec_m = re.search(r"([^\s;()（）]{1,40},\s*(?:18|19|20)\d{2}[a-z]?\s*[,，]\s*(?:as cited in|转引自)\s+)", m[0])
        sec_pre = sec_m.group(1) if sec_m else ""
        if m["narrative"]:
            locator = ", " + locators[0] if locators and locators[0] else ""
            rec0 = by_key[keys[0]]
            names0 = [apa_author_family(a) for a in rec0.get("authors", []) if a.strip()]
            has_cjk0 = any(CJK_RE.search(n) for n in names0)
            narr_disp = _format_author_span(names0, has_cjk=has_cjk0, style=style, narrative=True, disambig_count=disambig.get(keys[0])) if (ay_style and names0) else m["narr_names"]
            if is_latex:
                opt = "[" + locators[0] + "]" if locator else ""
                new = narr_disp + " ~\\cite" + opt + "{" + keys[0] + "}"
            elif ay_style:
                yr_part = f"{labels[keys[0]]}{locator}"
                new = f"{narr_disp}（{yr_part}）" if has_cjk0 else f"{narr_disp} ({yr_part})"
            else:
                tag = "[" + str(nums[0]) + locator + "]"
                new = m["narr_names"] + " " + (f"<sup>{tag}</sup>" if style in ("nature", "acs") else tag)
        elif is_latex and m["author"] and any(locators):
            new = "; ".join("\\cite" + ("[" + loc + "]" if loc else "") + "{" + key + "}" for key, loc in zip(keys, locators))
        elif is_latex:
            new = m[0][:m.start("ids") - m.start()] + ",".join(keys) + "}" if m["tex"] else "\\cite{" + ",".join(keys) + "}"
        elif ay_style:
            lookup = dict(zip(keys, locators))
            all_cjk = all(any(CJK_RE.search(a) for a in by_key[k].get("authors", [])) for k in keys)
            rendered_items = [
                author_label(by_key[k], labels, style=style, disambig_count=disambig.get(k)) + (("，" if all_cjk else ", ") + lookup[k] if lookup.get(k) else "")
                for k in sorted(keys, key=lambda k: author_label(by_key[k], labels, style=style, disambig_count=disambig.get(k)))
            ]
            inner = sec_pre + ("；" if all_cjk else "; ").join(rendered_items)
            new = f"（{inner}）" if all_cjk else f"({inner})"
        elif style == "footnote":
            new = "".join(f"[^{n}]" for n in nums)
        else:
            new = (
                "[" + "; ".join(str(n) + (", " + loc if loc else "") for n, loc in zip(nums, locators)) + "]"
                if any(locators) else compressed(nums)
            )
            if m["super"] or m["usup"] or style in ("nature", "acs"):
                new = "<sup>" + new + "</sup>"
        parts.extend([body[last:m.start()], new])
        last = m.end()
        occurrences.append({
            "line": line,
            "original_tag": m[0],
            "rendered_tag": new,
            "cite_keys": keys,
            "assigned_numbers": nums,
            "context_sentence": context,
        })
        if m[0] != new:
            changes.append({"action": "citation_synced", "line": line, "from": m[0], "to": new, "keys": keys})
    edited = "".join(parts) + body[last:]
    bibliography = format_library(cited, "bibtex" if is_latex else style)
    if is_latex and cited and (allow_partial_sync or not issues):
        command = r"\bibliography{references_synced}"
        if re.search(r"\\(?:usepackage(?:\[[^]]*\])?\{biblatex\}|addbibresource\{)", edited):
            if re.search(r"\\addbibresource\{[^}]+\}", edited):
                edited = re.sub(r"\\addbibresource\{[^}]+\}", lambda _: r"\addbibresource{references_synced.bib}", edited, count=1)
            else:
                edited = edited.replace(r"\begin{document}", "\\addbibresource{references_synced.bib}\n\\begin{document}", 1)
            command = r"\printbibliography"
        elif r"\bibliographystyle{" not in edited:
            command = "\\bibliographystyle{" + ("apalike" if ay_style else "unsrt") + "}\n" + command
        if TEX_BIB.search(edited):
            edited = TEX_BIB.sub(lambda _: command, edited, count=1)
        elif r"\printbibliography" not in edited:
            at = edited.find(r"\end{document}")
            at = len(edited) if at < 0 else at
            edited = edited[:at] + command + "\n" + edited[at:]
    elif not is_latex and not allow_partial_sync and ((old_section and issues) or unsafe_number):
        edited = manuscript_text
        changes = [{"action": "review_required", "reason": "original bibliography and body retained together"}]
        retained.extend(
            {**{k: item[k] for k in ("line", "original_tag", "context_sentence", "cite_keys")}, "resolution": "matched_source"}
            for item in occurrences
        )
        occurrences, cited, order, bibliography = [], [], {}, old_section
    elif not is_latex and cited:
        title = "## 参考文献" if re.search(r"[\u3400-\u9fff]", edited) else "## References"
        rendered_section = title + "\n\n" + bibliography
        if REF_ANCHOR in edited:
            edited = edited.replace(REF_ANCHOR, rendered_section.rstrip(), 1)
        else:
            edited = edited.rstrip() + "\n\n" + rendered_section
    elif not cited and old_section:
        edited = manuscript_text
    if REF_ANCHOR in edited:
        edited = re.sub(rf"\n{{0,2}}{re.escape(REF_ANCHOR)}\n{{0,2}}", "\n\n", edited)

    if occurrences:
        search_pos = 0
        for occ in occurrences:
            found = edited.find(occ["rendered_tag"], search_pos)
            if found >= 0:
                occ["edited_line"] = edited.count("\n", 0, found) + 1
                search_pos = found + len(occ["rendered_tag"])

    citation_map = {
        "schema_version": "writing-04-citation-map/v2",
        "style": style,
        "is_latex": is_latex,
        "cited_count": len(cited),
        "original_number_map": old_map,
        "cited_order": [{"number": n, "cite_key": k, "ref_id": by_key[k]["ref_id"]} for k, n in order.items()],
        "in_text_occurrences": occurrences,
        "unresolved_keys": issues,
        "retained_original_occurrences": sorted(retained, key=lambda item: item["line"]),
    }
    return {
        "synced_manuscript": edited,
        "formatted_bibliography": bibliography,
        "citation_map": citation_map,
        "change_log": changes,
        "cited_records": cited,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("manuscript", "lib", "out-manuscript", "out-bib", "out-map"):
        p.add_argument("--" + name, required=True, type=Path)
    p.add_argument("--style", default="gbt7714")
    p.add_argument("--insert-map", type=Path)
    args = p.parse_args()
    edits = json.loads(args.insert_map.read_text(encoding="utf-8")) if args.insert_map else []
    res = sync_manuscript(
        args.manuscript.read_text(encoding="utf-8"),
        json.loads(args.lib.read_text(encoding="utf-8")),
        style=args.style,
        is_latex=args.manuscript.suffix == ".tex",
        insert_claims=edits.get("insert_claims", []) if isinstance(edits, dict) else edits,
    )
    write_text_lf(args.out_manuscript, res["synced_manuscript"])
    write_text_lf(args.out_bib, res["formatted_bibliography"])
    write_json_atomic(args.out_map, res["citation_map"])


if __name__ == "__main__":
    main()
