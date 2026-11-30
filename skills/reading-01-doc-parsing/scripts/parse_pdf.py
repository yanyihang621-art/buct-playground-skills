"""Extract a page-anchored ledger from an actual PDF; coordinates are top-left points."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET

from layout import aligned_tables, classify, group_lines, median


def save(path, value):
    tmp = path.with_suffix(path.suffix+".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def command(args, timeout=45):
    run = subprocess.run([str(a) for a in args], capture_output=True, timeout=timeout)
    if run.returncode:
        raise ValueError(run.stderr.decode("utf-8","replace").strip()[:480] or f"tool exit {run.returncode}")
    return run.stdout


def box(seq):
    return [round(float(v),2) for v in seq]


def new_page(n,w,h):
    return dict(page=n,width=round(float(w),2),height=round(float(h),2),lines=[],tables=[],
                images=[],warnings=[],method=None)


def ruled_tables(page,n):
    tables = []
    for t in page.find_tables():
        if len(t.rows) < 2 or max(len(r.cells) for r in t.rows) < 2:
            continue
        grid, cells = t.extract(), []
        xs = sorted({round(v,2) for b in t.cells for v in (b[0],b[2])})
        ys = sorted({round(v,2) for b in t.cells for v in (b[1],b[3])})
        for ri,row in enumerate(t.rows):
            for ci,b in enumerate(row.cells):
                if b is None:
                    continue
                x0,y0,x1,y1=box(b)
                cells.append(dict(row=ys.index(y0)+1,column=xs.index(x0)+1,
                                  row_span=ys.index(y1)-ys.index(y0),col_span=xs.index(x1)-xs.index(x0),
                                  bbox=[x0,y0,x1,y1],text=grid[ri][ci]))
        tables.append(dict(id=f"p{n:03d}-t{len(tables)+1:02d}",bbox=box(t.bbox),rows=grid,cells=cells,
                           basis="intersecting vector rules; null row slots can be covered by a spanning cell"))
    return tables


def plumber_pages(path):
    import pdfplumber
    output=[]
    with pdfplumber.open(path) as doc:
        for n,p in enumerate(doc.pages,1):
            rec=new_page(n,p.width,p.height)
            rec["method"]="pdfplumber"
            # CropBox/MediaBox origins can be nonzero. pdfplumber uses its page bbox as frame.
            ox,oy=p.bbox[:2]
            try:
                rec["tables"]=ruled_tables(p,n)
            except (ValueError,IndexError,TypeError) as e:
                rec["warnings"].append("Table grid uncertain: "+str(e)[:180])
            for t in rec["tables"]:
                for obj in [t,*t["cells"]]:
                    b=obj["bbox"]; obj["bbox"]=box([b[0]-ox,b[1]-oy,b[2]-ox,b[3]-oy])
            for im in p.images:
                rec["images"].append({"id":f'p{n:03d}-im{len(rec["images"])+1:02d}',
                    "bbox":box([im["x0"]-ox,im["top"]-oy,im["x1"]-ox,im["bottom"]-oy])})
            words=[]
            try:
                ptext=p.dedupe_chars()
                raw=ptext.extract_words(x_tolerance=2,y_tolerance=3,return_chars=True)
            except TypeError:
                raw=p.extract_words(x_tolerance=2,y_tolerance=3)
            for w in raw:
                chars=w.get("chars",[])
                b=box([w["x0"]-ox,w["top"]-oy,w["x1"]-ox,w["bottom"]-oy])
                token={"text":w["text"],"bbox":b,"size":round(median([c["size"] for c in chars],b[3]-b[1]),2)}
                # Retain font runs and baseline offsets even for small index glyphs.
                groups=[]
                for c in chars:
                    key=(round(c["size"],2),c.get("fontname",""),round(c["bottom"]-oy,1))
                    if not groups or groups[-1][0]!=key:
                        groups.append((key,[]))
                    groups[-1][1].append(c)
                if len(groups)>1 or not w.get("upright",True):
                    token["glyph_runs"]=[{"text":"".join(c["text"] for c in cs),"size":k[0],"font":k[1],
                        "bottom":k[2],"bbox":box([min(c["x0"] for c in cs)-ox,min(c["top"] for c in cs)-oy,
                        max(c["x1"] for c in cs)-ox,max(c["bottom"] for c in cs)-oy])} for k,cs in groups]
                words.append(token)
            rec["lines"]=group_lines(words,p.width,rec["tables"])
            output.append(rec)
            p.close()
    return output


def poppler_pages(path):
    blob=command(["pdftotext","-bbox-layout","-enc","UTF-8",path,"-"],100)
    # Some embedded fonts map a glyph into an XML-forbidden control or an
    # illegal numeric character reference. Preserve that position as unknown.
    xml=blob.decode("utf-8","replace")
    xml=re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]","\ufffd",xml)
    def legal_ref(match):
        val=int(match[1][1:],16) if match[1].startswith("x") else int(match[1])
        return match[0] if val in (9,10,13) or 32<=val<=0xd7ff or 0xe000<=val<=0xfffd or 0x10000<=val<=0x10ffff else "\ufffd"
    xml=re.sub(r"&#(x[0-9a-fA-F]+|[0-9]+);",legal_ref,xml)
    root=ET.fromstring(xml); pages=[]
    for n,p in enumerate(root.findall(".//{*}page"),1):
        rec=new_page(n,p.get("width"),p.get("height")); rec["method"]="poppler-bbox"
        words=[]
        for w in p.findall(".//{*}word"):
            b=box([w.get(k) for k in ["xMin","yMin","xMax","yMax"]])
            words.append({"text":"".join(w.itertext()),"bbox":b,"size":round(b[3]-b[1],2)})
        rec["lines"]=group_lines(words,rec["width"],[])
        rec["warnings"].append("Word boxes available; vector rules, font runs and image inventory unavailable in this backend.")
        pages.append(rec)
    return pages


def render(path, page, out, dpi=120):
    if shutil.which("pdftoppm"):
        command(["pdftoppm","-f",page,"-l",page,"-r",dpi,"-singlefile","-png",path,out.with_suffix("")],65)
    else:
        import pdfplumber
        with pdfplumber.open(path) as doc:
            doc.pages[page-1].to_image(resolution=dpi,force_mediabox=True).original.save(out)


def ocr_page(path, rec, dest, lang):
    import csv,io
    n=rec["page"]; img=dest/f"p{n:03d}-ocr.png"
    render(path,n,img,200)
    available=command(["tesseract","--list-langs"]).decode("utf8","replace").splitlines()
    selected="+".join(x for x in lang.split("+") if x in available)
    if not selected:
        raise ValueError("No requested OCR language pack installed: "+lang)
    data=command(["tesseract",img,"stdout","-l",selected,"--psm","3","tsv"],65)
    with img.open("rb") as source:
        width,height=struct.unpack(">II",source.read(24)[16:24])
        sx,sy=rec["width"]/width,rec["height"]/height
    words=[]
    for row in csv.DictReader(io.StringIO(data.decode("utf8","replace")),delimiter="\t",quoting=csv.QUOTE_NONE):
        if row["level"]!="5" or not (row.get("text") or "").strip(): continue
        x,y,w,h=(int(row[k]) for k in ("left","top","width","height"))
        words.append(dict(text=row["text"],bbox=box([x*sx,y*sy,(x+w)*sx,(y+h)*sy]),size=round(h*sy,2),
                          confidence=round(float(row["conf"]),1)))
    if not words:
        raise ValueError("OCR produced no words")
    if rec["lines"]:
        rec["native_lines_before_ocr"]=rec["lines"]
    rec["lines"]=group_lines(words,rec["width"],rec["tables"])
    rec["method"] += "+tesseract:"+selected
    rec["ocr_image"]=img.name
    rec["warnings"].append("OCR transcription; verify numeric signs, subscripts, and low-confidence words against the page image.")


def preview(path, rec, dest):
    n=rec["page"]; original=dest/f"p{n:03d}-source.png"; overlay=dest/f"p{n:03d}-order.png"
    render(path,n,original)
    rec["source_image"]=original.name
    from PIL import Image,ImageDraw
    with Image.open(original) as src:
        im=src.convert("RGB")
    sx,sy=im.width/rec["width"],im.height/rec["height"]
    d=ImageDraw.Draw(im)
    for i,line in enumerate(rec["lines"],1):
        x,y,r,b=line["bbox"]; coords=(round(x*sx),round(y*sy),round(r*sx),round(b*sy))
        color="#a0522d" if line["role"].startswith("running_") else "#00798c"
        d.rectangle(coords,outline=color,width=1)
        d.text((max(0,coords[0]-19),coords[1]),str(i),fill=color)
    for t in rec["tables"]:
        for cell in t["cells"]:
            x,y,r,b=cell["bbox"]; d.rectangle((x*sx,y*sy,r*sx,b*sy),outline="#ad3c70",width=2)
    im.save(overlay);rec["source_image"]=original.name;rec["order_overlay"]=overlay.name


def front_matter(page):
    """Expose verifiable title/byline candidates in the title-to-abstract region."""
    fields={k:[] for k in ("title","authors","affiliations","contact","unclassified_byline")}
    lines=[l for l in page["lines"] if not l["role"].startswith("running_")]
    title_indices=[i for i,l in enumerate(lines) if l["role"]=="title"]
    for i,l in enumerate(lines):
        text=l["text"].strip()
        def item():
            return {"id":l["id"],"page":page["page"],"bbox":l["bbox"],"text":l["text"]}
        if l["role"]=="title":
            fields["title"].append(item())
            continue
        if (l["role"]=="heading" or re.match(r"^(?:abstract\b|summary\b|keywords\b|摘要|引言|关键词)",text,re.I)
                or l["bbox"][1]>page["height"]*0.48):
            if not title_indices or i>title_indices[0]:
                break
        if title_indices and i<=title_indices[-1]:
            continue
        if re.match(r"^(?:authors?\b|by\b|作者)\s*[:：]?",text,re.I):
            fields["authors"].append(item())
        elif re.search(r"[\w.+-]+@[\w.-]+|corresponding author|通讯作者",text,re.I):
            fields["contact"].append(item())
        elif re.search(r"\b(?:university|institute|department|laborator(?:y|ies)|faculty|school of)\b|大学|研究所|实验室|学院",text,re.I):
            fields["affiliations"].append(item())
        elif title_indices and l["role"]=="body":
            fields["unclassified_byline"].append(item())
    return fields

def parse(path, dest, *, backend="auto", ocr="auto", lang="chi_sim+eng", previews=False, budget=8):
    dest.mkdir(parents=True,exist_ok=True)
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    report={"schema":"paper-layout-reader/1","input":path.name,"sha256":digest,
            "coordinates":"PDF points, origin top-left; page is physical and 1-based",
            "status":"unable_to_determine","pages":[],"warnings":[]}
    for method,fn in [("pdfplumber",plumber_pages),("poppler",poppler_pages)]:
        if backend not in ("auto",method): continue
        try:
            report["pages"]=fn(path)
            if not report["pages"]: raise ValueError("no pages")
            break
        except Exception as e:
            report["warnings"].append(f"{method}: {type(e).__name__} {str(e)[:300]}")
    pages=report["pages"]; ocr_count=0
    for p in pages:
        text="".join(l["text"] for l in p["lines"])
        bad=text.count("\ufffd")+sum(len(m[0]) for m in re.finditer(r"\(cid:\d+\)",text))
        needs=not text.strip() or (bad and bad/max(1,len(text))>.04) or (len(text)<24 and p["images"])
        if needs:
            p["warnings"].append("Sparse or undecodable native text; inspect original page.")
            if ocr=="auto" and shutil.which("tesseract") and ocr_count<budget:
                ocr_count+=1
                try: ocr_page(path,p,dest,lang)
                except Exception as e: p["warnings"].append("OCR unavailable: "+str(e)[:220])
            p["needs_review"]=True
        for line in p["lines"]:
            if re.search(r"\(cid:\d+\)|\ufffd|[\x00-\x08\x0b\x0c\x0e-\x1f]",line["text"]):
                line["uncertainty"]="Unmapped glyph; inspect these coordinates against the source image."
        if any(l.get("uncertainty") for l in p["lines"]):
            p["needs_review"]=True
            p["warnings"].append("One or more lines contain unmapped glyphs; their boxes are flagged in the ledger.")
        aligned_tables(p)
    classify(pages)
    if pages:
        report["front_matter"]=front_matter(pages[0])
    for p in pages:
        if previews or p.get("needs_review"):
            try: preview(path,p,dest)
            except Exception as e: p["warnings"].append("Preview unavailable: "+str(e)[:220])
    usable=any(p["lines"] for p in pages)
    report["status"]=("partial" if any(p.get("needs_review") for p in pages) else "success") if usable else "unable_to_determine"
    save(dest/"document.json",report)
    markdown=[f"# {path.name}","",f"SHA-256: {digest}"]
    for p in pages:
        markdown+=["",f'## Page {p["page"]}',""]
        for l in p["lines"]:
            if not l["role"].startswith("running_"):
                markdown.append(f'[{l["id"]} · {l["role"]}] {l["text"]}  ')
        for t in p["tables"]:
            markdown+=["",f'[{t["id"]}]',*(str(r) for r in t["rows"])]
        markdown += ["",*("> "+w for w in p["warnings"])]
    (dest/"reading.md").write_text("\n".join(markdown),encoding="utf-8")
    return report


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("pdf",type=Path); cli.add_argument("--out",type=Path,required=True)
    cli.add_argument("--backend",choices=["auto","pdfplumber","poppler"],default="auto")
    cli.add_argument("--ocr",choices=["auto","never"],default="auto"); cli.add_argument("--lang",default="chi_sim+eng")
    cli.add_argument("--preview",action="store_true"); cli.add_argument("--ocr-pages",type=int,default=8)
    a=cli.parse_args()
    if not a.pdf.is_file(): cli.error("Input file missing: "+str(a.pdf))
    result=parse(a.pdf,a.out,backend=a.backend,ocr=a.ocr,lang=a.lang,previews=a.preview,budget=a.ocr_pages)
    print(json.dumps({"status":result["status"],"pages":len(result["pages"]),"output":str(a.out/"document.json")},ensure_ascii=False))
    sys.exit(2 if result["status"]=="unable_to_determine" else 0)
