#!/usr/bin/env python3
"""High-precision verification of polished prose: separate blocking must_fix from advisory warnings."""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

from text_utils import (
    edit_similarity,
    extract_citation_tokens,
    extract_numeric_tokens,
    extract_protected_tokens,
    fact_key,
    fold_text,
    is_numeric_token,
    load_style_profiles,
    write_json_atomic,
)

ALIGN = "sentence_alignment"
FACTS = "numeric_formula_citation_invariance"
CLAIM = "hedging_and_causality_conservation"
SCOPE = "negation_and_scope_invariance"
TERMS = "terminology_and_register_consistency"
AUDIT = "minimal_edit_and_explainability"

PLACEHOLDER = re.compile(r"\b(?:TODO|TBD|FIXME)\b|\[(?:insert|placeholder)\b", re.I)
GENERIC_REASON = {
    "polish", "improve", "better", "improve clarity", "improved clarity",
    "润色", "优化", "改善表述", "agent 学术语域与句法微调",
}

_ZH_NON_NEG = re.compile(
    r"不仅如此|不仅|不但|不只|不止|不同|不断|不少|不难|不妨|不必|不可避免|"
    r"不失为|不乏|不尽相同|无疑|无论|无需|无须|不言而喻|众所周知|毋庸置疑"
)
_EN_NON_NEG = re.compile(
    r"\b(?:not only|no doubt|needless to say|notably|non[- ]?parametric|non[- ]?linear)\b",
    re.I,
)

POLARITY_PATTERNS = {
    "negative": re.compile(
        r"\b(?:not|never|no|neither|nor|none|nothing|nowhere|without|cannot|unable to|"
        r"fail(?:s|ed)? to|lack(?:s|ed)?|absence of|non[- ]?significant(?:ly)?)\b|n['’]t\b|"
        r"未能|无法|不能|并非|并不|没有|尚未|未|无|不",
        re.I,
    ),
    "unless": re.compile(r"\bunless\b|除非", re.I),
}

QUANT_BOUND_PATTERNS = {
    "at_least": re.compile(r"\b(?:at least|(?:no|not) (?:fewer|less) than|a minimum of)\b|至少|不低于|不少于", re.I),
    "at_most": re.compile(r"\b(?:at most|(?:no|not) more than|a maximum of)\b|至多|不超过|最多", re.I),
    "exclusive": re.compile(r"\b(?:only|solely|exclusively)\b|仅仅|仅(?=[在能有是用])|只(?=[在能有是])", re.I),
    "increase": re.compile(r"\b(?:increas(?:e[ds]?|ing)|higher|rose|rise[sn]?|elevated|greater)\b|增加|增高|增大|升高|高于", re.I),
    "decrease": re.compile(r"\b(?:decreas(?:e[ds]?|ing)|lower(?:ed)?|fell|fall[sn]?|reduc(?:e[ds]?|tion)|declined)\b|降低|降至|减少|低于", re.I),
}

# 6-rung bidirectional epistemic/causal claim-strength ladder
_LADDER_RUNGS: tuple[tuple[int, re.Pattern[str]], ...] = (
    (1, re.compile(r"\b(?:is consistent with|(?:may|might|could)\s+suggest|tentative(?:ly)?|preliminar(?:y|ily))\b|可能提示|初步表明", re.I)),
    (2, re.compile(r"\b(?:is|are|was|were)?\s*(?:associat(?:ed|es|ion)\s+with|relat(?:ed|es)\s+to|correlat(?:ed|es|ion)\s+with|coincid(?:ed|es)\s+with|accompanied by|linked to)\b|相关|关联|伴随", re.I)),
    (3, re.compile(r"\b(?:predicts?|predicted|predictive of)\b|预测|预示", re.I)),
    (4, re.compile(r"\b(?:contribut(?:es?|ed)\s+to)\b|有助于|促进", re.I)),
    (5, re.compile(r"\b(?:affects?|affected|influences?|influenced|leads?\s+to|led\s+to|shapes?|shaped|drives?|drove)\b|影响|导致|驱动", re.I)),
    (6, re.compile(r"\b(?:caus(?:es?|ed)|determin(?:es?|ed)|prov(?:es?|ed|en)|demonstrates?\s+that|establishes?\s+that|definitively|undoubtedly|certainly)\b|引起|诱发|决定|归因于|证明|毫无疑问|必然", re.I)),
)
_MODAL_HEDGE_RE = re.compile(r"\b(?:may|might|could)\b|可能|或许|也许", re.I)

CERTAINTY = {
    "tentative": re.compile(
        r"\b(?:may|might|could|possibly|potentially|perhaps|likely|probab(?:ly|le)|"
        r"plausib(?:ly|le)|appear(?:s|ed)? to|seem(?:s|ed)? to|suggest(?:s|ed)?|"
        r"indicat(?:e[sd]?|ing)|tend(?:s|ed)? to)\b|可能|或许|也许|有望|似乎|提示|倾向于|初步表明",
        re.I,
    ),
    "absolute": re.compile(
        r"\b(?:prov(?:e[sd]?|en)|definitively|definitely|undoubtedly|certainly|always|inevitably)\b|"
        r"证明|必然|毫无疑问|绝对|始终",
        re.I,
    ),
    "correlational": re.compile(
        r"\b(?:associat(?:ed|ion)\s+with|correlat(?:ed|ion|es?)\s+with|coincid(?:ed|es?)\s+with|"
        r"accompanied by|linked to)\b|相关|关联|伴随",
        re.I,
    ),
    "causal": re.compile(
        r"\b(?:caus(?:e[ds]?|al|ation)|lead(?:s|ing)? to|led to|result(?:ed|s|ing)?\s+(?:in|from)|"
        r"driv(?:e[sn]?|ing)|drove|induc(?:e[sd]?|ing)|attributable to)\b|导致|引起|诱发|归因于|源于",
        re.I,
    ),
}

# 3-category protected hedging phrases (drop changes truth conditions / disclosures)
PROTECTED_HEDGES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("epistemic", re.compile(
        r"\b(?:preliminary|exploratory|tentative(?:ly)?|in (?:our|this) sample|for this cohort|under the conditions tested)\b|"
        r"初步|探索性|在本样本中|在本队列中",
        re.I,
    )),
    ("reflexivity", re.compile(
        r"\b(?:from a former [^.;,]{2,40} perspective|served on the [^.;,]{2,50}|as participants? in (?:the )?[^.;,]{2,40})\b|"
        r"以.{1,15}(?:身份|视角)|研究者立场",
        re.I,
    )),
    ("temporal", re.compile(
        r"\b(?:between (?:19|20)\d{2} and (?:19|20)\d{2}|(?:19|20)\d{2}\s*[–-]\s*(?:19|20)\d{2}|"
        r"during (?:their|his|her|its) [^.;,]{2,35} in (?:19|20)\d{2}|former (?:chair|director|evaluator|member|minister|official))\b|"
        r"(?:19|20)\d{2}\s*[至—-]\s*(?:19|20)\d{2}\s*年",
        re.I,
    )),
)

CLAUSES = re.compile(r"\s*\b(?:but|whereas|however|although)\b\s*|[;；]|然而|但是|而非", re.I)

VAGUE_WORDS_25 = (
    "delve", "tapestry", "landscape", "pivotal", "crucial", "foster", "showcase", "testament",
    "navigate", "leverage", "realm", "embark", "underscore", "multifaceted", "nuanced",
    "comprehensive", "robust", "intricate", "cornerstone", "paradigm", "synergy", "holistic",
    "streamline", "cutting-edge", "groundbreaking",
)
_VAGUE_WORD_RE = re.compile(r"\b(" + "|".join(re.escape(w) for w in VAGUE_WORDS_25) + r")\b", re.I)
_DISCIPLINE_EXEMPT_CTX = {
    "robust": re.compile(r"estimator|regression|standard error|statistic|optimiz|control|pca|m-estimator|loss|bound", re.I),
    "landscape": re.compile(r"ecolog|geograph|habitat|forest|loss|energy|fitness|adaptive|urban|soil|watershed", re.I),
    "paradigm": re.compile(r"paradigm shift|experimental paradigm|cognitive paradigm", re.I),
    "navigate": re.compile(r"wayfinding|spatial|robot|autonomous|maze|gps|aerial|map", re.I),
}
_THROAT_CLEARERS_RE = re.compile(
    r"\b(?:in the realm of|it(?:'s| is) important to note that|it is worth mentioning that|"
    r"in today['’]s rapidly evolving|this serves as a testament to|it goes without saying that|"
    r"in order to|it should be noted that|as a matter of fact|when it comes to|"
    r"at the end of the day|with that being said)\b",
    re.I,
)
_META_COMMENTARY_RE = re.compile(
    r"\b(?:this section will discuss|the following paragraph examines|we now turn our attention to)\b",
    re.I,
)
_ROADMAP_RE = re.compile(r"\b(?:section|chapter)\s+\d+\s+(?:reviews?|describes?|presents?|outlines?|introduces?)\b", re.I)

_SYNONYM_FAMILIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("learners_construct", ("student", "students", "learner", "learners", "participant", "participants", "subject", "subjects")),
    ("patients_construct", ("patient", "patients", "case", "cases", "individual", "individuals")),
    ("models_construct", ("model", "models", "architecture", "architectures", "framework", "frameworks")),
)

_LANGUAGE_RULES = (
    ("plural_agreement", re.compile(
        r"\b(?:the|these|those|both|our)\s+(?:results|findings|measurements|samples|experiments|"
        r"observations|estimates|participants|patients|groups|models|methods|values|catalysts)\s+"
        r"(?:was|is|has|shows|indicates|suggests|demonstrates|exhibits)\b", re.I),
     "Check the finite verb against the plural subject."),
    ("count_noun_number", re.compile(
        r"\b(?:[2-9]|[1-9]\d+|two|three|four|five|six|seven|eight|nine|ten|several|many|multiple)\s+"
        r"(?:participant|patient|group|replicate|experiment|measurement|sample|dataset|chamber|trial|"
        r"specimen|condition|cycle)(?=\s*(?:[.,;:!?)]|$))", re.I),
     "Check whether this count noun needs a plural ending."),
    ("duplicated_function_word", re.compile(r"\b(the|of|and|with|from|these)\s+\1\b", re.I),
     "Check whether the repeated function word is a transcription error."),
    ("chinglish_or_filler", re.compile(
        r"\b(?:more and more|due to the fact that|in order to investigate|as is known to all|"
        r"needless to say|with the rapid development of|in a word|a lot of)\b|众所周知|毋庸置疑|显而易见", re.I),
     "Consider a tighter, more formal academic phrasing."),
)
_INLINE_LITERAL = re.compile(r"\x60[^\x60]*\x60|\$[^$\n]+\$|\\\(.*?\\\)|\\\[.*?\\\]")
_PREPOSITION = re.compile(r"\b(?:of|among|between|from|in|on|for|with|as|to|near|across)\s+$", re.I)


def language_diagnostics(text: str) -> list[dict]:
    """Return advisory surface, vague-word (discipline-exempt), and throat-clearing issues."""
    prose = _INLINE_LITERAL.sub(lambda m: " " * len(m[0]), text)
    issues = []
    for code, pattern, message in _LANGUAGE_RULES:
        for match in pattern.finditer(prose):
            if code == "plural_agreement" and _PREPOSITION.search(prose[:match.start()]):
                continue
            issues.append({
                "code": code,
                "start": match.start(),
                "end": match.end(),
                "excerpt": text[match.start():match.end()],
                "message": message,
            })
    for match in _VAGUE_WORD_RE.finditer(prose):
        word = match.group(1).lower()
        exempt_re = _DISCIPLINE_EXEMPT_CTX.get(word)
        ctx = prose[max(0, match.start() - 55):min(len(prose), match.end() + 55)]
        if exempt_re and exempt_re.search(ctx):
            continue
        issues.append({
            "code": "vague_or_inflated_term",
            "start": match.start(),
            "end": match.end(),
            "excerpt": text[match.start():match.end()],
            "message": f"Confirm whether '{word}' is precise here or can be replaced by a domain-specific term.",
        })
    for match in _THROAT_CLEARERS_RE.finditer(prose):
        issues.append({
            "code": "throat_clearing_opener",
            "start": match.start(),
            "end": match.end(),
            "excerpt": text[match.start():match.end()],
            "message": "Consider trimming unnecessary throat-clearing phrasing while preserving epistemic hedges.",
        })
    if not _ROADMAP_RE.search(prose):
        for match in _META_COMMENTARY_RE.finditer(prose):
            issues.append({
                "code": "meta_commentary_opener",
                "start": match.start(),
                "end": match.end(),
                "excerpt": text[match.start():match.end()],
                "message": "Prefer stating the substantive analysis directly instead of meta-commentary.",
            })
    return sorted(issues, key=lambda item: (item["start"], item["code"]))


def _clean_for_polarity(text: str) -> str:
    s = _ZH_NON_NEG.sub(" ", text)
    s = _EN_NON_NEG.sub(" ", s)
    for bound in ("at_least", "at_most"):
        s = QUANT_BOUND_PATTERNS[bound].sub(" ", s)
    return s


def _polarity_markers(text: str) -> dict[str, int]:
    cleaned = _clean_for_polarity(text)
    return {k: len(m) for k, pat in POLARITY_PATTERNS.items() if (m := pat.findall(cleaned))}


def _bound_markers(text: str) -> dict[str, int]:
    s = text
    out = {}
    for bound in ("at_least", "at_most"):
        s, count = QUANT_BOUND_PATTERNS[bound].subn(" ", s)
        if count:
            out[bound] = count
    for key in ("exclusive", "increase", "decrease"):
        if m := QUANT_BOUND_PATTERNS[key].findall(s):
            out[key] = len(m)
    return out


def _certainty_markers(text: str) -> dict[str, int]:
    return {k: len(m) for k, pat in CERTAINTY.items() if (m := pat.findall(text))}


def _ladder_rungs(text: str) -> list[int]:
    return [rung for rung, pat in _LADDER_RUNGS if pat.search(text)]


def _dropped_protected_hedges(original: str, target: str) -> list[dict[str, Any]]:
    folded_tgt = fold_text(target).casefold()
    dropped = []
    for cat, pat in PROTECTED_HEDGES:
        missing = []
        for m in pat.finditer(original):
            phrase = fold_text(m.group(0)).casefold().strip()
            if phrase and phrase not in folded_tgt:
                missing.append(m.group(0).strip())
        if missing:
            dropped.append({"category": cat, "phrases": missing})
    return dropped


def _detect_synonym_cycling(src_sents: list[dict], pol_sents: list[dict]) -> list[dict]:
    src_blob = " ".join(s.get("source_text", "") for s in src_sents if s.get("role") == "prose").casefold()
    pol_blob = " ".join(s.get("polished_text", "") for s in pol_sents).casefold()
    findings = []
    for fam_name, members in _SYNONYM_FAMILIES:
        src_used = [w for w in members if re.search(rf"\b{re.escape(w)}\b", src_blob)]
        pol_used = [w for w in members if re.search(rf"\b{re.escape(w)}\b", pol_blob)]
        # Flag only when polishing introduced extra synonymous labels absent in the source
        extra = [w for w in pol_used if w not in src_used]
        if len(src_used) <= 2 and len(pol_used) >= 3 and len(extra) >= 2:
            findings.append({
                "check": TERMS,
                "reason": "synonym_cycling_detected",
                "family": fam_name,
                "source_terms": src_used,
                "target_terms": pol_used,
            })
    return findings


def _term_pattern(term: str) -> re.Pattern:
    start = r"(?<![A-Za-z0-9_-])" if term[:1].isascii() and term[:1].isalnum() else ""
    end = r"(?![A-Za-z0-9_-])" if term[-1:].isascii() and term[-1:].isalnum() else ""
    literal = re.escape(term)
    if term.isascii() and term.islower() and term[:1].isalpha():
        literal = "(?:" + literal + "|^" + re.escape(term.capitalize()) + ")"
    return re.compile(start + literal + end)


def _paired_subjects(sentence: str):
    """Identify explicit labels preceding paired results in a 'respectively' clause."""
    if not re.search(r"\brespectively\b|分别", sentence, re.I):
        return None
    head = re.split(
        r"\b(?:were|was|is|are|had|have|has|show(?:ed|s)?|yield(?:ed|s)?|reach(?:ed|es)?|"
        r"record(?:ed)?|achiev(?:e[ds]?)|exhibit(?:ed)?)\b|分别",
        sentence, maxsplit=1, flags=re.I,
    )[0]
    if re.search(r"\d\s*[%°]", head):
        return None
    pair = re.split(r"\band\b|与|和|及|、", head, flags=re.I)
    if len(pair) != 2:
        return None
    ignore = {"the", "for", "in", "with", "of", "group", "groups", "arm", "arms", "condition", "conditions",
              "samples", "sample", "both", "cohort", "cohorts", "mean", "means", "rate", "rates"}

    def labels(side):
        side = re.sub(r"^(?:在|对于|其中)", "", side.strip())
        return {w.casefold() for w in re.findall(r"[A-Za-z][\w-]*|[\u3400-\u9fff]+", side, flags=re.ASCII)
                if w.casefold() not in ignore}

    a, b = map(labels, pair)
    return a - b, b - a


def verify_translation(row: dict, glossary: dict) -> list[dict]:
    """Check transferable facts and explicit bilingual terminology across one aligned pair."""
    src = unicodedata.normalize("NFKC", row["polished_text"])
    tgt = unicodedata.normalize("NFKC", row["translation"])
    location = {"sent_id": row["sent_id"], "source_location": row.get("source_location")}
    issues = []
    numeric = r"(?<![0-9.])(?:[+−-]?(?:\d+(?:[.,]\d+)*|\.\d+)(?:[eE][+−-]?\d+)?)(?:\s*%)?"
    formula = r"\\(?:cite[tp]?|eqref|ref|label)\{[^}]+\}|\$[^$\n]+\$"

    for label, pattern in (("numeric_values", numeric), ("math_or_latex_references", formula)):
        def items(text):
            text = re.sub(r"百分之\s*(\d+(?:\.\d+)?)", r"\1%", text)
            text = re.sub(r"(\d)\s*(?:percent|per cent)\b", r"\1%", text, flags=re.I)
            out = []
            for m in re.finditer(pattern, text):
                tok = m.group().replace("−", "-").replace(" ", "")
                tok = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", tok)
                out.append(tok)
            return Counter(out)

        before, after = items(src), items(tgt)
        if before != after:
            issues.append({**location, "code": "translation_" + label, "blocking": True,
                           "missing": list((before - after).elements()), "added": list((after - before).elements())})

    aliases = {
        "千赫兹": "kHz", "赫兹": "Hz", "毫秒": "ms", "秒": "s", "分钟": "min", "小时": "h",
        "千克": "kg", "毫克": "mg", "微克": "μg", "克": "g", "毫升": "mL", "升": "L",
        "纳米": "nm", "微米": "μm", "毫米": "mm", "厘米": "cm", "米": "m",
        "千帕": "kPa", "兆帕": "MPa", "摄氏度": "°C", "开尔文": "K",
        "毫克/升": "mg/L", "微克/升": "μg/L", "毫克/毫升": "mg/mL",
        "hertz": "Hz", "kilohertz": "kHz", "kelvin": "K", "degrees Celsius": "°C",
    }
    for name, symbol in (("second", "s"), ("millisecond", "ms"), ("minute", "min"), ("hour", "h"),
                         ("kilogram", "kg"), ("gram", "g"), ("milligram", "mg"), ("microgram", "μg"),
                         ("liter", "L"), ("litre", "L"), ("milliliter", "mL"), ("millilitre", "mL"),
                         ("meter", "m"), ("metre", "m"), ("nanometer", "nm"), ("micrometer", "μm")):
        aliases.update({name: symbol, name + "s": symbol})
    units = sorted(set(aliases) | set(aliases.values()), key=len, reverse=True)
    unit_pat = re.compile(r"([+−-]?\d+(?:\.\d+)?)\s*(" + "|".join(map(re.escape, units)) + r")(?![A-Za-z])")

    def measurements(text):
        return Counter((m[1].replace("−", "-"), aliases.get(m[2], m[2])) for m in unit_pat.finditer(text))

    left, right = measurements(src), measurements(tgt)
    if left != right:
        issues.append({**location, "code": "translation_measurement_units", "blocking": True,
                       "missing": list((left - right).elements()), "added": list((right - left).elements())})

    for entry in glossary.get("entries", []):
        if not entry.get("bilingual"):
            continue
        for variant in entry.get("variants", []):
            canonical = entry["canonical"]
            for a, b in ((variant, canonical), (canonical, variant)):
                if _term_pattern(a).search(src) and not _term_pattern(b).search(tgt):
                    issues.append({**location, "code": "check_translation_terminology", "blocking": False,
                                   "source_term": a, "expected": b})
    return issues


def verify_polish(
    polished_doc: dict[str, Any],
    guarded: dict[str, Any],
    glossary: dict[str, Any],
    *,
    style_path: Path | None = None,
) -> dict[str, Any]:
    profiles = load_style_profiles(style_path)
    src_sents = guarded.get("sentences", [])
    pol_sents = polished_doc.get("sentences", [])
    checks = dict.fromkeys((ALIGN, FACTS, CLAIM, SCOPE, TERMS, AUDIT), True)
    must_fix: list[dict] = []
    warnings: list[dict] = []
    evidence: list[dict] = []
    src_ids = [s.get("sent_id") for s in src_sents]
    pol_ids = [s.get("sent_id") for s in pol_sents]
    source_by_id = {s.get("sent_id"): s for s in src_sents}

    def fail(check: str, record: dict, reason: str, **details) -> None:
        checks[check] = False
        must_fix.append({"check": check, **record, "reason": reason, **details})

    if src_ids != pol_ids or len(set(pol_ids)) != len(pol_ids) or not src_ids:
        fail(ALIGN, {}, "empty_input_or_sentence_order_mismatch", expected_ids=src_ids, actual_ids=pol_ids)

    locked = [e for e in glossary.get("entries", []) if e.get("locked") and e.get("canonical")]
    phrases = profiles.get("banned_colloquial_or_hype_en", []) + profiles.get("banned_colloquial_or_hype_zh", [])
    locked_forms = [
        (e, [(v, _term_pattern(v)) for v in dict.fromkeys([e["canonical"], *e.get("variants", [])]) if v])
        for e in locked
    ]
    token_total = token_errors = edited = claim_count = claim_failures = 0
    register_failures = term_failures = 0
    language_rows = []
    source_flags = target_flags = cleared_flags = 0
    term_first_seen: dict[str, dict] = {}
    defined = set()

    for row in pol_sents:
        sid = row.get("sent_id")
        if sid not in source_by_id:
            continue
        source = source_by_id[sid]
        loc = {k: source[k] for k in ("sent_id", "line", "source_location") if k in source}
        original = source["source_text"]
        target = row.get("polished_text")
        if row.get("source_text") != original:
            fail(ALIGN, loc, "audit_source_differs_from_guarded_original")
        if not isinstance(target, str) or not target.strip():
            fail(ALIGN, loc, "empty_target")
            continue
        changed = original != target
        edited += int(changed)
        if source.get("role") in {"verbatim_block", "structural"} and changed:
            fail(FACTS, loc, "structural_or_verbatim_content_changed")

        before = [token.strip() for token in extract_protected_tokens(original)]
        after = [token.strip() for token in extract_protected_tokens(target)] if changed else before
        old_keys, new_keys = list(map(fact_key, before)), list(map(fact_key, after))
        old_counts, new_counts = Counter(old_keys), Counter(new_keys)
        missing = list((old_counts - new_counts).elements())
        added = list((new_counts - old_counts).elements())
        token_total += sum((old_counts | new_counts).values())
        token_errors += len(added) + len(missing)

        tok_changed_here = False
        if added or missing:
            fail(FACTS, loc, "protected_items_changed", removed=missing, added=added)
            tok_changed_here = True
        elif changed:
            # Fold-before-split numeric & narrative-citation checks (e.g. -0.45 vs 0.58-0.92, Smith (2020))
            n_before, n_after = extract_numeric_tokens(original), extract_numeric_tokens(target)
            c_before, c_after = extract_citation_tokens(original), extract_citation_tokens(target)
            if n_before != n_after:
                norm_nb = Counter({k.replace(",", ""): v for k, v in n_before.items()})
                norm_na = Counter({k.replace(",", ""): v for k, v in n_after.items()})
                if norm_nb == norm_na:
                    warnings.append({**loc, "reason": "number_format_changed",
                                     "removed": list((n_before - n_after).elements()),
                                     "added": list((n_after - n_before).elements())})
                else:
                    fail(FACTS, loc, "protected_items_changed",
                         removed=list((n_before - n_after).elements()),
                         added=list((n_after - n_before).elements()))
                    tok_changed_here = True
            if c_before != c_after:
                fail(FACTS, loc, "protected_items_changed",
                     removed=list((c_before - c_after).elements()),
                     added=list((c_after - c_before).elements()))
                tok_changed_here = True

        if not tok_changed_here and not added and not missing and old_keys != new_keys:
            old_nums = [fact_key(t) for t in before if is_numeric_token(t)]
            new_nums = [fact_key(t) for t in after if is_numeric_token(t)]
            if len(old_nums) >= 2 and old_nums != new_nums:
                warnings.append({**loc, "reason": "check_reordered_quantities",
                                 "source_quantities": old_nums, "target_quantities": new_nums})
        if changed and sum(bool(re.search(r"\d", x)) for x in before) >= 2:
            first, second = _paired_subjects(original), _paired_subjects(target)
            if first and second and first[0] & second[1] and first[1] & second[0]:
                fail(FACTS, loc, "paired_entities_swapped_at_unchanged_values",
                     original_left=sorted(first[0] & second[1]), original_right=sorted(first[1] & second[0]),
                     protected_items=before)

        audit_row = {**loc, "protected_source_items": before, "protected_target_items": after}
        evidence.append(audit_row)
        if source.get("role") != "prose":
            continue

        claim_count += 1
        if changed:
            old_claim, new_claim = _certainty_markers(original), _certainty_markers(target)
            old_rungs, new_rungs = _ladder_rungs(original), _ladder_rungs(target)
            old_modal = bool(_MODAL_HEDGE_RE.search(original))
            new_modal = bool(_MODAL_HEDGE_RE.search(target))
            audit_row.update(source_claim_markers=old_claim, target_claim_markers=new_claim,
                             source_rungs=old_rungs, target_rungs=new_rungs)

            old_set, new_set = set(old_claim), set(new_claim)
            corr_causal_flip = (
                ("correlational" in old_set and "causal" in new_set and "causal" not in old_set)
                or ("causal" in old_set and "correlational" in new_set and "correlational" not in old_set)
            )
            tentative_to_abs = ("tentative" in old_set and "absolute" in new_set and "absolute" not in old_set)
            modal_dropped = old_modal and not new_modal
            rung_shifted = bool(
                old_rungs and new_rungs and max(old_rungs) != max(new_rungs)
                and (
                    abs(max(old_rungs) - max(new_rungs)) >= 1
                    and not (max(old_rungs) == 5 and max(new_rungs) == 6 and "causes" not in target.lower() and "proves" not in target.lower())
                )
            )
            if corr_causal_flip or tentative_to_abs or modal_dropped or rung_shifted:
                direction = (
                    "modal_hedge_dropped" if modal_dropped
                    else ("downgraded" if old_rungs and new_rungs and max(new_rungs) < max(old_rungs) else "upgraded")
                )
                fail(CLAIM, loc, "claim_strength_or_relation_changed",
                     ladder_direction=direction, source=old_claim, target=new_claim,
                     source_rungs=old_rungs, target_rungs=new_rungs)
                claim_failures += 1
            elif old_claim != new_claim:
                warnings.append({**loc, "reason": "review_claim_wording_shift", "source": old_claim, "target": new_claim})

            for drop in _dropped_protected_hedges(original, target):
                fail(CLAIM, loc, "protected_hedge_dropped", **drop)
                claim_failures += 1

            # Hard polarity reversal check (ignoring Chinese/English non-negating compounds)
            old_pol, new_pol = _polarity_markers(original), _polarity_markers(target)
            old_clauses_pol = [_polarity_markers(c) for c in CLAUSES.split(original)]
            new_clauses_pol = [_polarity_markers(c) for c in CLAUSES.split(target)]
            if old_pol != new_pol or (len(old_clauses_pol) == len(new_clauses_pol) and old_clauses_pol != new_clauses_pol):
                fail(SCOPE, loc, "polarity_reversed_or_dropped", source=old_pol, target=new_pol)
            else:
                old_bnd, new_bnd = _bound_markers(original), _bound_markers(target)
                dir_flip = (
                    ("increase" in old_bnd and "decrease" in new_bnd and "decrease" not in old_bnd)
                    or ("decrease" in old_bnd and "increase" in new_bnd and "increase" not in old_bnd)
                    or ("at_least" in old_bnd and "at_most" in new_bnd and "at_most" not in old_bnd)
                    or ("at_most" in old_bnd and "at_least" in new_bnd and "at_least" not in old_bnd)
                )
                if dir_flip or ("at_least" in old_bnd) != ("at_least" in new_bnd) or ("at_most" in old_bnd) != ("at_most" in new_bnd) or ("exclusive" in old_bnd) != ("exclusive" in new_bnd):
                    fail(SCOPE, loc, "scope_bound_or_direction_changed", source=old_bnd, target=new_bnd)

            etype = str(row.get("edit_type") or "").strip().casefold()
            reason = str(row.get("rationale") or "").strip().strip(" .。").casefold()
            if etype in {"", "unchanged", "preserved"} or not reason or reason in GENERIC_REASON:
                fail(AUDIT, loc, "changed_sentence_needs_specific_type_and_rationale")
            sim = edit_similarity(original, target)
            if sim < 0.35:
                warnings.append({**loc, "reason": "review_extensive_rewrite_against_source", "character_similarity": sim})

        if PLACEHOLDER.search(target) and not PLACEHOLDER.search(original):
            fail(AUDIT, loc, "introduced_placeholder")

        out_of_scope = row.get("edit_type") in {"out_of_scope", "outside_scope"} or source.get("in_scope") is False
        if out_of_scope and not changed:
            continue

        source_issues = language_diagnostics(original)
        target_issues = language_diagnostics(target) if changed else source_issues
        if source_issues or target_issues:
            language_rows.append({**loc, "source": source_issues, "polished": target_issues})
            source_flags += len(source_issues)
            target_flags += len(target_issues)
            original_counts = Counter(item["code"] for item in source_issues)
            final_counts = Counter(item["code"] for item in target_issues)
            cleared_flags += sum((original_counts - final_counts).values())
            for item in target_issues:
                warnings.append({**loc, **item, "reason": "review_language_in_context"})

        for phrase in phrases:
            if _term_pattern(phrase.casefold()).search(target.casefold()):
                if _term_pattern(phrase.casefold()).search(original.casefold()):
                    warnings.append({**loc, "reason": "review_register_in_context", "phrase": phrase})
                else:
                    register_failures += 1
                    fail(TERMS, loc, "introduced_colloquial_or_hype_expression", phrase=phrase)

        for entry, forms in locked_forms:
            if entry.get("bilingual"):
                continue
            canon = entry["canonical"]
            expansion = entry.get("full_form")
            if expansion and canon not in defined and _term_pattern(canon).search(target):
                defined.add(canon)
                original_definition = re.search(re.escape(expansion) + r"\s*\(" + re.escape(canon) + r"\)", original, re.I)
                if original_definition and expansion.casefold() not in target.casefold():
                    term_failures += 1
                    fail(TERMS, loc, "first_definition_lost_or_changed", abbreviation=canon, source_expansion=expansion)
                elif not original_definition and expansion.casefold() not in target.casefold():
                    warnings.append({**loc, "reason": "check_first_use_expansion", "abbreviation": canon,
                                     "attested_expansion": expansion})
            if any(p.search(target) for _, p in forms):
                term_first_seen.setdefault(canon, loc)
            if entry.get("source") != "custom_glossary" and not entry.get("variants"):
                continue
            if any(pattern.search(original) for _, pattern in forms) and not forms[0][1].search(target):
                plural_pat = _term_pattern(canon + "s")
                if not plural_pat.search(target):
                    term_failures += 1
                    fail(TERMS, loc, "locked_term_missing", expected=canon)
            target_without_canonical = forms[0][1].sub(" ", target)
            for variant, pattern in forms[1:]:
                if pattern.search(target_without_canonical):
                    term_failures += 1
                    fail(TERMS, loc, "noncanonical_variant", variant=variant, expected=canon)

    if edited > 0:
        warnings.extend(_detect_synonym_cycling(src_sents, pol_sents))

    if glossary.get("conflicts"):
        for c in glossary["conflicts"]:
            if c.get("code") == "glossary_conflict":
                fail(TERMS, {}, "custom_glossary_conflict", conflict=c)
            else:
                warnings.append({"reason": "review_acronym_expansion_variation", **c})

    return {
        "schema_version": "writing-02-qa/v3",
        "passed": all(checks.values()),
        "checks": checks,
        "metrics": {
            "sentence_count": len(pol_sents),
            "edited_count": edited,
            "token_invariance": round(max(0.0, 1 - token_errors / token_total), 4) if token_total else 1.0,
            "hedging_causality_conservation": round(1 - claim_failures / claim_count, 4) if claim_count else 1.0,
            "terminology_consistency": float(term_failures == 0),
            "register_cleanliness": float(register_failures == 0),
            "source_language_flags": source_flags,
            "remaining_language_flags": target_flags,
            "cleared_language_flags": cleared_flags,
        },
        "must_fix": must_fix,
        "violations": must_fix,
        "warnings": warnings,
        "language_diagnostics": language_rows,
        "evidence_by_sentence": evidence,
        "term_first_occurrence": term_first_seen,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify polished manuscript invariants and rationales.")
    parser.add_argument("--doc", required=True)
    parser.add_argument("--guarded", required=True)
    parser.add_argument("--glossary", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    doc = json.loads(Path(args.doc).read_text(encoding="utf-8"))
    grd = json.loads(Path(args.guarded).read_text(encoding="utf-8"))
    gls = json.loads(Path(args.glossary).read_text(encoding="utf-8"))
    rep = verify_polish(doc, grd, gls)
    write_json_atomic(Path(args.out), rep)
    print(json.dumps({"passed": rep["passed"], "checks": rep["checks"],
                      "must_fix": len(rep["must_fix"]), "warnings": len(rep["warnings"])}, ensure_ascii=False))
    return 0 if rep["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
