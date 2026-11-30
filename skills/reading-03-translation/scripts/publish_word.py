"""Place audited translations in their source Word template (no Word installation required)."""
import argparse
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.dom import Node, minidom
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile
import re
import sys

from inventory import MATH_NS, math_text, paragraph_content
from ledger import audited_pairs, digest, save

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M = MATH_NS[1:-1]
XML = "http://www.w3.org/XML/1998/namespace"
PARTS = ("word/document.xml","word/footnotes.xml","word/endnotes.xml")


def children(node):
    return [c for c in node.childNodes if c.nodeType == Node.ELEMENT_NODE]


def word(node, name):
    return node.namespaceURI == W and node.localName == name


def ancestor_names(node):
    result = set()
    while node.parentNode:
        node = node.parentNode
        if node.namespaceURI == W:
            result.add(node.localName)
    return result


_DIGITS="0123456789+-=()"
_VERTICAL={"superscript":"⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾","subscript":"₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎"}
_SCRIPT=re.compile(r"<(sub|sup)>([^<>\n]+)</\1>|\\\(\{\}([_^])\{([^{}\\\n]+)\}\\\)|"
                   r"([⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾]+)|([₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎]+)")


def styled_parts(text):
    """Map equivalent explicit scientific typography to Word run properties."""
    offset=0
    for match in _SCRIPT.finditer(text):
        if match.start()>offset:
            yield None,text[offset:match.start()]
        tag,html_text,operator,tex_text,upper,lower=match.groups()
        align="superscript" if tag=="sup" or operator=="^" or upper else "subscript"
        value=(html_text or tex_text or (upper or lower).translate(str.maketrans(_VERTICAL[align],_DIGITS)))
        if re.fullmatch(r"[–−]\d+",value):
            value="-"+value[1:]
        yield align,value
        offset=match.end()
    if offset<len(text):
        yield None,text[offset:]


def base_style(props):
    if props is None:
        return None
    copy=props.cloneNode(True)
    for elem in list(copy.getElementsByTagNameNS(W,"vertAlign")):
        elem.parentNode.removeChild(elem)
    return copy if children(copy) else None


def ordinary_runs(paragraph):
    """Return plain text runs; fields, links, tracked changes, math and drawings stay intact."""
    runs = []
    for node in children(paragraph):
        if word(node, "pPr"):
            continue
        if not word(node, "r"):
            return []
        for child in children(node):
            if not word(child, "rPr") and not word(child, "t"):
                return []
        runs.append(node)
    return runs


def common_style(runs):
    options=[next((c for c in children(r) if word(c,"rPr")),None) for r in runs]
    first=base_style(options[0])
    if first is None or not all(options):
        return None
    shared=set.intersection(*({c.toxml() for c in children(props)} for props in options))
    for elem in list(children(first)):
        if elem.toxml() not in shared:
            first.removeChild(elem)
    return first if children(first) else None


def text_with_emphasis(paragraph,target,runs,style,hints):
    source_styles={}
    for original in runs:
        props=next((c for c in children(original) if word(c,"rPr")),None)
        props=base_style(props)
        if not props:
            continue
        text="".join(t.firstChild.data for t in original.getElementsByTagNameNS(W,"t") if t.firstChild).strip()
        if text and any(word(c,n) for c in children(props) for n in ("i","b","u","smallCaps","iCs","bCs")):
            source_styles.setdefault(text,[]).append(props)
    requested={key:key for key in source_styles}
    for hint in hints:
        if not isinstance(hint,dict) or hint.get("source") not in source_styles or not hint.get("target"):
            raise ValueError("A style mapping does not identify an emphasized source run and nonempty target phrase")
        requested[hint["source"]]=hint["target"]
    spans=[]
    for original,translated in requested.items():
        token=r"(?<!\w)"+re.escape(translated)+r"(?!\w)"
        matches=list(re.finditer(token,target))
        if len(matches)==1:
            a,b=matches[0].span()
            if all(b<=lo or a>=hi for lo,hi,_ in spans):
                spans.append((a,b,source_styles[original][0]))
    offset=0
    for a,b,special in sorted(spans,key=lambda x:x[0]):
        add_text(paragraph,target[offset:a],style)
        add_text(paragraph,target[a:b],special)
        offset=b
    add_text(paragraph,target[offset:],style)


def add_text(paragraph, text, style=None):
    doc = paragraph.ownerDocument
    for align,part in styled_parts(text):
        run=doc.createElementNS(W,"w:r")
        props=base_style(style)
        if align:
            props=props or doc.createElementNS(W,"w:rPr")
            vertical=doc.createElementNS(W,"w:vertAlign")
            vertical.setAttributeNS(W,"w:val",align)
            props.appendChild(vertical)
        if props:
            run.appendChild(props)
        for token in re.split(r"([\n\t])",part):
            if not token:
                continue
            name={"\n":"br","\t":"tab"}.get(token,"t")
            child=doc.createElementNS(W,"w:"+name)
            if name=="t":
                child.setAttributeNS(XML,"xml:space","preserve")
                child.appendChild(doc.createTextNode(token))
            run.appendChild(child)
        paragraph.appendChild(run)


def insert_translation(source, target, original_xml):
    """Add a sibling without duplicating note IDs, list labels, field/bookmark IDs or sections."""
    doc = source.ownerDocument
    new = doc.createElementNS(W,"w:p")
    base = next((c for c in children(source) if word(c,"pPr")),None)
    if base:
        props = doc.createElementNS(W,"w:pPr")
        for child in children(base):
            if child.namespaceURI == W and child.localName in {"pStyle","jc","spacing","ind","bidi","textDirection"}:
                props.appendChild(child.cloneNode(True))
        new.appendChild(props)
    equations = defaultdict(list)
    native = list(source.getElementsByTagNameNS(M,"oMath"))
    for elem, node in zip(original_xml.iter(MATH_NS+"oMath"), native):
        try:
            equations[r"\("+math_text(elem)+r"\)"].append(node)
        except ValueError:
            continue
    if equations:
        pattern = "("+"|".join(re.escape(x) for x in sorted(equations,key=len,reverse=True))+")"
        for chunk in re.split(pattern,target):
            if chunk in equations and equations[chunk]:
                new.appendChild(equations[chunk].pop(0).cloneNode(True))
            else:
                add_text(new,chunk)
    else:
        add_text(new,target)
    source.parentNode.insertBefore(new,source.nextSibling)


def keep_figure_captions(tree):
    def following(paragraph):
        node=paragraph.nextSibling
        while node and node.nodeType!=Node.ELEMENT_NODE:
            node=node.nextSibling
        return node if node and word(node,"p") else None
    def caption(paragraph):
        if paragraph is None:
            return False
        style=next(iter(paragraph.getElementsByTagNameNS(W,"pStyle")),None)
        return bool(style and re.search(r"caption|图题|图注",style.getAttributeNS(W,"val"),re.I))
    def keep(paragraph):
        props=next((c for c in children(paragraph) if word(c,"pPr")),None)
        if props is None:
            props=tree.createElementNS(W,"w:pPr")
            paragraph.insertBefore(props,paragraph.firstChild)
        flag=next((c for c in children(props) if word(c,"keepNext")),None)
        if flag is None:
            flag=tree.createElementNS(W,"w:keepNext")
            style=next((c for c in children(props) if word(c,"pStyle")),None)
            props.insertBefore(flag,style.nextSibling if style else props.firstChild)
        flag.setAttributeNS(W,"w:val","1")
    for para in tree.getElementsByTagNameNS(W,"p"):
        if para.getElementsByTagNameNS(W,"drawing"):
            first=following(para)
            if caption(first):
                keep(para)
                if caption(following(first)):
                    keep(first)


def publish(args):
    source, output = args.source, args.out
    report_path = output.with_suffix(".audit.json")
    if source.resolve() == output.resolve() or output.suffix.lower() != ".docx":
        raise ValueError("Choose a separate .docx destination.")
    source_hash = sha256(source.read_bytes()).hexdigest()
    if getattr(args,"styles",None):
        import json
        styles=json.loads(args.styles.read_text(encoding="utf-8-sig"))
    else:
        styles={}
    pairs = audited_pairs(args.ledger_dir,source_hash)
    if not isinstance(styles,dict) or not set(styles)<={p["id"] for p in pairs}:
        raise ValueError("Style mappings must use paragraph IDs from this audited ledger")
    by_part = defaultdict(dict)
    for pair in pairs:
        loc = pair["locator"]
        part, number = loc.get("part"),loc.get("paragraph")
        if part not in PARTS or not isinstance(number,int) or number<1 or number in by_part[part]:
            raise ValueError("Word publication needs unique original part/paragraph locators. See bilingual.md for split or merged units.")
        by_part[part][number] = pair
    output.parent.mkdir(parents=True,exist_ok=True)
    actions = []
    with TemporaryDirectory(dir=output.parent) as tmp:
        staged = Path(tmp)/"reader.docx"
        with ZipFile(source) as original, ZipFile(staged,"w") as result:
            result.comment = original.comment
            for info in original.infolist():
                data = original.read(info)
                if info.filename in by_part:
                    tree = minidom.parseString(data)
                    paragraphs = list(tree.getElementsByTagNameNS(W,"p"))
                    xml = list(ET.fromstring(data).iter("{"+W+"}p"))
                    depth = 0
                    for i,(para,elem) in enumerate(zip(paragraphs,xml),1):
                        field = depth > 0
                        for event in para.getElementsByTagNameNS(W,"fldChar"):
                            kind = event.getAttributeNS(W,"fldCharType")
                            depth = max(0,depth + (kind=="begin") - (kind=="end"))
                            field = True
                        pair = by_part[info.filename].get(i)
                        if not pair:
                            continue
                        if list(styled_parts(pair["source"])) != list(styled_parts(paragraph_content(elem)[0])):
                            raise ValueError("Original paragraph differs from the audited source at "+pair["id"])
                        unsafe = ancestor_names(para) & {"txbxContent","ins","del","moveFrom","moveTo","sdt"}
                        target = pair["translation"]
                        if pair["status"] != "checked" or not target or unsafe or field:
                            action = "source_retained_see_alignment"
                        elif target == pair["source"]:
                            action = "shared_literal"
                        else:
                            runs = ordinary_runs(para) if args.mode=="target" else []
                            if runs:
                                style = common_style(runs)
                                for run in runs:
                                    para.removeChild(run)
                                text_with_emphasis(para,target,runs,style,styles.get(pair["id"],[]))
                                action = "translated_in_place"
                            else:
                                insert_translation(para,target,elem)
                                action = "parallel" if args.mode=="parallel" else "retained_source_with_translation"
                        actions.append({"id":pair["id"],"part":info.filename,"paragraph":i,"action":action})
                    if any(a["part"]==info.filename and a["action"] in {"parallel","translated_in_place","retained_source_with_translation"} for a in actions):
                        keep_figure_captions(tree)
                        data = tree.toxml(encoding="utf-8")
                result.writestr(info,data)
        if len(actions) != len(pairs):
            raise ValueError("At least one audited paragraph locator is absent from the source package.")
        source_only = [r["id"] for r in actions if r["action"]=="source_retained_see_alignment"]
        kept = [r["id"] for r in actions if r["action"]=="retained_source_with_translation"]
        report = dict(status="partial" if source_only or kept else "checked",mode=args.mode,
                      output_sha256=sha256(staged.read_bytes()).hexdigest(),published_pairs_digest=digest(pairs),
                      source=source.name,sha256=source_hash,file=output.name,source_only=source_only,
                      source_alongside_translation=kept,scope="audited paragraphs; other Word objects retained from source",actions=actions)
        save(Path(tmp)/"report.json",report)
        staged.replace(output)
        (Path(tmp)/"report.json").replace(report_path)
    print(f"{len(actions)} Word anchors; {len(source_only)} source-only; {len(kept)} complex paragraphs retained beside translation")
    return 2 if source_only or kept else 0


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path)
    p.add_argument("--ledger-dir",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--mode",choices=("target","parallel"),default="target")
    p.add_argument("--styles",type=Path,help="Optional paragraph IDs mapped to reviewed source/target phrases for localized emphasis")
    try:
        return publish(p.parse_args())
    except (ValueError,KeyError,TypeError,OSError,BadZipFile,ET.ParseError) as exc:
        print(str(exc),file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
