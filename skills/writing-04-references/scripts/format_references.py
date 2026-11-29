#!/usr/bin/env python3
"""Format canonical bibliographic records into 11 academic styles (GB/T 7714, APA 7, IEEE, Nature, Vancouver, ACS, Chicago, Harvard, Footnote, BibTeX, RIS)."""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from io_utils import CJK_RE, normalize_doi, write_text_lf

SUPPORTED_STYLES = (
    "gbt7714",
    "gbt7714_ay",
    "apa7",
    "apa7-markdown",
    "ieee",
    "nature",
    "vancouver",
    "acs",
    "chicago",
    "harvard",
    "footnote",
    "bibtex",
    "ris",
)

GBT_TYPE_CODES = {
    "article": "J",
    "journal": "J",
    "inproceedings": "C",
    "conference": "C",
    "incollection": "M",
    "inbook": "M",
    "book": "M",
    "monograph": "M",
    "thesis": "D",
    "phdthesis": "D",
    "mastersthesis": "D",
    "dissertation": "D",
    "report": "R",
    "techreport": "R",
    "standard": "S",
    "patent": "P",
    "dataset": "DS",
    "webpage": "EB/OL",
    "online": "EB/OL",
    "preprint": "EB/OL",
    "electronic": "EB/OL",
    "misc": "Z",
}


def style_id(value: Any) -> str | None:
    """Resolve English/Chinese style labels and aliases to canonical style IDs."""
    raw = str(value or "gbt7714").strip()
    low = raw.lower()
    if any(k in low for k in ("author-year", "author_year", "author-date", "author_date")) or any(
        k in raw for k in ("著者—出版年", "著者-出版年", "著者出版年", "著者年")
    ):
        if "gb" in low or "7714" in low or "国标" in raw:
            return "gbt7714_ay"
        if "chicago" in low or "芝加哥" in raw:
            return "chicago"
        if "harvard" in low or "哈佛" in raw:
            return "harvard"
        if "apa" in low:
            return "apa7"
        return "gbt7714_ay"
    norm = re.sub(r"[\s./_–—−-]+", "", low)
    if norm in {"apa", "apa7", "apa7th", "apa7thedition", "apa第7版"}:
        return "apa7"
    if norm in {"apa7markdown"}:
        return "apa7-markdown"
    if norm in {"gbt7714", "gbt77142015", "gbt7714numeric", "顺序编码制", "国标", "国标顺序编码制"}:
        return "gbt7714"
    if norm in {"gbt7714ay", "gbt7714authoryear"}:
        return "gbt7714_ay"
    if norm in {"ieee"}:
        return "ieee"
    if norm in {"nature", "自然"}:
        return "nature"
    if norm in {"vancouver", "温哥华"}:
        return "vancouver"
    if norm in {"acs", "americanchemicalsociety"}:
        return "acs"
    if norm in {"chicago", "chicagonotes", "芝加哥"}:
        return "chicago"
    if norm in {"harvard", "哈佛"}:
        return "harvard"
    if norm in {"footnote", "footnotes", "脚注"}:
        return "footnote"
    if norm in {"bibtex", "bib"}:
        return "bibtex"
    if norm in {"ris"}:
        return "ris"
    return None


def is_author_year_style(style: str) -> bool:
    return style in {"apa7", "apa7-markdown", "gbt7714_ay", "chicago", "harvard"}


def _organization(name: str) -> bool:
    return bool(
        re.search(
            r"\b(?:organization|organisation|association|institute|university|consortium|committee|"
            r"collaboration|agency|society|group|team|council|department|laboratory|network)\b",
            name,
            re.I,
        )
    )


def _western_name(author: str) -> tuple[str, str]:
    s = author.strip()
    if "," in s:
        surname, given = s.split(",", 1)
        return surname.strip(), given.strip()
    words = s.split()
    if not words:
        return "", ""
    start = len(words) - 1
    while start > 0 and words[start - 1] in ("al", "de", "du", "del", "der", "di", "la", "van", "von"):
        start -= 1
    return " ".join(words[start:]), " ".join(words[:start])


def _initials(given: str) -> List[str]:
    return [part[0].upper() for part in re.findall(r"[^\W\d_]+", given) if part]


def _format_authors_gbt(authors: List[str], lang: str) -> str:
    if not authors:
        return "[佚名]" if lang == "zh" else "[Anon.]"
    etal = "等" if (lang == "zh" or any(CJK_RE.search(a) for a in authors)) else "et al"
    shown = []
    for author in authors[:3]:
        if CJK_RE.search(author) or _organization(author):
            shown.append(author)
        else:
            surname, given = _western_name(author)
            shown.append(" ".join(filter(None, [surname.upper(), " ".join(_initials(given))])))
    joined = ", ".join(shown)
    return f"{joined}, {etal}" if len(authors) > 3 else joined


def apa_author_family(author: str) -> str:
    """Use the full group name or a personal surname, including lowercase particles."""
    if _organization(author) or CJK_RE.search(author):
        return author.strip()
    return _western_name(author)[0]


def _surname_first_apa(author: str) -> str:
    if CJK_RE.search(author) or _organization(author):
        return author.strip()
    surname, given = _western_name(author)
    initials = " ".join(
        "-".join(" ".join(letter + "." for letter in _initials(segment)) for segment in re.split(r"[-‐‑]", word))
        for word in given.split()
    )
    return f"{surname}, {initials}" if initials else surname


def _format_authors_apa(authors: List[str]) -> str:
    if not authors:
        return "Anonymous"
    formatted = [_surname_first_apa(a) for a in authors]
    if len(formatted) > 20:
        return ", ".join(formatted[:19]) + ", … " + formatted[-1]
    if len(formatted) == 1:
        return formatted[0]
    return ", ".join(formatted[:-1]) + ", & " + formatted[-1]


def _clean_pages(pages: Any, dash: str = "-") -> str:
    text = str(pages or "").strip()
    return re.sub(r"(?<=\w)\s*[-–—]{1,}\s*(?=\w)", dash, text)


def _gbt_body(rec: Dict[str, Any], *, ay_mode: bool = False, year_label: str = "") -> str:
    lang = rec.get("language", "en")
    authors = _format_authors_gbt(rec.get("authors", []), lang)
    title = (rec.get("title") or "[Untitled]").rstrip(".")
    etype = rec.get("entry_type", "article").lower()
    tcode = GBT_TYPE_CODES.get(etype, "Z")
    venue = rec.get("venue") or (f"arXiv:{rec['arxiv_id']}" if rec.get("arxiv_id") else "[Source Unknown]")
    yr = year_label or str(rec.get("year") or "s.a.")
    pages = _clean_pages(rec.get("pages"), "-")

    prefix = f"{authors}, {yr}. {title}[{tcode}]." if ay_mode else f"{authors}. {title}[{tcode}]."
    if tcode == "EB/OL":
        ref_url = rec.get("url") or (f"https://arxiv.org/abs/{rec['arxiv_id']}" if rec.get("arxiv_id") else "")
        acc = f"[{rec['access_date']}]" if rec.get("access_date") else ""
        yr_part = f"({yr}){acc}" if acc else yr
        body = f"{prefix} {venue}, {yr_part}." if not ay_mode else f"{prefix} {venue}{acc}."
        if ref_url:
            body += f" {ref_url}."
        if rec.get("doi"):
            body += f" DOI:{rec['doi']}."
        return body

    if tcode in ("M", "D", "R", "S") and not rec.get("volume"):
        pub = rec.get("publisher") or venue
        addr = rec.get("address")
        pub_block = f"{addr}: {pub}" if addr and pub else pub
        tail = f"{pub_block}, {yr}" if not ay_mode else f"{pub_block}"
        if pages:
            tail += f": {pages}"
        out = f"{prefix} {tail}."
    else:
        tail = yr if not ay_mode else ""
        if rec.get("volume"):
            tail += (", " if tail else "") + f"{rec['volume']}"
            if rec.get("issue"):
                tail += f"({rec['issue']})"
        elif rec.get("issue"):
            tail += f"({rec['issue']})"
        if pages:
            tail += f": {pages}"
        out = f"{prefix} {venue}" + (f", {tail}" if tail else "") + "."
    if rec.get("doi"):
        out += f" DOI:{rec['doi']}."
    elif rec.get("url"):
        out += f" {rec['url']}."
    return out


def format_single_gbt7714(rec: Dict[str, Any], index: int) -> str:
    return f"[{index}] {_gbt_body(rec)}"


def _apa_order(rec: Dict[str, Any]) -> tuple:
    names = tuple(_surname_first_apa(a).casefold() for a in rec.get("authors", []))
    title = re.sub(r"^(the|an|a)\s+", "", str(rec.get("title") or "").casefold())
    return names or (title,), str(rec.get("year") or ""), title


def apa_year_labels(records: List[Dict[str, Any]]) -> Dict[str, str]:
    """Return consistent year suffixes for identical author lists and publication year."""
    labels = {r["cite_key"]: str(r.get("year") or "n.d.") for r in records}
    groups = defaultdict(list)
    for rec in sorted(records, key=_apa_order):
        groups[_apa_order(rec)[:2]].append(rec["cite_key"])
    for keys in groups.values():
        if len(keys) < 2:
            continue
        for index, key in enumerate(keys, 1):
            suffix = ""
            while index:
                index, remainder = divmod(index - 1, 26)
                suffix = chr(97 + remainder) + suffix
            labels[key] += ("-" if labels[key] == "n.d." else "") + suffix
    return labels


def apa_segments(rec: Dict[str, Any], year_label: str = "") -> list[tuple[str, str]]:
    """Produce editable typography and plain text from the same APA reference elements."""
    authors = rec.get("authors") or []
    year = year_label or str(rec.get("year") or "n.d.")
    title = str(rec.get("title") or "Untitled").strip().rstrip(".")
    kind = str(rec.get("entry_type") or "article").lower()
    standalone = kind in {
        "book", "ebook", "monograph", "dataset", "report", "techreport", "standard",
        "preprint", "thesis", "dissertation", "phdthesis", "mastersthesis", "online", "webpage",
    }
    pieces = [("plain", _format_authors_apa(authors) + f" ({year}). ")] if authors else []
    pieces.append(("italic" if standalone else "plain", title))
    details = []
    if kind in {"book", "ebook", "monograph"} and rec.get("edition"):
        edition = str(rec["edition"])
        if edition.isdigit():
            number = int(edition)
            suffix = "th" if 11 <= number % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
            edition = f"{number}{suffix} ed."
        details.append(f" ({edition})")
    if kind in {"report", "techreport"} and rec.get("report_number"):
        details.append(f" (Report No. {rec['report_number']})")
    descriptor = {
        "dataset": "Data set",
        "preprint": "Preprint",
        "phdthesis": "Doctoral dissertation",
        "mastersthesis": "Master’s thesis",
    }.get(kind)
    if descriptor:
        details.append(f" [{descriptor}]")
    end = "" if not details and title.endswith(("?", "!", "。", "？", "！", "…")) else "."
    pieces.append(("plain", "".join(details) + end + (f" ({year})." if not authors else "")))
    venue = str(rec.get("venue") or "").strip()
    pages = re.sub(r"(?<=[\w])\s*[-–—]+\s*(?=[\w])", "–", str(rec.get("pages") or ""))
    if standalone:
        source = str(rec.get("publisher") or venue or ("arXiv" if rec.get("arxiv_id") else "")).strip()
        if source and not (len(authors) == 1 and source.casefold() == authors[0].strip().casefold()):
            pieces.append(("plain", " " + source.rstrip(".") + "."))
    elif kind in {"inbook", "incollection", "chapter"} and venue:
        pieces.extend([("plain", " In "), ("italic", venue)])
        pieces.append(("plain", (f" (pp. {pages})" if pages else "") + "."))
        if rec.get("publisher") and rec["publisher"] != venue:
            pieces.append(("plain", f" {rec['publisher']}."))
    elif venue:
        pieces.extend([("plain", " "), ("italic", venue)])
        if rec.get("volume"):
            pieces.extend([("plain", ", "), ("italic", str(rec["volume"]))])
        if rec.get("issue"):
            pieces.append(("plain", ("(" if rec.get("volume") else " (") + str(rec["issue"]) + ")"))
        location = f"Article {rec['article_number']}" if rec.get("article_number") else pages
        pieces.append(("plain", (", " + location if location else "") + "."))
    doi = normalize_doi(rec.get("doi"))
    raw_url = str(rec.get("url") or "").strip()
    if raw_url and "dx.doi.org/" in raw_url.lower() and doi:
        url = "https://doi.org/" + doi
    else:
        url = "https://doi.org/" + doi if doi else raw_url.rstrip(".")
    if url:
        pieces.extend([("plain", " "), ("link", str(url).rstrip("."))])
    return pieces


def format_single_apa7(rec: Dict[str, Any], year_label: str = "") -> str:
    return "".join(text for _, text in apa_segments(rec, year_label))


def apa_entries(records: list[dict]) -> list[tuple[dict, list]]:
    labels = apa_year_labels(records)
    return [(record, apa_segments(record, labels[record["cite_key"]])) for record in sorted(records, key=_apa_order)]


def _markdown_apa(parts: list[tuple[str, str]]) -> str:
    def escape(text: str) -> str:
        return re.sub(r"([\\*`_\[\]<>])", r"\\\1", text)

    return "".join(
        f"*{escape(text)}*" if role == "italic"
        else f"<{text}>" if role == "link" and re.fullmatch(r"https?://[^\s<>]+", text)
        else escape(text)
        for role, text in parts
    )


def format_single_ieee(rec: Dict[str, Any], index: int) -> str:
    authors = rec.get("authors", [])
    names = []
    for author in authors:
        surname, given = _western_name(author)
        initials = " ".join(f"{c}." for c in _initials(given))
        names.append(author if CJK_RE.search(author) or _organization(author) else f"{initials} {surname}".strip())
    if len(names) > 6:
        auth_str = names[0] + " et al."
    elif len(names) > 2:
        auth_str = ", ".join(names[:-1]) + ", and " + names[-1]
    else:
        auth_str = " and ".join(names) or "Anon."
    title = (rec.get("title") or "Untitled").rstrip(".")
    venue = rec.get("venue") or ""
    segs = [venue] if venue else []
    if rec.get("volume"):
        segs.append(f"vol. {rec['volume']}")
    if rec.get("issue"):
        segs.append(f"no. {rec['issue']}")
    if rec.get("pages"):
        segs.append(f"pp. {_clean_pages(rec['pages'], '-')}")
    if rec.get("year"):
        segs.append(str(rec["year"]))
    out = f'[{index}] {auth_str}, “{title},” ' + ", ".join(segs) + "." if segs else f'[{index}] {auth_str}, “{title}.”'
    if rec.get("doi"):
        out += f" doi: {rec['doi']}."
    elif rec.get("url"):
        out += f" [Online]. Available: {rec['url']}"
    return out


def format_single_nature(rec: Dict[str, Any], index: int) -> str:
    authors = rec.get("authors", [])
    formatted = [_surname_first_apa(a) for a in authors]
    if not formatted:
        auth_str = "Anonymous"
    elif len(formatted) > 5:
        auth_str = f"{formatted[0]} et al."
    elif len(formatted) == 1:
        auth_str = formatted[0]
    else:
        auth_str = ", ".join(formatted[:-1]) + " & " + formatted[-1]
    title = (rec.get("title") or "Untitled").rstrip(".")
    venue = rec.get("venue") or (f"arXiv:{rec['arxiv_id']}" if rec.get("arxiv_id") else "")
    loc = ""
    if rec.get("volume"):
        loc += f" {rec['volume']}"
    if rec.get("pages"):
        loc += f", {_clean_pages(rec['pages'], '-')}"
    yr = f" ({rec['year']})" if rec.get("year") else ""
    out = f"{index}. {auth_str} {title}. {venue}{loc}{yr}."
    if rec.get("doi"):
        out += f" https://doi.org/{rec['doi']}"
    return re.sub(r"\s+", " ", out).strip()


def format_single_vancouver(rec: Dict[str, Any], index: int) -> str:
    authors = rec.get("authors", [])
    names = []
    for a in authors[:6]:
        if CJK_RE.search(a) or _organization(a):
            names.append(a)
        else:
            s, g = _western_name(a)
            names.append(f"{s} {''.join(_initials(g))}".strip())
    auth_str = (", ".join(names) + (", et al" if len(authors) > 6 else "")) if names else "Anonymous"
    title = (rec.get("title") or "Untitled").rstrip(".")
    venue = rec.get("venue") or (f"arXiv:{rec['arxiv_id']}" if rec.get("arxiv_id") else "")
    tail = str(rec.get("year") or "")
    if rec.get("volume"):
        tail += f";{rec['volume']}"
        if rec.get("issue"):
            tail += f"({rec['issue']})"
    if rec.get("pages"):
        tail += f":{_clean_pages(rec['pages'], '-')}"
    out = f"{index}. {auth_str}. {title}. {venue}. {tail}.".replace(" . ", ". ")
    if rec.get("doi"):
        out += f" doi:{rec['doi']}."
    return out.strip()


def format_single_acs(rec: Dict[str, Any], index: int) -> str:
    authors = rec.get("authors", [])
    formatted = [_surname_first_apa(a) for a in authors]
    auth_str = "; ".join(formatted[:10]) + ("; et al." if len(formatted) > 10 else "") if formatted else "Anonymous"
    title = (rec.get("title") or "Untitled").rstrip(".")
    venue = rec.get("venue") or ""
    parts = [venue] if venue else []
    if rec.get("year"):
        parts.append(str(rec["year"]))
    vol_iss = ""
    if rec.get("volume"):
        vol_iss += str(rec["volume"])
    if rec.get("issue"):
        vol_iss += f" ({rec['issue']})"
    if vol_iss:
        parts.append(vol_iss.strip())
    if rec.get("pages"):
        parts.append(_clean_pages(rec["pages"], "-"))
    out = f"({index}) {auth_str} {title}. {', '.join(parts)}."
    if rec.get("doi"):
        out += f" DOI: {rec['doi']}."
    return re.sub(r"\s+", " ", out).strip()


def _format_authors_chicago(authors: List[str]) -> str:
    if not authors:
        return "Anonymous"
    if len(authors) == 1:
        return _surname_first_apa(authors[0]) if not CJK_RE.search(authors[0]) else authors[0]
    first = _surname_first_apa(authors[0]) if not CJK_RE.search(authors[0]) else authors[0]
    rest = [a if CJK_RE.search(a) or _organization(a) else " ".join(reversed(_western_name(a))).strip() for a in authors[1:10]]
    if len(authors) > 10:
        return f"{first}, {', '.join(rest[:6])}, et al."
    return f"{first}, {', '.join(rest[:-1])}, and {rest[-1]}" if len(rest) > 1 else f"{first}, and {rest[0]}"


def format_single_chicago(rec: Dict[str, Any], year_label: str = "") -> str:
    auth = _format_authors_chicago(rec.get("authors", [])).rstrip(".")
    yr = year_label or str(rec.get("year") or "n.d.")
    title = (rec.get("title") or "Untitled").rstrip(".")
    venue = rec.get("venue") or rec.get("publisher") or ""
    loc = ""
    if rec.get("volume"):
        loc += f" {rec['volume']}"
        if rec.get("issue"):
            loc += f" ({rec['issue']})"
    if rec.get("pages"):
        loc += f": {_clean_pages(rec['pages'], '–')}"
    out = f'{auth}. {yr}. "{title}." {venue}{loc}.'
    if rec.get("doi"):
        out += f" https://doi.org/{rec['doi']}."
    elif rec.get("url"):
        out += f" {rec['url']}."
    return re.sub(r"\s+", " ", out).strip()


def format_single_harvard(rec: Dict[str, Any], year_label: str = "") -> str:
    auth = _format_authors_apa(rec.get("authors", []))
    yr = year_label or str(rec.get("year") or "n.d.")
    title = (rec.get("title") or "Untitled").rstrip(".")
    venue = rec.get("venue") or rec.get("publisher") or ""
    parts = [venue] if venue else []
    if rec.get("volume"):
        v = str(rec["volume"])
        if rec.get("issue"):
            v += f"({rec['issue']})"
        parts.append(v)
    if rec.get("pages"):
        parts.append(f"pp. {_clean_pages(rec['pages'], '-')}")
    out = f"{auth} ({yr}) '{title}', {', '.join(parts)}."
    if rec.get("doi"):
        out += f" doi:{rec['doi']}."
    return re.sub(r"\s+", " ", out).strip()


def format_single_footnote(rec: Dict[str, Any], index: int) -> str:
    authors = rec.get("authors", [])
    names = [a if CJK_RE.search(a) or _organization(a) else " ".join(reversed(_western_name(a))).strip() for a in authors]
    auth = (", ".join(names[:-1]) + f", and {names[-1]}") if len(names) > 1 else (names[0] if names else "Anonymous")
    title = (rec.get("title") or "Untitled").rstrip(".")
    venue = rec.get("venue") or rec.get("publisher") or ""
    vol = f" {rec['volume']}" if rec.get("volume") else ""
    iss = f", no. {rec['issue']}" if rec.get("issue") else ""
    yr = f" ({rec['year']})" if rec.get("year") else ""
    pg = f": {_clean_pages(rec['pages'], '–')}" if rec.get("pages") else ""
    out = f'[{index}] {auth}, "{title}," {venue}{vol}{iss}{yr}{pg}.'
    if rec.get("doi"):
        out += f" https://doi.org/{rec['doi']}."
    return re.sub(r"\s+", " ", out).strip()


def format_single_bibtex(rec: Dict[str, Any]) -> str:
    etype = rec.get("entry_type", "article")
    if etype == "preprint":
        etype = "misc"
    fields: List[str] = []
    if rec.get("authors"):
        fields.append(f"  author = {{{' and '.join(rec['authors'])}}}")
    if rec.get("title"):
        fields.append(f"  title = {{{rec['title']}}}")
    if rec.get("venue"):
        vkey = {
            "inproceedings": "booktitle",
            "conference": "booktitle",
            "book": "publisher",
            "phdthesis": "school",
            "mastersthesis": "school",
            "techreport": "institution",
        }.get(etype, "journal")
        fields.append(f"  {vkey} = {{{rec['venue']}}}")
    if rec.get("editors"):
        fields.append(f"  editor = {{{' and '.join(rec['editors'])}}}")
    if rec.get("publisher") and etype != "book":
        fields.append(f"  publisher = {{{rec['publisher']}}}")
    if rec.get("address"):
        fields.append(f"  address = {{{rec['address']}}}")
    if rec.get("edition"):
        fields.append(f"  edition = {{{rec['edition']}}}")
    if rec.get("year"):
        fields.append(f"  year = {{{rec['year']}}}")
    if rec.get("volume"):
        fields.append(f"  volume = {{{rec['volume']}}}")
    if rec.get("issue"):
        fields.append(f"  number = {{{rec['issue']}}}")
    if rec.get("pages"):
        fields.append(f"  pages = {{{rec['pages']}}}")
    if rec.get("doi"):
        fields.append(f"  doi = {{{rec['doi']}}}")
    if rec.get("arxiv_id"):
        fields.append(f"  eprint = {{{rec['arxiv_id']}}}")
    if rec.get("url"):
        fields.append(f"  url = {{{rec['url']}}}")
    if rec.get("note"):
        fields.append(f"  note = {{{rec['note']}}}")
    return f"@{etype}{{{rec['cite_key']},\n" + ",\n".join(fields) + "\n}"


def format_single_ris(rec: Dict[str, Any]) -> str:
    kind = {
        "article": "JOUR",
        "journal": "JOUR",
        "book": "BOOK",
        "inproceedings": "CPAPER",
        "conference": "CPAPER",
        "thesis": "THES",
        "dataset": "DATA",
        "report": "RPRT",
    }.get(rec.get("entry_type"), "GEN")
    rows = [f"TY  - {kind}", f"ID  - {rec['cite_key']}"]
    rows += ["AU  - " + name for name in rec.get("authors", [])]
    for field, tag in (
        ("title", "TI"), ("venue", "T2"), ("publisher", "PB"), ("year", "PY"),
        ("volume", "VL"), ("issue", "IS"), ("doi", "DO"), ("url", "UR"), ("abstract", "AB"),
    ):
        if rec.get(field):
            rows.append(f"{tag}  - {rec[field]}")
    if rec.get("pages"):
        parts = re.split(r"\s*[-–—]+\s*", str(rec["pages"]), maxsplit=1)
        rows.append("SP  - " + parts[0])
        if len(parts) > 1:
            rows.append("EP  - " + parts[1])
    rows.extend("KW  - " + word for word in rec.get("keywords", []))
    return "\n".join(rows + ["ER  -"])


def format_library(records: List[Dict[str, Any]], style: str = "gbt7714") -> str:
    """Format an ordered list of canonical records in the requested style."""
    st = style.lower()
    if st in ("apa7", "apa7-markdown"):
        entries = apa_entries(records)
        if st == "apa7-markdown":
            return "\n\n".join(_markdown_apa(parts) for _, parts in entries) + "\n"
        return "\n".join("".join(text for _, text in parts) for _, parts in entries) + "\n"
    if st == "gbt7714_ay":
        labels = apa_year_labels(records)
        return "\n".join(_gbt_body(r, ay_mode=True, year_label=labels[r["cite_key"]]) for r in sorted(records, key=_apa_order)) + "\n"
    if st == "chicago":
        labels = apa_year_labels(records)
        return "\n".join(format_single_chicago(r, labels[r["cite_key"]]) for r in sorted(records, key=_apa_order)) + "\n"
    if st == "harvard":
        labels = apa_year_labels(records)
        return "\n".join(format_single_harvard(r, labels[r["cite_key"]]) for r in sorted(records, key=_apa_order)) + "\n"
    if st == "ieee":
        return "\n".join(format_single_ieee(r, i) for i, r in enumerate(records, start=1)) + "\n"
    if st == "nature":
        return "\n".join(format_single_nature(r, i) for i, r in enumerate(records, start=1)) + "\n"
    if st == "vancouver":
        return "\n".join(format_single_vancouver(r, i) for i, r in enumerate(records, start=1)) + "\n"
    if st == "acs":
        return "\n".join(format_single_acs(r, i) for i, r in enumerate(records, start=1)) + "\n"
    if st == "footnote":
        return "\n".join(format_single_footnote(r, i) for i, r in enumerate(records, start=1)) + "\n"
    if st == "bibtex":
        return "\n\n".join(format_single_bibtex(r) for r in records) + "\n"
    if st == "ris":
        return "\n\n".join(format_single_ris(r) for r in records) + "\n"
    return "\n".join(format_single_gbt7714(r, i) for i, r in enumerate(records, start=1)) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Format canonical_library.json into target citation style.")
    parser.add_argument("--lib", required=True, help="Path to canonical_library.json")
    parser.add_argument("--style", choices=SUPPORTED_STYLES, default="gbt7714")
    parser.add_argument("--out", required=True, help="Output formatted bibliography file")
    args = parser.parse_args()

    lib = json.loads(Path(args.lib).read_text(encoding="utf-8"))
    rendered = format_library(lib.get("records", []), style=args.style)
    write_text_lf(Path(args.out), rendered)
    print(json.dumps({"style": args.style, "record_count": len(lib.get("records", [])), "out": str(args.out)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
