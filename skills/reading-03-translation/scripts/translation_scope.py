"""Identify explicit translation targets in case instructions and match them to source IDs."""
from pathlib import Path
import re
import unicodedata


def read_task_text(input_path, case_path=None):
    root = Path(input_path)
    root = root if root.is_dir() else root.parent
    paths = [root / "task.md"]
    if case_path:
        paths.append(Path(case_path).parent / "task.md")
    return next((p.read_text(encoding="utf-8-sig") for p in paths if p.is_file()), "")


def normal(value):
    return " ".join(unicodedata.normalize("NFKC", str(value)).casefold().split())


def _section_names(path):
    value = normal(path)
    number = re.match(r"^(\d+(?:\.\d+)*)(?:\s*[.:)]\s*|\s+|$)(.*)", value)
    return {value, number[1], number[2]} if number else {value}


def _table_names(table):
    if table.get("label_is_printed") is False:
        return {normal(table["table_id"])}
    label = normal(table.get("label") or "")
    number = re.fullmatch(r"(?:table|tab\.?|表)\s*([a-z]?\d+(?:\.\d+)*)[.:]?", label)
    return {normal(table["table_id"]), label} | ({number[1]} if number else set())


def _table_members(table):
    ids = table.get("translation_ids", {})
    return {s for s in [ids.get("caption"), *ids.get("columns", []), *ids.get("notes", []),
                        *(sid for row in ids.get("rows", []) for sid in row)] if s}


_CN_DIGITS = dict(zip("一二三四五六七八九十", "123456789A"))
_NUM = r"(?:\d+(?:\.\d+)*|[一二三四五六七八九十]+)"
_EN_SECTION = r"(?:sections?|secs?\.?|§)\s*"
_FULL = re.compile(r"\b(?:full\s*[- ]?text|(?:whole|entire|complete|full)\s+(?:paper|document|article|manuscript))\b|全文|整篇|全篇", re.I)
_TARGETS = [
    ("pages", rf"(?:\b(?:pdf\s+)?pages?\s*|\bpp?\.\s*)({_NUM})(?:\s*[-–—~至到]\s*({_NUM})|\s+to\s+({_NUM}))?"),
    ("pages", rf"(?:pdf\s*)?第?\s*({_NUM})\s*(?:[-–—~至到]\s*(?:第\s*)?({_NUM}))?\s*页"),
    ("sections", rf"{_EN_SECTION}({_NUM})"),
    ("sections", rf"第\s*({_NUM})\s*[章节]"),
    ("tables", r"\b(?:tables?|tabs?\.?)\s*([a-z]?\d+(?:\.\d+)*)"),
    ("tables", r"表\s*([a-z]?\d+(?:\.\d+)*)"),
]


def _number(token):
    if token in _CN_DIGITS and token != "十":
        return _CN_DIGITS[token]
    if "十" in token:
        tens, ones = token.split("十", 1)
        if (not tens or tens in _CN_DIGITS) and (not ones or ones in _CN_DIGITS):
            return str(10 * int(_CN_DIGITS.get(tens, "1")) + int(_CN_DIGITS.get(ones, "0")))
    return token


def _table_qualifiers(obj, source_names):
    """Remove verified paper identity and an enumerated list of table components only."""
    if not re.search(r"\b(?:tables?|tabs?\.?)\s*[a-z]?\d|表\s*\d", obj):
        return obj
    if len(source_names) == 1:
        identifiers = next(iter(source_names.values()))
        def verified(match):
            name = normal(match["name"])
            if name in {"provided", "supplied", "attached", "source", "original"}:
                return " "
            return " " if any(re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", s) for s in identifiers) else match[0]
        obj = re.sub(r"\b(?:of|in|from)\s+(?:the\s+)?(?P<name>[\w'-]+(?:\s+[\w'-]+){0,6})\s+(?:paper|article|manuscript|document)\b", verified, obj)
        obj = re.sub(r"(?P<name>[a-z0-9][a-z0-9-]*)\s*(?:论文|文献)(?:中)?的", verified, obj)
    suffix = re.search(r"(?:[,，]\s*)?(?:\bincluding\b|包括|包含)\s*(.+)$", obj)
    if suffix:
        parts = re.sub(r"\b(?:(?:row|column)\s+(?:labels?|head(?:er|ing)s?)|captions?|titles?|columns?|rows?|"
                       r"headers?|headings?|labels?|footnotes?|notes?|units?|values?|cells?|numbers?|entries|its|their|and|the)\b"
                       r"|行标签|列标签|行名|列名|表头|表题|表注|数值|单元格|行列|以及|与|和|及|该表|其|的",
                       " ", suffix[1])
        if not re.search(r"\w", parts):
            obj = obj[:suffix.start()]
    return obj


def _clause_scope(text, headings, source_names):
    text = normal(text)
    if not text:
        return None
    if _FULL.search(text):
        return {} if not re.search(r"except|excluding|apart from|\bnot\b|除|不含|不要", text) else "unclear"
    # Scope words must address a translation action. Mentions in citations,
    # source text, rubric examples or directions for evidence are not selectors.
    action = re.search(r"\b(?:translate|translation\s+(?:of|range|scope)|scope\s*[:=])\s*|(?:翻译范围|翻译|译出|仅译|只译)\s*[:：]?", text)
    if action:
        obj = text[action.end():]
    else:
        target_before = re.search(r"(?:将|把)\s*(.+?)(?:翻译成|译成|译为)", text)
        if not target_before:
            return None
        obj = target_before[1]
    if re.search(r"\b(?:not|avoid|except|example|e\.g\.)\b|不要|不必|例如|示例|除外", text[:action.end()] if action else text):
        return None
    if re.search(r"^(?:成|为)(?:中|英)文", obj) and re.search(r"(?:将|把).+?翻译", text):
        obj = re.split(r"(?:将|把)", text, maxsplit=1)[1].split("翻译", 1)[0]
    boundary = re.search(r"(?:[,，]\s*(?:stop\s+before|(?:在|到)?\s*第\s*[\d一二三四五六七八九十]+\s*[章节].{0,12}前(?:结束|停止|截止))|\bstop\s+before\b)",obj)
    if boundary:
        obj = obj[:boundary.start()]
    # Remove the language phrase itself so "into Chinese, and Table 3" cannot
    # quietly lose a second work item after the language designation.
    obj = re.sub(r"\s+(?:into|in|to)\s+(?:(?:simplified|traditional|academic)\s+)?(?:chinese|english)\b|(?:译|翻译)?[为成](?:中|英)文", " ", obj)
    obj = re.split(r"\s+(?:while|using|preserving|keeping|with\s+(?:a\s+)?(?:glossary|aligned|citations))\b|[,，、\s]*(?:保留|保持|提供|使用|逐段对照|附上)",obj,maxsplit=1)[0]
    obj = _table_qualifiers(obj, source_names)
    # Expand enumerations before interpreting the shared unit.
    for label in ("tables?", "sections?", "(?:physical\\s+)?(?:pdf\\s+)?pages?"):
        pattern = rf"\b({label})\s+(\d+(?:\.\d+)*(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+)\d+(?:\.\d+)*)+)"
        obj = re.sub(pattern, lambda m:" and ".join(m[1] + " " + n for n in re.findall(r"\d+(?:\.\d+)*", m[2])), obj)
    found = {}
    def add(key, values):
        found.setdefault(key, set()).update(values)
    for key, pattern in _TARGETS:
        def replace(m):
            a, *others = [_number(x) for x in m.groups() if x is not None]
            if key == "pages" and others:
                if not a.isdecimal() or not others[0].isdecimal() or not (1 <= int(a) <= int(others[0]) <= int(a) + 1000):
                    return " unrecognized-range "
                add(key, (str(i) for i in range(int(a), int(others[0]) + 1)))
            else:
                add(key, [a])
            return " "
        obj = re.sub(pattern, replace, obj, flags=re.I)
    aliases = {"abstract":"abstract", "摘要":"abstract", "title":"title", "标题":"title",
               "引言":"introduction", "导言":"introduction",
               "方法":"methods", "结果":"results", "结论":"conclusion", "参考文献":"references"}
    for heading in headings:
        for word in _section_names(heading):
            if len(word) > 2 and not word[0].isdigit():
                aliases[word] = word
    for label in sorted(aliases, key=len, reverse=True):
        expr = (r"(?<![a-z0-9])" + re.escape(label) + r"(?![a-z0-9])") if label.isascii() else re.escape(label)
        if re.search(expr, obj):
            add("sections", [aliases[label]])
            obj = re.sub(expr, " ", obj)
    if not found:
        return None
    # Only an entirely understood list is allowed to narrow the translation.
    # Additional predicates (on p.3, exclude...) cannot be treated as unions.
    residue = re.sub(r"\b(?:the|only|just|and|plus|section|physical|of\s+the\s+(?:paper|article|document))\b|仅限|仅|只|以及|和|及|与|部分|物理|的", " ", obj)
    if re.search(r"[\w\u3400-\u9fff]", residue):
        return "unclear"
    return {k: sorted(v) for k,v in found.items()}


def _infer(case, task_text, segments):
    headings = {str(h) for seg in segments for h in seg.get("section_path", []) if h}
    source_names = {}
    for seg in segments:
        source = seg.get("source_locator", {}).get("source")
        if source:
            names = source_names.setdefault(source, {normal(Path(source).stem)})
            if seg.get("role") == "title":
                names.add(normal(seg["source_text"]))
    declarations = []
    for key, value in [(k, case.get(k)) for k in ("prompt","instruction","instructions","task","request")] + [("task.md", task_text)]:
        if not isinstance(value, str):
            continue
        for line in re.split(r"[\r\n。;；!?]+|(?<!\bSec)(?<!\bFig)(?<!\bTab)\.(?:\s+(?=[A-Z])|$)", value):
            if len(line) > 3000:
                continue
            if not re.search(r"translat|scope\s*[:=]|翻译|仅译|只译|译出|译成|译为", line, re.I):
                continue
            parsed = _clause_scope(line, headings, source_names)
            if parsed is not None:
                declarations.append((key, parsed))
    if not declarations:
        return None, None
    first = declarations[0][1]
    if any(x == "unclear" or x != first for _, x in declarations):
        return None, {"code":"scope_ambiguous", "detail":"Translation directives are ambiguous or disagree; the full source was retained. Review the requested ranges.", "instructions":[k for k,_ in declarations]}
    return first, None


def _clip_passage(seg, criteria):
    """When an original paragraph spans pages, retain only its requested source pieces."""
    pieces = seg.get("source_blocks", [])
    if not pieces or not all("segment_char_span" in p for p in pieces):
        return seg
    keep = []
    for piece in pieces:
        loc = piece.get("source_locator", {})
        attributes = {"pages": {normal(loc.get("pdf_page"))}, "block_ids": {normal(piece.get("block_id"))},
                      "paragraph_ids": {normal(loc.get("paragraph_id")), normal(loc.get("docx_paragraph"))}}
        if all(attributes[key] & requested for key, requested in criteria.items() if key in attributes):
            keep.append(piece)
    if not keep or len(keep) == len(pieces):
        return seg
    source = seg["source_text"]
    parts = []
    locs = []
    new_pieces = []
    size = 0
    for piece in keep:
        left, right = piece["segment_char_span"]
        parts.append(source[left:right])
        new_pieces.append({**piece,"segment_char_span":[size,size+right-left]})
        size += right-left + 1
        locs.append(piece["source_locator"])
    text = " ".join(parts)
    from segment_and_protect import mask_protected_tokens, extract_must_preserve
    masked, tokens = mask_protected_tokens(text)
    return {**seg, "source_text": text, "source_blocks": new_pieces, "source_spans": locs,
            "source_locator": locs[0], "page":keep[0]["page"], "bbox":keep[0].get("bbox"),
            "block_id":keep[0]["block_id"], "masked_text": masked, "protected_tokens":tokens,
            "must_preserve":extract_must_preserve(text)}


def select_scope(segments, case, task_text=""):
    scope = case.get("translation_scope")
    if scope is None:
        field_map = {"target_sections":"sections", "target_pages":"pages", "target_page_range":"page_range",
                     "target_tables":"tables", "target_table_ids":"tables", "target_segment_ids":"segment_ids",
                     "target_paragraph_ids":"paragraph_ids"}
        scope = {field:case[name] for name,field in field_map.items() if case.get(name)} or None
    explicit = scope is not None
    intersect = isinstance(scope,dict)
    rows = segments["segments"]
    if isinstance(scope, str):
        scope, issue = _infer({"instruction": "Translate " + scope}, "", rows)
        if not scope and scope != {} and not issue:
            issue = {"code":"scope_ambiguous", "detail":"The explicit scope string could not be resolved."}
    elif not explicit:
        scope, issue = _infer(case, task_text, rows)
    else:
        issue = None
    if explicit and not isinstance(scope, dict) and not issue:
        issue = {"code":"scope_ambiguous","detail":"Unrecognized translation_scope type."}
    if issue:
        return {**segments, "scope_resolution": "full_pending_review", "doc_status": "partial" if rows else segments["doc_status"],
                "uncertainties": [*segments.get("uncertainties", []), issue]}
    if not scope:
        return segments
    aliases = {"table_ids":"tables", "table_numbers":"tables"}
    fields = {"sections", "tables", "pages", "segment_ids", "block_ids", "paragraph_ids", "page_range"}
    normalized = {aliases.get(k,k):v for k,v in scope.items()}
    if not set(normalized) <= fields:
        return {**segments, "doc_status":"partial" if rows else segments["doc_status"], "scope_resolution":"full_pending_review",
                "uncertainties":[*segments.get("uncertainties", []), {"code":"scope_ambiguous","detail":"Unsupported scope fields: " + ", ".join(sorted(set(normalized)-fields))}]}
    def values(x):
        return {normal(v) for v in (x if isinstance(x, (list, tuple, set)) else [x]) if v is not None and str(v).strip()}
    criteria = {key:values(v) for key,v in normalized.items() if key != "page_range" and v}
    for field, pattern in (("sections", rf"(?:{_EN_SECTION}({_NUM})|第\s*({_NUM})\s*[章节])"),
                           ("tables", r"(?:tables?|tabs?\.?|表)\s*([a-z]?\d+(?:\.\d+)*)")):
        if field in criteria:
            def identifier(value):
                match = re.fullmatch(pattern, value)
                return _number(next(g for g in match.groups() if g is not None)) if match else value
            criteria[field] = {identifier(value) for value in criteria[field]}
    issues = []
    bounds = normalized.get("page_range")
    if bounds is not None:
        try:
            if not isinstance(bounds,(list,tuple)) or len(bounds) != 2:
                raise ValueError
            first,last = map(int,bounds)
            if not 1 <= first <= last <= first + 10000:
                raise ValueError
            page_range = {str(i) for i in range(first,last+1)}
            criteria["pages"] = criteria.get("pages",page_range) & page_range
        except (ValueError,TypeError):
            issues.append({"code":"invalid_page_range","detail":"Expected a positive ascending physical PDF page range."})
            criteria["pages"] = set()
    if not criteria:
        return segments
    table_of = {}
    for table in segments.get("tables_to_translate", []):
        for sid in _table_members(table):
            table_of[sid] = _table_names(table)
    found = {key:set() for key in criteria}
    selected = []
    for seg in rows:
        locs = seg.get("source_spans") or [seg.get("source_locator") or {}]
        sections = {name for p in seg.get("section_path", []) for name in _section_names(p)}
        if seg.get("role") in ("abstract", "title"):
            sections.add(seg["role"])
        attributes = {"sections":sections, "tables":table_of.get(seg["segment_id"],set()),
                      "pages":values([loc.get("pdf_page") for loc in locs]), "segment_ids":values(seg["segment_id"]),
                      "block_ids":values([seg.get("block_id"),*(b.get("block_id") for b in seg.get("source_blocks",[]))]),
                      "paragraph_ids":values([v for loc in locs for v in (loc.get("paragraph_id"),loc.get("docx_paragraph"))])}
        matches = {k:v & attributes[k] for k,v in criteria.items()}
        if (all if intersect else any)(matches.values()):
            bounded = {"pages","block_ids","paragraph_ids"}
            should_clip = bool(set(criteria)&bounded) and (intersect or not any(v for k,v in matches.items() if k not in bounded))
            selected.append(_clip_passage(seg,criteria) if should_clip else seg)
            for k,v in matches.items():
                found[k].update(v)
    for k,wanted in criteria.items():
        if wanted-found[k]:
            missing = sorted(wanted-found[k])
            item = {"code":"scope_item_not_found","field":k,"requested":missing}
            if k == "tables":
                labels = "|".join(re.escape(x) for x in missing)
                pattern = re.compile(rf"^\s*(?:table|tab\.?|表)\s*(?:{labels})\s*[.:：]", re.I)
                item["caption_leads"] = [{"segment_id":s["segment_id"], "source_locator":s.get("source_locator",{})}
                                         for s in rows if pattern.match(s["source_text"])]
            issues.append(item)
    if not selected:
        issues.append({"code":"scope_empty","detail":"No segment matched the requested translation scope."})
    if issues and not explicit:
        return {**segments, "scope_resolution":"full_pending_review","doc_status":"partial" if rows else segments["doc_status"],
                "uncertainties":[*segments.get("uncertainties",[]), *issues]}
    selected_ids = {s["segment_id"] for s in selected}
    tables = [table for table in segments.get("tables_to_translate", []) if _table_members(table)
              and _table_members(table) <= selected_ids]
    pages = {loc.get("pdf_page") for s in selected for loc in (s.get("source_spans") or [s.get("source_locator",{})])}
    # A scanned page produces no segments, so a requested page still counts as
    # in scope even when every extracted segment lies elsewhere.
    pages.update(int(p) for p in criteria.get("pages",set()) if p.isdecimal())
    notice_pages = {p for n in segments.get("uncertainties",[]) for p in n.get("pages",[]) if isinstance(p,int)}
    if criteria.get("sections") and notice_pages:
        for section in criteria["sections"] - {"title"}:
            marked = []
            for i,seg in enumerate(rows):
                names = {n for h in seg.get("section_path",[]) for n in _section_names(h)}
                if section in names or section == "abstract" and seg.get("role") == "abstract":
                    marked.append(i)
            for source in {rows[i].get("source_locator",{}).get("source") for i in marked}:
                indexes = [i for i in marked if rows[i].get("source_locator",{}).get("source")==source]
                next_page = next((s["source_locator"]["pdf_page"] for s in rows[indexes[-1]+1:]
                                  if s.get("section_path") and s.get("source_locator",{}).get("source")==source
                                  and s.get("source_locator",{}).get("pdf_page")),None)
                first = rows[indexes[0]].get("source_locator",{}).get("pdf_page")
                if first is not None:
                    pages.update(p for p in notice_pages if first <= p and (next_page is None or p <= next_page))
    active = []
    outside = []
    for notice in segments.get("uncertainties", []):
        issue_pages = notice.get("pages")
        if selected and None not in pages and issue_pages and pages.isdisjoint(issue_pages):
            outside.append(notice)
        else:
            active.append(notice)
    state = segments["doc_status"]
    if issues and state != "refused":
        state = "partial"
    elif outside and not active and state == "partial" and selected:
        state = "success"
    return {**segments, "doc_status":state, "segments":selected,"segment_count":len(selected),
            "translatable_count":sum(not s.get("auto_verbatim") for s in selected),
            "tables_to_translate":tables,"translation_scope":scope,
            "scope_resolution":"structured" if explicit else "instruction", "uncertainties":active+issues,
            "out_of_scope_warnings":outside}
