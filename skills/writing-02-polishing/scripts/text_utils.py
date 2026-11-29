#!/usr/bin/env python3
"""Shared I/O, fold-before-split token conservation, invariant spans, and style loader."""

from __future__ import annotations

import json
import os
import re
import tempfile
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent

_DASH_FOLD = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2015": "-", "\u2212": "-"})
_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_CODE_SPAN_RE = re.compile(r"`[^`\n]*`")

_MANTISSA = r"(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)"
_EXPONENT = r"(?:[eE][-+]?\d+)?"
FOLDED_NUMBER_RE = re.compile(
    rf"(?:(?<=[\s(\[=:,;])|^)-?{_MANTISSA}{_EXPONENT}%?(?![A-Za-z\d]|\.\d)"
    rf"|(?<![A-Za-z\d.]){_MANTISSA}{_EXPONENT}%?(?![A-Za-z\d]|\.\d)"
)
BRACKET_CITE_RE = re.compile(r"\[@[^\]]+\]|[\[【]\s*\d[\d,;\s-]*[\]】]")
_PAREN_YEAR_RE = re.compile(r"[(（][^()（）\n]{0,160}?(?:18|19|20)\d{2}[a-z]?[^()（）\n]{0,40}[)）]")
_LEADING_NARRATIVE_RE = re.compile(
    r"((?<![A-Za-z])(?:[A-Z][A-Za-z'’-]+(?:\s+(?:&|and|et\s+al\.?))?(?:\s+|,\s*)){1,5})$"
)

_NUMBER = r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
_UNIT = (
    r"(?:wt\.?\s*%|mol\s*%|vol\.?\s*%|[%‰％]|°[CF]|℃|"
    r"(?:[fpnuμµmkMGT]?)(?:Pa|Hz|mol|Da|J|W|V|A|F|H|N|S|Bq|Gy|Sv|"
    r"eV|K|g|L|l|m|s|M)|bar|rpm|ppm|ppb|h|min|mmHg|dB|Å|Ω)"
    r"(?:\^?[−-]?\d+|[⁰¹²³⁴⁵⁶⁷⁸⁹⁻]+)?"
)
_QUANTITY = re.compile(
    r"(?:(?:[<>]=?|[≈~≤≥=±])\s*|(?<![A-Za-z0-9_.]))[+−-]?" + _NUMBER +
    r"(?:[eE][+−-]?\d+|\s*[×x]\s*10(?:\^?[+−-]?\d+|[⁰¹²³⁴⁵⁶⁷⁸⁹⁻]+))?"
    r"(?:\s*(?:[–−-]|±)\s*[+−-]?" + _NUMBER + r")?"
    r"(?:\s*" + _UNIT + r"(?:\s*[/·]\s*" + _UNIT + r")*(?![A-Za-z]))?"
)
INVARIANT_PATTERNS: List[re.Pattern[str]] = [
    re.compile(r"\$\$[^$]+\$\$|(?<!\\)\$[^$\n]+(?<!\\)\$"),
    re.compile(r"\\\(.+?\\\)|\\\[.+?\\\]", re.DOTALL),
    re.compile(r"\\(?:[Cc]ite\w*|parencite|textcite|autocite|[cC]ref|eqref|autoref|pageref|ref|label)\*?(?:\s*\[[^\]]*\]){0,2}\s*\{[^}]+\}"),
    re.compile(r"\[@[^\]]+\]|[\[【]\s*\d+(?:\s*[-–—,，;；]\s*\d+)*\s*[\]】]"),
    re.compile(r"\((?:[A-Z][\w’'-]+(?:[, .&;\w’'-]*?)\s*,?\s*(?:19|20)\d{2}[a-z]?)(?:\s*;\s*[A-Z][^()\n]*?\d{4}[a-z]?)*\)"),
    re.compile(r"(?i:\b(?:Figs?\.|Figures?|Tables?|Tabs?\.|Eqs?\.|Equations?|Sections?|Appendix))\s*(?:\([A-Z]?\d+(?:\.\d+)*[a-zA-Z]?\)|[A-Z]?\d+(?:\.\d+)*[a-zA-Z]?)"),
    re.compile(r"(?:图|表|式)\s*[A-Z]?\d+(?:\.\d+)*[a-zA-Z]?"),
    re.compile(r"https?://[^\s<>()\]]*[^\s<>()\].,;:]|10\.\d{4,9}/[-._;()/:A-Za-z0-9]*[A-Za-z0-9]", re.I),
    re.compile(r"(?<![A-Za-z0-9])(?=[A-Za-z0-9₀-₉-]*[0-9₀-₉])(?:[A-Z][a-z]?[0-9₀-₉]*-?){2,}(?![A-Za-z0-9])"),
    _QUANTITY,
]

_CROSSREF_RE = re.compile(
    r"^(?:figs?\.|figures?|tables?|tabs?\.|eqs?\.|equations?|sections?|appendix|图|表|式)\s*",
    re.I,
)
_NUMERIC_HEAD_RE = re.compile(r"^[<>≤≥≈~±=+−.\d-]")


def fold_text(text: str) -> str:
    """Apply NFKC normalization and dash/minus folding over the full string prior to tokenization."""
    return unicodedata.normalize("NFKC", text).translate(_DASH_FOLD)


def extract_numeric_tokens(text: str) -> Counter:
    """Extract numeric tokens after fold-before-split normalization (distinguishing ranges from signed negatives)."""
    folded = _CODE_SPAN_RE.sub(" ", _COMMENT_RE.sub(" ", fold_text(text)))
    return Counter(m.group(0) for m in FOLDED_NUMBER_RE.finditer(folded))


def extract_citation_tokens(text: str) -> Counter:
    """Extract bracketed, parenthetical, and narrative author-year citation tokens in O(n) time."""
    folded = _COMMENT_RE.sub(" ", fold_text(text))
    tokens: Counter = Counter()
    for m in BRACKET_CITE_RE.finditer(folded):
        tokens[re.sub(r"\s+", " ", m.group(0))] += 1
    for m in _PAREN_YEAR_RE.finditer(folded):
        inner = m.group(0)
        is_bare_year = bool(re.fullmatch(r"[(（]\s*(?:18|19|20)\d{2}[a-z]?\s*[)）]", inner))
        if is_bare_year:
            prefix = folded[max(0, m.start() - 80):m.start()]
            lead = _LEADING_NARRATIVE_RE.search(prefix)
            if lead:
                phrase = re.sub(r"\s+", " ", f"{lead.group(1).strip()} {inner.strip()}")
                tokens[phrase] += 1
        elif re.search(r"[A-Z\u4e00-\u9fff]", inner):
            tokens[re.sub(r"\s+", " ", inner.strip())] += 1
    return tokens


def write_text_lf(path: Path, text: str) -> None:
    """Atomically write UTF-8 text with LF newlines."""
    path.parent.mkdir(parents=True, exist_ok=True)
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp_", suffix=path.suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(norm)
        os.replace(tmp_name, str(path))
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def write_json_atomic(path: Path, data: Any) -> None:
    """Atomically write pretty JSON with LF newlines."""
    write_text_lf(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def load_style_profiles(path: Optional[Path] = None) -> Dict[str, Any]:
    p = path or (SKILL_DIR / "schemas" / "style_profiles.yaml")
    if p.exists():
        raw = p.read_text(encoding="utf-8")
        try:
            import yaml  # type: ignore

            data = yaml.safe_load(raw)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {
        "banned_colloquial_or_hype_en": [
            "a lot of", "lots of", "kind of", "sort of", "pretty good",
            "very obvious", "very clear", "more and more", "in a word",
            "needless to say", "epoch-making", "revolutionary breakthrough",
            "earth-shattering", "undoubtedly proves", "totally solves",
        ],
        "banned_colloquial_or_hype_zh": [
            "众所周知", "毋庸置疑", "不言而喻", "显而易见",
            "国际领先", "划时代突破", "彻底解决", "非常完美",
        ],
        "hedging_tiers": {
            "tentative": [
                "may", "might", "could", "suggest", "suggests", "suggested",
                "indicate", "indicates", "likely", "appear to", "plausible",
                "tend to", "可能", "或许", "提示", "倾向于", "初步表明",
            ],
            "moderate": [
                "show", "shows", "showed", "demonstrate", "demonstrates",
                "support", "supports", "consistent with", "observed",
                "表明", "显示", "支持", "观测到",
            ],
            "strong_absolute": [
                "prove", "proves", "proved", "definitely", "undoubtedly",
                "always", "certainly", "must be", "证明", "毫无疑问", "必然", "绝对",
            ],
        },
        "relation_markers": {
            "correlational": [
                "correlated with", "associated with", "coincided with",
                "accompanied by", "相关", "呈正相关", "呈负相关", "伴随",
            ],
            "causal": [
                "caused", "causes", "lead to", "leads to", "led to",
                "result in", "results in", "resulted in", "drive", "drives",
                "induce", "induces", "attributable to", "导致", "引起", "诱发", "归因于",
            ],
        },
    }


def extract_protected_tokens(text: str) -> List[str]:
    """Extract non-overlapping protected spans (equations, citations, cross-refs, numbers+units)."""
    occupied: List[tuple[int, int]] = []
    spans: List[tuple[int, str]] = []

    def _overlaps(s: int, e: int) -> bool:
        return any(not (e <= os_ or s >= oe_) for os_, oe_ in occupied)

    for pat in INVARIANT_PATTERNS:
        for m in pat.finditer(text):
            s, e = m.start(), m.end()
            if not _overlaps(s, e):
                occupied.append((s, e))
                spans.append((s, m.group(0)))
    spans.sort(key=lambda x: x[0])
    return [tok for _, tok in spans]


def normalize_quantity(token: str) -> str:
    """Normalize typography-only differences in numbers, signs, and units."""
    s = unicodedata.normalize("NFKC", token.strip())
    s = s.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    s = s.replace("\u00b5", "\u03bc").replace("℃", "°C").replace("％", "%")
    s = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", s)
    s = re.sub(r"\s+", "", s)
    return s


def fact_key(token: str) -> str:
    """Canonical comparison key for protected tokens (quantities, citations, cross-refs, formulas)."""
    t = token.strip()
    if _NUMERIC_HEAD_RE.match(t):
        return normalize_quantity(t)
    if _CROSSREF_RE.match(t):
        norm = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", t)).strip()
        norm = re.sub(r"^(?:Figs?\.|Figures?)", "Fig.", norm, flags=re.I)
        norm = re.sub(r"^(?:Tabs?\.|Tables?)", "Table", norm, flags=re.I)
        norm = re.sub(r"^(?:Eqs?\.|Equations?)", "Eq.", norm, flags=re.I)
        norm = re.sub(r"^Sections?", "Section", norm, flags=re.I)
        return norm
    return unicodedata.normalize("NFKC", t)


def is_numeric_token(token: str) -> bool:
    """Return True if protected token represents a quantitative value rather than a citation/cross-ref."""
    t = token.strip()
    if t.startswith(("[", "(", "\\", "http://", "https://", "10.")):
        return False
    if _CROSSREF_RE.match(t):
        return False
    return bool(re.search(r"\d", t) and _NUMERIC_HEAD_RE.match(t))


def classify_hedge_tier(text: str, profiles: Dict[str, Any]) -> str:
    tiers = profiles.get("hedging_tiers", {})
    low = text.lower()
    for tier_name in ("tentative", "strong_absolute", "moderate"):
        for kw in tiers.get(tier_name, []):
            if any("\u4e00" <= c <= "\u9fff" for c in kw):
                if kw in text:
                    return tier_name
            elif re.search(rf"(?<![A-Za-z]){re.escape(kw)}(?![A-Za-z])", low):
                return tier_name
    return "neutral"


def classify_relation_type(text: str, profiles: Dict[str, Any]) -> str:
    rels = profiles.get("relation_markers", {})
    low = text.lower()
    for kw in rels.get("correlational", []):
        if kw in low or kw in text:
            return "correlational"
    for kw in rels.get("causal", []):
        if kw in low or kw in text:
            return "causal"
    return "none"


def has_negation_or_scope(text: str) -> List[str]:
    found: List[str] = []
    for pat in (r"\bnot\b", r"\bnever\b", r"\bno\s+", r"\bwithout\b", r"\bunable to\b", r"\bfailed to\b", r"\bonly\b"):
        if re.search(pat, text, re.IGNORECASE):
            found.append(pat)
    for zh in ("不", "未", "无", "没有", "非", "不能", "无法", "仅", "只"):
        if zh in text:
            found.append(zh)
    return found


def edit_similarity(a: str, b: str) -> float:
    return round(SequenceMatcher(None, a.strip(), b.strip()).ratio(), 4)
