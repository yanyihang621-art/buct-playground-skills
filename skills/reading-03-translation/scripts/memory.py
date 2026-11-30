"""Exchange previously checked full translation units through plain-text TMX 1.4."""
import argparse
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from ledger import digest,load,save
from batches import draft_lock

LANG="{http://www.w3.org/XML/1998/namespace}lang"

def check_target(book, tag):
    stated=str(book.get("target_language","")).strip().casefold().replace("_","-")
    aliases={"english":"en","英语":"en","英文":"en","french":"fr","français":"fr","法语":"fr",
             "chinese":"zh","中文":"zh","简体中文":"zh-hans","繁體中文":"zh-hant",
             "german":"de","deutsch":"de","japanese":"ja","日本語":"ja","spanish":"es"}
    expected=aliases.get(stated,stated)
    if re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{1,8})*",expected):
        selected=tag.casefold().split("-")
        desired=expected.split("-")
        def qualifiers(parts):
            return {("script" if len(p)==4 else "region"):p for p in parts[1:]
                    if (p.isalpha() and len(p) in {2,4}) or (len(p)==3 and p.isdigit())}
        existing,requested=qualifiers(desired),qualifiers(selected)
        if selected[0]!=desired[0] or any(existing[k]!=requested[k] for k in existing.keys() & requested.keys()):
            raise ValueError("The requested output language differs from the project target.")

def export(folder,source_lang,target_lang,path):
    report=load(folder/"audit.json");book=load(folder/"ledger.json");draft=load(folder/"draft.json")
    check_target(book,target_lang)
    pairs=load(folder/"bilingual.json")["segments"]
    if (report.get("ledger_digest"),report.get("draft_digest"),report.get("pairs_digest"))!=(digest(book),digest(draft),digest(pairs)):
        raise ValueError("The audited bilingual edition has changed.")
    if any(i["id"] not in {p["id"] for p in pairs} for i in report["issues"]):
        raise ValueError("Resolve the document-level audit issue first.")
    tree=ET.Element("tmx",version="1.4")
    ET.SubElement(tree,"header",creationtool="scientific-translation-ledger",creationtoolversion="1.0",
                  segtype="block",**{"o-tmf":"scientific-translation-ledger"},adminlang="en",srclang=source_lang,datatype="PlainText")
    body=ET.SubElement(tree,"body")
    errors={issue["id"] for issue in report["issues"]}
    for pair in pairs:
        if pair["id"] in errors or pair["status"]!="checked" or not pair["translation"]:
            continue
        unit=ET.SubElement(body,"tu",tuid=pair["id"])
        if pair["locator"].get("sha256"):
            ET.SubElement(unit,"prop",type="x-source-sha256").text=pair["locator"]["sha256"]
        for lang,value in ((source_lang,pair["source"]),(target_lang,pair["translation"])):
            variant=ET.SubElement(unit,"tuv",{LANG:lang});ET.SubElement(variant,"seg").text=value
    path.parent.mkdir(parents=True,exist_ok=True)
    ET.ElementTree(tree).write(path,encoding="utf-8",xml_declaration=True)
    return len(body)

def mask(translation,locks):
    groups=defaultdict(list)
    for lock in locks:
        if not lock["target"]:
            return None
        groups[lock["target"]].append(lock["marker"])
    spans=[]
    for literal,markers in groups.items():
        pattern=re.escape(literal)
        if literal[0].isdigit():pattern=r"(?<![0-9.])"+pattern
        if literal[-1].isdigit():pattern+=r"(?![0-9]|\.[0-9])"
        matches=list(re.finditer(pattern,translation))
        if len(matches)!=len(markers):
            return None
        spans.extend((m.start(),m.end(),token) for m,token in zip(matches,markers))
    result=translation
    end=len(result)
    for begin,stop,token in sorted(spans,reverse=True):
        if stop>end:return None
        result=result[:begin]+token+result[stop:];end=begin
    return result

def suggest(folder,source_lang,target_lang,path,apply):
    content=path.read_bytes()
    tree=ET.fromstring(content);memory=defaultdict(set)
    if tree.tag!="tmx": raise ValueError("Expected a TMX document.")
    for unit in tree.findall("./body/tu"):
        data=defaultdict(set)
        for variant in unit.findall("tuv"):
            seg=variant.find("seg");lang=variant.get(LANG,"").casefold()
            if seg is not None and not list(seg) and seg.text:
                data[lang].add(seg.text)
        for text in data[source_lang.casefold()]:
            memory[text].update(data[target_lang.casefold()])
    with draft_lock(folder):
        return match_draft(folder,source_lang,target_lang,memory,sha256(content).hexdigest(),apply)


def match_draft(folder,source_lang,target_lang,memory,tmx_digest,apply):
    book=load(folder/"ledger.json");draft=load(folder/"draft.json")
    check_target(book,target_lang)
    if draft["inventory_digest"]!=book["inventory_digest"]:
        raise ValueError("The draft and ledger belong to different sources.")
    entries={r["id"]:r for r in book["segments"]};rows=[]
    for item in draft["segments"]:
        entry=entries[item["id"]]
        if item["translation"].strip() or entry.get("source_issue"):continue
        candidates=sorted(memory[entry["source"]])
        if not candidates:continue
        safe=mask(candidates[0],entry["locks"]) if len(candidates)==1 else None
        rows.append(dict(id=entry["id"],alternatives=candidates,applied=bool(apply and safe is not None)))
        if apply and safe is not None:
            item.update(translation=safe,review="")
    if apply:save(folder/"draft.json",draft)
    save(folder/"memory-review.json",dict(source_language=source_lang,target_language=target_lang,
        tmx_sha256=tmx_digest,suggestions=rows))
    return len(rows)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("action",choices=["export","suggest"])
    p.add_argument("project",type=Path);p.add_argument("tmx",type=Path)
    p.add_argument("--from-lang",required=True);p.add_argument("--to-lang",required=True)
    p.add_argument("--apply",action="store_true");a=p.parse_args()
    if not all(re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*",v) for v in (a.from_lang,a.to_lang)) or a.from_lang.casefold()==a.to_lang.casefold():
        p.error("Supply different language tags such as en and zh-CN.")
    if a.action=="export" and a.apply:p.error("--apply is only for suggestions")
    try:
        count=export(a.project,a.from_lang,a.to_lang,a.tmx) if a.action=="export" else suggest(a.project,a.from_lang,a.to_lang,a.tmx,a.apply)
    except (OSError,KeyError,ValueError,ET.ParseError) as exc:
        p.error(str(exc))
    print(f"{count} translation units")
