"""Build a source ledger, protect literal spans and audit a scientific translation."""
import argparse
import hashlib
import html
import itertools
import json
import re
import sys
from collections import Counter
from pathlib import Path
from decision_language import dates, forces
from logic_language import condition_strength
from decimal_forms import locate as decimal_locations, machine_text


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def audited_pairs(folder,source_hash):
    review,book,draft,bilingual=(load(folder/(f+".json")) for f in ("audit","ledger","draft","bilingual"))
    pairs=bilingual["segments"]
    if (review.get("ledger_digest"),review.get("draft_digest"),review.get("pairs_digest"))!=(digest(book),digest(draft),digest(pairs)):
        raise ValueError("The bilingual text or ledger changed after review; rerun the audit before exporting")
    known={p["id"] for p in pairs}
    if any(i.get("id") not in known for i in review.get("issues",[])):
        raise ValueError("Resolve the document-level inventory issue before publishing")
    chosen=[p for p in pairs if p["locator"].get("sha256")==source_hash]
    if not chosen:
        raise ValueError("Original source fingerprint differs from the reviewed inventory")
    return chosen


MARK = re.compile(r"⟦[A-Za-z0-9._:-]+⟧")
NUMBER = r"(?:[+−-]?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)(?:[Ee][+−-]?\d+)?)"
UNIT = r"(?:°[CF]|[µμu]mol|mmol|mol|[kMG]?Hz|[kMGT]?Pa|mV|kV|[nmμµk]?m|[μµmnk]?g|[nμµm]?L|ms|s|K|V|W|%|‰)(?:[²³⁻¹]+)?(?![A-Za-z])"
LITERALS = [
    ("math", re.compile(r"\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|(?<!\\)\$[^$\n]+?(?<!\\)\$")),
    ("cite", re.compile(r"\[\s*\d+[a-z]?(?:\s*[,;–—-]\s*\d+[a-z]?)*\s*\]")),
    ("statistic", re.compile(r"(?<![A-Za-z])(?:[pP]|[αβ])\s*(?:<=|>=|[<=>≤≥])\s*" + NUMBER)),
    ("identifier", re.compile(r"\b10\.\d{4,9}/[^\s<>]+?[A-Za-z0-9](?=[\s.,;)]|$)", re.I)),
    ("ratio", re.compile(NUMBER + r"\s*[:∶]\s*" + NUMBER)),
    ("quantity", re.compile(r"(?:[<>≤≥≈~]\s*)?" + NUMBER + r"(?:\s*(?:±|–|−|×\s*10\^)\s*" + NUMBER + r")?(?:\s*" + UNIT + r")?")),
    ("scripted_symbol",re.compile(r"[A-Za-zΑ-Ωα-ω]*[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎]+")),
]
RELATIONS = {
    "polarity": r"\b(?:no|not|never|neither|without|failed to|unaffected|unchanged)\b|并非|没有|未能|无显著",
    "scope": r"\b(?:only|except|unless|at most|at least|under|respectively|whereas|although)\b|仅|除非|至少|至多|分别|尽管",
    "strength": r"\b(?:may|might|suggests?|associated|correlat\w*|caus\w*|consistent with)\b|可能|提示|相关|因果",
}


def literal_term(text):
    left = r"(?<![A-Za-z0-9_])" if text[0].isascii() and text[0].isalnum() else ""
    right = r"(?![A-Za-z0-9_])" if text[-1].isascii() and text[-1].isalnum() else ""
    return re.compile(left + re.escape(text) + right)


def protected(source, terms, ident, decimal_forms=()):
    if MARK.search(source):
        raise ValueError("Reserved marker in source " + ident)
    spans = []
    decimals=decimal_locations(source,decimal_forms)
    scan=source
    for lo,hi,before,_,mark in reversed(decimals):
        scan=scan[:lo]+before.replace(mark,".")+scan[hi:]
    for term in terms:
        if term.get("only_ids") and ident not in term["only_ids"]:
            continue
        for form in [term["source"], *term.get("aliases", [])]:
            if not form or not term["target"].strip():
                raise ValueError("Empty glossary entry")
            for m in literal_term(form).finditer(source):
                spans.append((m.start(), m.end(), 1, "term", term["target"]))
    for priority, (kind, pattern) in enumerate(LITERALS):
        material=scan if kind in {"quantity","statistic"} else source
        for m in pattern.finditer(material):
            spans.append((m.start(), m.end(), 0 if kind == "math" else 2 + priority, kind, source[m.start():m.end()]))
    # Longer terminology wins over a nested term. Mathematics remains verbatim.
    picks = []
    for start, end, priority, kind, target in sorted(spans, key=lambda x: (x[2], x[0], x[0]-x[1])):
        if not any(start < b and a < end for a,b,_,_ in picks):
            picks.append((start,end,kind,target))
    locks, chunks, cursor = [], [], 0
    for start,end,*_ in decimals:
        if not any(a<=start and end<=b and k in {"quantity","statistic"} for a,b,k,_ in picks):
            raise ValueError("Use decimal localization only for an original prose quantity or statistic; retain formulas, identifiers and citations.")
    for i, (a,b,kind,target) in enumerate(sorted(picks), 1):
        for start,end,_,replacement,_ in reversed(decimals):
            if a<=start and end<=b:
                target=target[:start-a]+replacement+target[end-a:]
        token = f"⟦{ident}:{i}⟧"
        locks.append(dict(marker=token, kind=kind, source=source[a:b], target=target, span=[a,b]))
        chunks.extend([source[cursor:a], token])
        cursor = b
    return "".join(chunks) + source[cursor:], locks


def prepare(args):
    manifest = load(args.inventory)
    rows, terms = manifest["segments"], manifest.get("glossary", [])
    if not rows or not manifest.get("case_id"):
        raise ValueError("Set case_id and enumerate the requested source range")
    sig = digest(manifest)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    draft_path = out / "draft.json"
    if draft_path.exists() and load(draft_path).get("inventory_digest") != sig:
        raise ValueError("Inventory changed. Prepare a new directory and migrate reviewed IDs.")
    seen, entries, drafts = set(), [], []
    for row in rows:
        sid = row["id"]
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}",sid) or sid in seen:
            raise ValueError("Invalid or duplicate segment id: " + str(sid))
        seen.add(sid)
        if not row.get("locator") or not isinstance(row["source"], str):
            raise ValueError("Missing source or locator for " + sid)
        if not row["source"].strip() and not row.get("source_issue"):
            raise ValueError("Record why the source is unreadable: " + sid)
        masked, locks = protected(row["source"], terms, sid,row.get("decimal_forms",[]))
        entries.append(dict(**row, masked=masked, locks=locks))
        drafts.append(dict(id=sid, translation="", review="", uncertainty=row.get("source_issue","")))
    save(out/"ledger.json", dict(case_id=manifest["case_id"], inventory_digest=sig,
         target_language=manifest.get("target_language"), glossary=terms, segments=entries))
    if not draft_path.exists():
        save(draft_path, dict(inventory_digest=sig, segments=drafts))
    print(f"{len(entries)} source units; {sum(len(r['locks']) for r in entries)} protected spans")


def problem(issues, sid, kind, detail):
    issues.append({"id":sid, "kind":kind, "detail":detail})


def number_bag(text):
    return Counter(s.replace(",", "").replace("−","-") for s in re.findall(NUMBER, text))


def unchanged_prose(entry, translated, target_language, draft):
    """Flag copied running prose only when the requested language is visibly different."""
    if entry.get("kind") in {"equation","label","reference","table_header","table_cell"}:
        return False
    source = entry["source"]
    for lock in reversed(entry["locks"]):
        left,right=lock["span"]
        source=source[:left]+" "+source[right:]
    canon=lambda s:" ".join(s.split()).strip().casefold()
    if canon(entry["source"])!=canon(translated) and canon(source)!=canon(MARK.sub(" ",draft)):
        return False
    language=(target_language or "").lower()
    if language.startswith("zh") or "中文" in language or "汉语" in language or "chinese" in language:
        return len(re.findall(r"\b[a-zA-Z]{2,}\b",source))>=5 and not re.search(r"[\u4e00-\u9fff]",source)
    if language.startswith("en") or "english" in language or "英文" in language or "英语" in language:
        return (len(re.findall(r"[\u4e00-\u9fff]",source))>=8 or
                len(set(re.findall(r"\b(?:les|des|aux|une|qui|dont|pour|dans|avec|sont|du)\b",source,re.I)))>=3)
    if language.startswith("fr") or "french" in language or "法语" in language:
        return len(set(re.findall(r"\b(?:the|these|with|which|for|that|are|have|from|their|this|only|in|of|to|being|other)\b",source,re.I)))>=2
    return False


def target_manuscript(pairs):
    blocks=[]
    def display(pair):
        text=pair["translation"].strip()
        if not text:
            text="[待译 "+pair["id"]+"]"
        if pair["status"]!="checked" and pair["translation"]:
            text+=" 〔待核 "+pair["id"]+"〕"
        return text
    def table_key(pair):
        loc=pair["locator"]
        if pair["kind"] in {"table_header","table_cell"} and "row" in loc and "cell" in loc:
            return (loc.get("sha256"),loc.get("xpath","").rsplit("/table[",1)[0],loc.get("table_wrap_id"),loc.get("part"),loc.get("table"))
        return None
    for key, region in itertools.groupby(pairs,key=table_key):
        if key is not None:
            rows=["<table>"]
            for _,cells in itertools.groupby(region,key=lambda p:p["locator"]["row"]):
                rendered=[]
                pos=1
                for _,paragraphs in itertools.groupby(cells,key=lambda p:p["locator"]["cell"]):
                    group=list(paragraphs)
                    pair=group[0]
                    loc=pair["locator"]
                    while pos<loc["cell"]:
                        rendered.append("<td></td>")
                        pos+=1
                    tag="th" if pair["kind"]=="table_header" else "td"
                    attrs="".join(f' {k}="{int(loc[k])}"' for k in ("rowspan","colspan")
                                  if str(loc.get(k,"")).isdecimal() and 1 < int(loc[k]) <= 1000)
                    rendered.append(f"<{tag}{attrs}>"+ "<br>".join(html.escape(display(p)) for p in group)+f"</{tag}>")
                    pos+=1
                rows.append("<tr>"+"".join(rendered)+"</tr>")
            blocks.append("\n".join(rows+["</table>"]))
            continue
        for pair in region:
            text=display(pair)
            if pair["kind"] in {"title","heading"}:
                text=("# " if pair["kind"]=="title" else "## ")+text
            blocks.append(text)
    return "\n\n".join(blocks)+"\n"


def check_bindings(entry, restored, issues):
    forms=entry.get("decimal_forms",[])
    restored=machine_text(restored,forms,"target")
    for rule in entry.get("bindings", []):
        label, value = rule["label"], rule["value"]
        side = rule["side"]
        if not value or value not in entry["source"] or not label or side not in ("before","after"):
            raise ValueError("Invalid source binding in " + entry["id"])
        # The user fixes the target label, side and value from the source before translating.
        if restored.count(label) != 1:
            problem(issues,entry["id"],"binding_label",label)
            continue
        left,right = restored.split(label)
        region = right if side=="after" else left
        clauses = re.split(r"[。；;!?！？\n]",region)
        region = clauses[0][:70] if side=="after" else clauses[-1][-70:]
        matches = re.findall(NUMBER,region)
        nearest = (matches[0] if side=="after" else matches[-1]) if matches else ""
        normal = lambda s: s.replace(",","").replace("−","-")
        if normal(nearest) != normal(machine_text(value,forms,"source")):
            problem(issues,entry["id"],"entity_value_binding",dict(label=label,expected=value,observed=nearest))


def audit(args):
    out = Path(args.out)
    book, draft = load(out/"ledger.json"), load(out/"draft.json")
    if book["inventory_digest"] != draft["inventory_digest"]:
        raise ValueError("Draft belongs to a different inventory")
    entries = book["segments"]
    ids = [r["id"] for r in entries]
    draft_ids = [r["id"] for r in draft["segments"]]
    mapping, issues, review_queue, pairs = {}, [], [], []
    for row in draft["segments"]:
        if row["id"] in mapping or row["id"] not in ids:
            problem(issues,row["id"],"duplicate_or_foreign_id","Inspect draft against the source inventory")
        mapping[row["id"]] = row
    if [x for x in draft_ids if x in ids] != [x for x in ids if x in draft_ids]:
        problem(issues,"document","segment_order","Repair draft sequence; exported pairs follow source order")
    for entry in entries:
        sid = entry["id"]
        row = mapping.get(sid, {})
        target = row.get("translation","").strip()
        expected = [x["marker"] for x in entry["locks"]]
        got = MARK.findall(target)
        if not target:
            problem(issues,sid,"missing_translation",row.get("uncertainty") or "Translation missing")
        if Counter(got) != Counter(expected):
            problem(issues,sid,"lock_mismatch",dict(missing=list((Counter(expected)-Counter(got)).elements()),
                    unexpected=list((Counter(got)-Counter(expected)).elements())))
        flags = [k for k,v in RELATIONS.items() if re.search(v,entry["source"],re.I)]
        if len(number_bag(entry["source"])) > 1:
            flags.append("value_to_entity")
        if got != expected and Counter(got) == Counter(expected):
            flags.append("reordered_spans")
        restored = target
        for lock in entry["locks"]:
            restored = restored.replace(lock["marker"],lock["target"])
        fact_source = entry["source"]
        for lock in reversed(entry["locks"]):
            a,b = lock["span"]
            fact_source = fact_source[:a] + lock["target"] + fact_source[b:]
        if number_bag(restored) != number_bag(fact_source):
            problem(issues,sid,"numeric_difference","Check added/dropped literal numbers, units and local order")
        if unchanged_prose(entry,restored,book.get("target_language"),target) and not row.get("verbatim_reason","").strip():
            problem(issues,sid,"untranslated_prose","Source prose was copied into a different-language edition. Translate it or record the required verbatim quotation.")
        if entry["locator"].get("column_label") in {"symbol","symbole","符号"} and entry["source"].strip()!=restored.strip():
            problem(issues,sid,"symbol_identity","The original symbol cell uses a different character or case.")
        directions=[
            (1,r"\b(?:greater than|higher than|above|more than|in excess of|supérieur(?:e|s|es)? à|au-dessus de)\s*|高于|大于|超过"),
            (-1,r"\b(?:less than|lower than|below|fewer than|inférieur(?:e|s|es)? à|au-dessous de)\s*|低于|小于|少于")]
        def bounds_in(prose):
            return {(m[1],direction) for direction,pattern in directions
                    for m in re.finditer("(?:"+pattern+")\\s*("+NUMBER+r"[⁰¹²³⁴⁵⁶⁷⁸⁹]*)",prose,re.I)}
        forms=entry.get("decimal_forms",[])
        old_bounds=bounds_in(machine_text(entry["source"],forms,"source"))
        target_bounds=bounds_in(machine_text(restored,forms,"target"))
        if any((value,-direction) in target_bounds for value,direction in old_bounds):
            problem(issues,sid,"inequality_direction","The inequality around the same threshold changed direction.")
        original_dates, target_dates = dates(entry["source"]), dates(restored)
        for year in original_dates.keys() & target_dates.keys():
            if original_dates[year]!=target_dates[year]:
                problem(issues,sid,"calendar_bound",{"year":year,"source":original_dates[year],"translation":target_dates[year]})
        source_force, target_force=forces(entry["source"]),forces(restored)
        if source_force and target_force and source_force!=target_force:
            problem(issues,sid,"operative_verb",{"source":source_force,"translation":target_force})
        logic1,logic2=condition_strength(entry["source"]),condition_strength(restored)
        if logic1 and logic2 and logic1!=logic2:
            problem(issues,sid,"logical_condition",{"source":logic1,"translation":logic2})
        check_bindings(entry,restored,issues)
        if entry.get("source_issue") or row.get("uncertainty"):
            problem(issues,sid,"uncertain",row.get("uncertainty") or entry["source_issue"])
        if flags:
            review_queue.append({"id":sid,"checks":flags,"note":row.get("review","")})
            if not row.get("review","").strip():
                problem(issues,sid,"semantic_review_pending",flags)
        pairs.append(dict(id=sid,kind=entry.get("kind","paragraph"),source=entry["source"],
              translation=restored,locator=entry["locator"],review=row.get("review",""),
              uncertainty=row.get("uncertainty",""),status="partial" if any(i["id"]==sid for i in issues) else "checked"))
    report=dict(case_id=book["case_id"],status="partial" if issues else "checked",
          ledger_digest=digest(book),draft_digest=digest(draft),pairs_digest=digest(pairs),
          expected_segments=len(ids),translated_segments=sum(bool(p["translation"]) for p in pairs),
          issues=issues,review_queue=review_queue)
    save(out/"audit.json",report)
    save(out/"bilingual.json",dict(case_id=book["case_id"],segments=pairs,glossary=book["glossary"]))
    blocks = ["# "+str(book["case_id"])]
    for p in pairs:
        locator=json.dumps(p["locator"],ensure_ascii=False)
        blocks.append(f"## {p['id']} · {p['kind']}\n\n{locator}\n\n{p['source']}\n\n{p['translation'] or '[待译]'}")
        if p["uncertainty"]:
            blocks.append("待核实　"+p["uncertainty"])
    (out/"bilingual.md").write_text("\n\n".join(blocks)+"\n",encoding="utf-8")
    (out/"translation.md").write_text(target_manuscript(pairs),encoding="utf-8")
    print(f"{report['translated_segments']}/{len(ids)} units have text; {len(issues)} findings; status={report['status']}")
    return 2 if issues else 0


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="cmd",required=True)
    p=sub.add_parser("prepare")
    p.add_argument("inventory")
    for s in [p,sub.add_parser("audit")]:
        s.add_argument("--out",required=True)
    args=parser.parse_args()
    try:
        return (prepare if args.cmd=="prepare" else audit)(args)
    except (KeyError, ValueError, OSError, TypeError) as e:
        print(f"Input or file error: {e}",file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
