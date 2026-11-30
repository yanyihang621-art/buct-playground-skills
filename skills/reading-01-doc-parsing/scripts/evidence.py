"""Find or inspect addressable evidence in a parsed document without loading a full ledger into the prompt."""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile

from parse_pdf import render


def entries(doc):
    for p in doc["pages"]:
        for line in p["lines"]:
            yield p,line
        for block in p.get("paragraphs",[]):
            yield p,block
        for t in p["tables"]:
            yield p,dict(**t,text=" | ".join(str(c["text"] or "") for c in t["cells"]),role="table")
            for c in t["cells"]:
                yield p,dict(**c,id=f'{t["id"]}-r{c["row"]}c{c["column"]}',role="cell")
        for im in p["images"]:
            yield p,dict(**im,text="",role="image_region")


def cell_context(page, cell):
    table_id = cell["id"].rsplit("-r", 1)[0]
    table = next(t for t in page["tables"] if t["id"] == table_id)
    row, col = cell["row"], cell["column"]
    context = {"table": table_id, "above": [], "left": [], "captions": []}
    for other in table["cells"]:
        r, c = other["row"], other["column"]
        if not other.get("text"):
            continue
        ref = {"id": f"{table_id}-r{r}c{c}", "text": other["text"]}
        if c <= col < c + (other.get("col_span") or 1) and r < row:
            context["above"].append(ref)
        if r <= row < r + (other.get("row_span") or 1) and c < col:
            context["left"].append(ref)
    context["captions"] = [{"id": c["line_id"], "text": c["text"]} for c in page.get("captions", [])
                           if c.get("nearby_region_id") == table_id]
    return context


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("ledger",type=Path); cli.add_argument("query",nargs="?",default="")
    cli.add_argument("--id"); cli.add_argument("--page",type=int); cli.add_argument("--limit",type=int,default=12)
    cli.add_argument("--pdf",type=Path); cli.add_argument("--crop",type=Path)
    args=cli.parse_args()
    doc=json.loads(args.ledger.read_text(encoding="utf8"))
    if args.crop and (not args.id or not args.pdf):
        cli.error("--crop needs --id and the original --pdf")
    if args.crop and hashlib.sha256(args.pdf.read_bytes()).hexdigest()!=doc["sha256"]:
        cli.error("PDF hash differs from ledger")
    n=0
    for p,e in entries(doc):
        if args.page and p["page"]!=args.page: continue
        if args.id and e["id"]!=args.id: continue
        if args.query.casefold() not in (e.get("text") or "").casefold(): continue
        fields={k:e[k] for k in ("id","role","text","bbox","section_path","row","column","row_span","col_span") if k in e}
        if args.id and e.get("role") == "cell":
            fields["table_context"] = cell_context(p, e)
        print(json.dumps({"page":p["page"],**fields},ensure_ascii=False))
        if args.crop:
            from PIL import Image
            with tempfile.TemporaryDirectory() as tmp:
                raster=Path(tmp)/"page.png"; render(args.pdf,p["page"],raster,180)
                with Image.open(raster) as im:
                    sx,sy=im.width/p["width"],im.height/p["height"]
                    x,y,r,b=e["bbox"]; rect=(max(0,int((x-5)*sx)),max(0,int((y-5)*sy)),
                        min(im.width,round((r+5)*sx)),min(im.height,round((b+5)*sy)))
                    args.crop.parent.mkdir(parents=True,exist_ok=True)
                    im.crop(rect).save(args.crop)
        n+=1
        if n>=args.limit: break
    if args.id and not n: cli.error("Unknown evidence id or page mismatch")


if __name__=="__main__":
    main()
