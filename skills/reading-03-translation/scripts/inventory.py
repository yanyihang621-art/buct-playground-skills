"""Create an editable paragraph inventory from PDF, DOCX, Markdown or UTF-8 text."""
import argparse
import hashlib
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile

from ledger import save


def selected(page, bounds):
    return not bounds or bounds[0] <= page <= bounds[1]


def extract_pdf(path, bounds):
    if shutil.which("pdftotext"):
        command = ["pdftotext", "-bbox-layout", "-enc", "UTF-8"]
        if bounds:
            command += ["-f", str(bounds[0]), "-l", str(bounds[1])]
        result = subprocess.run(command + [str(path), "-"], capture_output=True, timeout=160)
        if result.returncode:
            raise ValueError(result.stderr.decode("utf-8","replace")[:500])
        root=ET.fromstring(result.stdout)
        for page_no,p in enumerate(root.findall(".//{*}page"),bounds[0] if bounds else 1):
            count=0
            for b in p.findall(".//{*}block"):
                lines=[" ".join(w.text or "" for w in line.findall("{*}word")) for line in b.findall("{*}line")]
                text="\n".join(lines).strip()
                if text:
                    count+=1
                    yield text,dict(page=page_no,block=count,bbox_pt=[float(b.get(k)) for k in ("xMin","yMin","xMax","yMax")],origin="top-left"),""
            if not count:
                yield "",dict(page=page_no),"Empty text layer. Inspect rendered page or OCR this page."
        return
    try:
        from pdfminer.high_level import extract_pages
        from pdfminer.layout import LAParams, LTTextContainer
    except ImportError as exc:
        raise ValueError("PDF needs Poppler pdftotext or pdfminer.six. Use an anchored manual transcript if offline.") from exc
    for n,p in enumerate(extract_pages(str(path),laparams=LAParams(detect_vertical=True)),1):
        if not selected(n,bounds):
            continue
        count=0
        for obj in p:
            if isinstance(obj,LTTextContainer) and obj.get_text().strip():
                count+=1
                yield obj.get_text().strip(),dict(page=n,block=count,bbox_pt=[round(v,2) for v in (obj.x0,p.height-obj.y1,obj.x1,p.height-obj.y0)],origin="top-left"),""
        if not count:
            yield "",dict(page=n),"No extractable text. Inspect the page image."


def extract_text(path):
    lines=path.read_text(encoding="utf-8-sig").splitlines()
    start=0
    for i,line in enumerate(lines+[""]):
        if not line.strip() or line.lstrip().startswith("#"):
            if i>start:
                yield "\n".join(lines[start:i]),dict(lines=[start+1,i]),""
            if line.strip():
                yield line,dict(lines=[i+1,i+1]),""
            start=i+1


MATH_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"

def math_text(node):
    tag = node.tag.rsplit("}",1)[-1]
    def part(name):
        child = node.find(MATH_NS+name)
        if child is None:
            raise ValueError("missing "+name)
        return math_text(child)
    if tag == "t":
        return node.text or ""
    if tag in {"oMath","r","e","sub","sup","num","den","deg"}:
        return "".join(math_text(c) for c in node if not c.tag.rsplit("}",1)[-1].endswith("Pr"))
    if tag == "f":
        return r"\frac{"+part("num")+"}{"+part("den")+"}"
    if tag in {"sSub","sSup","sSubSup"}:
        base = "{"+part("e")+"}"
        if tag in {"sSub","sSubSup"}:
            base += "_{"+part("sub")+"}"
        if tag in {"sSup","sSubSup"}:
            base += "^{"+part("sup")+"}"
        return base
    if tag == "rad":
        degree = part("deg") if node.find(MATH_NS+"deg") is not None else ""
        return r"\sqrt"+("["+degree+"]" if degree else "")+"{"+part("e")+"}"
    raise ValueError("unsupported Office Math structure: "+tag)

def paragraph_content(paragraph):
    chunks, issues = [], []
    def visit(node):
        tag = node.tag.rsplit("}",1)[-1]
        if node is not paragraph and tag == "p":
            return
        if node.tag==MATH_NS+"oMath":
            try:
                expr = math_text(node)
                if not expr.strip():
                    raise ValueError("empty equation")
                chunks.append(r"\("+expr+r"\)")
            except ValueError as exc:
                chunks.append("[Office Math]")
                issues.append(str(exc)+"; inspect the equation in the original paragraph.")
        elif tag == "r" and node.tag.startswith("{http://schemas.openxmlformats.org/wordprocessingml/"):
            ns=node.tag[:-1]
            vert=node.find(ns+"rPr/"+ns+"vertAlign")
            start=len(chunks)
            for child in node:
                visit(child)
            align=vert.get(ns+"val") if vert is not None else None
            if align in {"superscript","subscript"}:
                plain="".join(chunks[start:])
                glyphs="⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁼⁽⁾" if align=="superscript" else "₀₁₂₃₄₅₆₇₈₉₊₋₋₌₍₎"
                symbols="0123456789+-−=()"
                if plain and all(c in symbols for c in plain):
                    chunks[start:]=[plain.translate(str.maketrans(symbols,glyphs))]
                elif plain:
                    mark="^" if align=="superscript" else "_"
                    escaped="".join({"\\":r"\backslash ","{":r"\{","}":r"\}"}.get(c,c) for c in plain)
                    chunks[start:]=[r"\({}"+mark+"{"+escaped+r"}\)"]
        elif tag in {"t","tab","br","cr"}:
            chunks.append((node.text or "") if tag=="t" else "\t" if tag=="tab" else "\n")
        elif tag not in {"del","moveFrom"}:
            for child in node:
                visit(child)
    visit(paragraph)
    return "".join(chunks), " ".join(dict.fromkeys(issues))

def extract_docx(path):
    ns={"w":"http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with ZipFile(path) as archive:
        for part in ["word/document.xml","word/footnotes.xml","word/endnotes.xml"]:
            if part not in archive.namelist():
                continue
            tree=ET.fromstring(archive.read(part))
            parent = {child: node for node in tree.iter() for child in node}
            tables = {node: i for i, node in enumerate(tree.findall(".//w:tbl", ns), 1)}
            for n,p in enumerate(tree.findall(".//w:p",ns),1):
                loc = dict(part=part, paragraph=n)
                ancestor = p
                while ancestor in parent:
                    if ancestor.tag.endswith("}tc"):
                        row = parent[ancestor]
                        table = parent.get(row)
                        if table in tables:
                            cells = row.findall("w:tc", ns)
                            loc.update(table=tables[table], row=table.findall("w:tr", ns).index(row)+1,
                                       cell=cells.index(ancestor)+1)
                            first=table.find("w:tr",ns)
                            header=first.findall("w:tc",ns) if first is not None else []
                            titles=[" ".join("".join(t.itertext()).split()).casefold() for t in header]
                            semantic_header=(row.find("w:trPr/w:tblHeader",ns) is not None or
                                             loc["row"]==1 and any(t in {"symbol","name","unit","quantity","value","符号","单位","名称","symbole","unité"} for t in titles))
                            loc["kind"]="table_header" if semantic_header else "table_cell"
                            if loc["row"]>1 and loc["cell"]<=len(titles):
                                loc["column_label"]=titles[loc["cell"]-1]
                            span=ancestor.find("w:tcPr/w:gridSpan",ns)
                            if span is not None:
                                loc["colspan"]=span.get("{"+ns["w"]+"}val","1")
                        break
                    ancestor = parent[ancestor]
                text,issue = paragraph_content(p)
                refs = [node.get("{"+ns["w"]+"}id") for node in p.iter()
                        if node.tag.rsplit("}",1)[-1] in {"footnoteReference","endnoteReference"}]
                if refs:
                    loc["note_refs"] = refs
                note = next((a for a in (parent.get(p),) if a is not None and
                             a.tag.rsplit("}",1)[-1] in {"footnote","endnote"}), None)
                if note is not None:
                    loc["note_id"] = note.get("{"+ns["w"]+"}id")
                if text.strip():
                    yield text,loc,issue


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("files",nargs="+",type=Path)
    cli.add_argument("--case-id",required=True)
    cli.add_argument("--target",required=True)
    cli.add_argument("--out",required=True,type=Path)
    cli.add_argument("--pages",help="Inclusive physical PDF pages, e.g. 3:5; use for one PDF")
    cli.add_argument("--references",action="store_true",help="Include JATS bibliography text when the requested range includes it")
    args=cli.parse_args()
    if args.out.exists():
        cli.error("Inventory already exists. Use a new path to preserve edits.")
    limits=None
    if args.pages:
        if len(args.files)!=1 or args.files[0].suffix.lower()!=".pdf" or not re.fullmatch(r"[1-9]\d*:[1-9]\d*",args.pages):
            cli.error("--pages needs one PDF and a positive range")
        limits=list(map(int,args.pages.split(":")))
        if limits[1]<limits[0]:
            cli.error("Reversed page range")
    rows=[]
    for index,file in enumerate(args.files,1):
        suffix=file.suffix.lower()
        ident=f"d{index}"
        try:
            sha=hashlib.sha256(file.read_bytes()).hexdigest()
            if suffix==".pdf":
                records=extract_pdf(file,limits)
            elif suffix==".docx":
                records=extract_docx(file)
            elif suffix in {".xml",".jats",".nxml"}:
                from jats import extract
                records=extract(file,args.references)
            elif suffix in {".txt",".md",".text"}:
                records=extract_text(file)
            else:
                raise ValueError("Unsupported input: read and transcribe the requested material with a field/page locator.")
            before=len(rows)
            for i,(source,loc,issue) in enumerate(records,1):
                loc.update(file=file.name,sha256=sha)
                row=dict(id=f"{ident}-{i:04}",source=source,locator=loc,kind=loc.pop("kind","paragraph"))
                if issue:
                    row["source_issue"]=issue
                rows.append(row)
            if len(rows)==before:
                raise ValueError("No text in the requested range")
        except Exception as err:
            rows.append(dict(id=ident+"-issue",source="",locator={"file":file.name},
               source_issue=f"{type(err).__name__}: {err}",kind="unreadable"))
    save(args.out,dict(case_id=args.case_id,target_language=args.target,glossary=[],segments=rows))
    print(f"{len(rows)} units; {sum('source_issue' in r for r in rows)} source issues")


if __name__=="__main__":
    main()
