"""Search source blocks, verify a claim ledger and render reusable linked notes."""
import argparse
import csv
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path


KINDS = {"question","data","method","finding","interpretation","limitation","recommendation"}
STATES = {"supported","inference","not_reported","inaccessible","conflicting"}
RELATIONS={"supports","qualifies","contrasts","depends_on","uses"}


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def norm(text):
    return " ".join(unicodedata.normalize("NFC",str(text)).replace("\u00ad","").split())


SCALAR=re.compile(r"(?<![\d.])(?:[+−-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|[+−-]?\.\d+)(?:[eE][+−-]?\d+)?[%％]?")


def tokens(text):
    return {m.group().replace("−","-").replace("％","%").replace(",","") for m in SCALAR.finditer(str(text))}


def bound_value(literal, quoted):
    if SCALAR.fullmatch(literal):
        return bool(tokens(literal) & tokens(quoted))
    return bool(literal and re.search(r"(?<![\w.])"+re.escape(literal)+r"(?!\w|\.\d)",quoted))


def check(book,index):
    errors, warnings, seen = [], [], set()
    anchors={b["id"]:b for b in index["blocks"]}
    provenance_errors={d["filename"]:d["transcription_error"] for d in index.get("sources",[]) if d.get("transcription_error")}
    if not str(book.get("case_id","")).strip():
        errors.append("Missing case_id")
    if not book.get("notes"):
        errors.append("Empty note ledger; record missing materials explicitly")
    for n, note in enumerate(book.get("notes",[]),1):
        if not isinstance(note,dict):
            errors.append(f"Row {n}: expected an object")
            continue
        nid=note.get("id","")
        prefix=f"Row {n} ({nid})"
        if not nid or nid in seen:
            errors.append(f"{prefix}: missing or duplicate id")
        seen.add(nid)
        state=note.get("status")
        if state not in STATES or note.get("kind") not in KINDS or not str(note.get("claim","")).strip():
            errors.append(f"{prefix}: invalid status, kind, or empty claim")
        evidence=note.get("evidence",[])
        if state in {"supported","inference","conflicting"} and not evidence:
            errors.append(f"{prefix}: evidence required")
        different_passages={(e.get("anchor"), norm(e.get("quote",""))) for e in evidence}
        if state=="conflicting" and len(different_passages)<2:
            errors.append(f"{prefix}: retain both conflicting passages")
        if state in {"not_reported","inaccessible","inference","conflicting"} and not note.get("boundary"):
            errors.append(f"{prefix}: explain search scope, inference, conflict or access limit")
        exact=[]
        paths=[]
        for e in evidence:
            block=anchors.get(e.get("anchor"))
            quote=norm(e.get("quote",""))
            if not block or not quote or quote not in norm(block["text"]):
                errors.append(f"{prefix}: quote not found at {e.get('anchor')}")
                continue
            if block["source"] in provenance_errors:
                errors.append(f"{prefix}: {provenance_errors[block['source']]}")
            if block.get("origin_error"):
                errors.append(f"{prefix}: {block['origin_error']}")
            if len(quote)<4:
                warnings.append(f"{prefix}: short quote; include row or qualifier context")
            paths.append(block["section"])
            exact.append(quote)
        if paths and note.get("section") not in paths:
            warnings.append(f"{prefix}: primary section differs from all cited section paths")
        quoted=" ".join(exact)
        for measure in note.get("measurements",[]):
            for value_key, ref_key in (("value","value_anchor"),("denominator","denominator_anchor")):
                value=str(measure.get(value_key,"")).strip()
                if not value and value_key=="denominator":
                    continue
                source_id=measure.get(ref_key)
                bound=" ".join(norm(e.get("quote","")) for e in evidence if e.get("anchor")==source_id)
                if not bound or not bound_value(value,bound):
                    errors.append(f"{prefix}: {value_key} '{value}' not in its designated evidence ({source_id})")
            if not measure.get("unit") or not measure.get("population"):
                errors.append(f"{prefix}: specify measurement unit and population")
        missing=tokens(note.get("claim",""))-tokens(quoted)
        if missing and state in {"supported","conflicting"}:
            warnings.append(f"{prefix}: numbers absent from cited snippets: {sorted(missing)}. Check units, conversions and derived values.")
        if note.get("kind")=="finding" and not note.get("conditions"):
            warnings.append(f"{prefix}: identify population, comparison or study conditions")
    for edge in book.get("links",[]):
        if not isinstance(edge,dict) or edge.get("from") not in seen or edge.get("to") not in seen:
            errors.append("A cross-section link does not identify two existing note cards")
            continue
        if edge["from"]==edge["to"] or edge.get("relation") not in RELATIONS or not str(edge.get("reason","")).strip():
            errors.append("A cross-section link needs distinct notes, a supported relation and a reason")
    for q in book.get("reader_questions",[]):
        if not isinstance(q,dict) or not str(q.get("question","")).strip() or not q.get("notes") or not isinstance(q["notes"],list):
            errors.append("A saved reading question requires wording and a list of note IDs")
        elif any(n not in seen for n in q["notes"]):
            errors.append("A reading question points to a missing card")
    return {"passed":not errors,"errors":errors,"warnings":warnings,"note_count":len(seen),
            "status_counts":dict(Counter(n.get("status") for n in book.get("notes",[]) if isinstance(n,dict)))}


def render(book,index):
    anchors={b["id"]:b for b in index["blocks"]}
    destinations={key:f"passage-{i}" for i,key in enumerate(anchors,1)}
    def link(key):
        return f"[{key}](#{destinations[key]})"
    used=set()
    cards={n["id"]:n for n in book["notes"]}
    note_dest={key:"note-"+str(i) for i,key in enumerate(cards,1)}
    zh=str(book.get("lang","")).lower().startswith("zh") or bool(re.search(r"[\u3400-\u9fff]",book.get("title","")))
    sections={}
    for note in book["notes"]:
        sections.setdefault(tuple(note.get("section",[])),[]).append(note)
    order={tuple(b["section"]):i for i,b in reversed(list(enumerate(index["blocks"])))}
    text=[f"# {book.get('title') or book['case_id']}", "",book.get("overview",""),""]
    if book.get("reader_questions"):
        text.extend(["## "+("阅读问题" if zh else "Reading questions"),""])
        for q in book["reader_questions"]:
            text.extend(["**"+q["question"]+"**",""])
            for key in q["notes"]:
                card=cards[key]
                text.append(f"- [{key}](#{note_dest[key]}) · {card['status']} · {card['claim']}")
            text.append("")
    for section in sorted(sections,key=lambda s:order.get(s,len(order)+len(index["blocks"]))):
        text.extend(["## "+(" › ".join(section) or "Document-wide"),""])
        for note in sections[section]:
            text.append(f'<a id="{note_dest[note["id"]]}"></a>')
            text += [f"**{note['id']} · {note['kind']} · {note['status']}**  ",note["claim"],""]
            for field in ("conditions","boundary"):
                if note.get(field):
                    text.extend([f"{field}: {note[field]}",""])
            for measurement in note.get("measurements",[]):
                origin=link(measurement["value_anchor"])
                text.append(f"- {measurement['value']} {measurement['unit']} ({measurement['population']}) {origin}")
                if measurement.get("denominator") not in (None,""):
                    text.append(f"  - denominator: {measurement['denominator']} {link(measurement['denominator_anchor'])}")
            if note.get("measurements"):
                text.append("")
            for e in note.get("evidence",[]):
                b=anchors[e["anchor"]]
                if b["id"] not in used:
                    text.append(f'<a id="{destinations[b["id"]]}"></a>')
                    used.add(b["id"])
                parent=b.get("original") or {}
                location=(f"{parent['filename']} · physical p.{parent.get('page','?')} · " if parent else "")
                text.extend([f"> {e['quote']}",f"> {location}{b['source']} · {b['locator']} · {b['id']}",""])
            if note.get("tags"):
                text.extend(["Tags: "+", ".join(note["tags"]),""])
            for edge in book.get("links",[]):
                if edge["from"]==note["id"]:
                    key=edge["to"]
                    text.extend([f"- {edge['relation']} → [{key}](#{note_dest[key]}) · {edge['reason']}",""])
    return "\n".join(text)


def recall(book,index,question,kind=None):
    def words(s):
        s=norm(s).casefold()
        ignore={"which","what","the","with","that","were","from","was","how","does","did","of","on","is","in","and"}
        latin={w for w in re.findall(r"[a-z0-9]+",s) if w not in ignore}
        han={run[i:i+2] for run in re.findall(r"[\u3400-\u9fff]+",s) for i in range(len(run)-1)}
        return latin|han
    asked=words(question)
    blocks={b["id"]:b for b in index["blocks"]}
    found=[]
    for n in book["notes"]:
        if kind and n["kind"]!=kind:
            continue
        names=" ".join(n.get("tags",[])+n.get("aliases",[]))
        about=" ".join(map(str,[n["claim"],*n.get("section",[]),n.get("conditions",""),n.get("boundary","")]))
        score=3*len(asked & words(names))+2*len(asked & words(about))
        score+=len(asked & words(" ".join(e["quote"] for e in n.get("evidence",[]))))
        for question_row in book.get("reader_questions",[]):
            if n["id"] in question_row["notes"]:
                score+=3*len(asked & words(question_row["question"]))
        if score:
            found.append((score,n))
    rows=[]
    for _,n in sorted(found,key=lambda v:-v[0]):
        refs=[]
        for e in n.get("evidence",[]):
            b=blocks[e["anchor"]]
            refs.append(dict(source=b["source"],original=b.get("original"),locator=b["locator"],anchor=e["anchor"],quote=e["quote"]))
        related=[e for e in book.get("links",[]) if n["id"] in (e["from"],e["to"])]
        rows.append(dict(id=n["id"],claim=n["claim"],section=n["section"],conditions=n.get("conditions",""),
                         status=n["status"],boundary=n.get("boundary",""),evidence=refs,linked_notes=related))
    return rows


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="cmd",required=True)
    find=sub.add_parser("find")
    find.add_argument("index")
    find.add_argument("query")
    find.add_argument("--limit",type=int,default=12)
    ask=sub.add_parser("ask",help="Retrieve verified note cards and original evidence for a reader's follow-up")
    ask.add_argument("index")
    ask.add_argument("notes")
    ask.add_argument("question")
    ask.add_argument("--kind",choices=sorted(KINDS))
    ask.add_argument("--limit",type=int,default=5)
    verify=sub.add_parser("check")
    verify.add_argument("index")
    verify.add_argument("notes")
    verify.add_argument("--markdown",type=Path)
    verify.add_argument("--report",type=Path)
    verify.add_argument("--tsv",type=Path)
    args=p.parse_args()
    data=load(args.index)
    if args.cmd=="find":
        terms=norm(args.query).casefold().split()
        hits=[]
        for block in data["blocks"]:
            txt=norm(block["text"]).casefold()
            section=" ".join(block["section"]).casefold()
            score=sum(2*(t in txt)+(t in section) for t in terms)
            if score:
                positions=[txt.find(t) for t in terms if t in txt]
                start=max(0,min(positions,default=0)-90)
                hits.append((score,block,start))
        for _,block,start in sorted(hits,key=lambda x:-x[0])[:max(0,args.limit)]:
            print(json.dumps({**block,"text":block["text"][start:start+600]},ensure_ascii=False))
        return 0
    notes=load(args.notes)
    report=check(notes,data)
    if args.cmd=="ask":
        if not report["passed"]:
            print(json.dumps(report,ensure_ascii=False))
            return 2
        rows=recall(notes,data,args.question,args.kind)[:max(0,args.limit)]
        print(json.dumps({"question":args.question,"results":rows,"status":"matches" if rows else "no matching note"},ensure_ascii=False,indent=2))
        return 0
    report_text=json.dumps(report,ensure_ascii=False,indent=2)
    print(report_text)
    if args.report:
        args.report.parent.mkdir(parents=True,exist_ok=True)
        args.report.write_text(report_text,encoding="utf-8")
    if report["passed"] and args.markdown:
        args.markdown.parent.mkdir(parents=True,exist_ok=True)
        args.markdown.write_text(render(notes,data),encoding="utf-8")
    if report["passed"] and args.tsv:
        args.tsv.parent.mkdir(parents=True,exist_ok=True)
        with args.tsv.open("w",encoding="utf-8",newline="") as stream:
            out=csv.writer(stream,delimiter="\t")
            out.writerow(["case_id","note_id","section","kind","status","claim","conditions","tags","evidence"])
            for n in notes["notes"]:
                out.writerow([notes["case_id"],n["id"]," / ".join(n.get("section",[])),n["kind"],n["status"],
                              n["claim"],n.get("conditions","")," | ".join(n.get("tags",[])),
                              " | ".join(e["anchor"] for e in n.get("evidence",[]))])
    return 0 if report["passed"] else 2


if __name__=="__main__":
    raise SystemExit(main())
