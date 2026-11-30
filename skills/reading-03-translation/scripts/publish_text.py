"""Write a continuous Markdown or text translation at the audited source ranges."""
from hashlib import sha256
from pathlib import Path
import argparse
import os
import re
import sys
import tempfile

from ledger import audited_pairs, digest, save


def table_signature(text):
    rows=text.splitlines()
    if len(rows)<2 or not any(re.fullmatch(r"[ |:\-\t]+",row) and "|" in row and "---" in row for row in rows):
        return []
    result=[]
    for row in rows:
        # Omit escaped delimiters and delimiters inside a simple inline code span.
        parts=re.sub(r"(`+).*?\1", "",row.strip()).strip("|")
        result.append((len(re.split(r"(?<!\\)\|",parts)),bool(re.fullmatch(r"[ |:\-\t]+",row) and "---" in row)))
    return result


def publish(args):
    raw=args.source.read_bytes()
    source_hash=sha256(raw).hexdigest()
    if args.source.suffix.lower() not in {".md",".txt",".text"} or args.out.suffix.lower()!=args.source.suffix.lower() or args.source.resolve()==args.out.resolve():
        raise ValueError("Choose an original Markdown/text file and a separate destination with its extension.")
    pairs=audited_pairs(args.ledger_dir,source_hash)
    text=raw.decode("utf-8-sig")
    lines=text.splitlines(keepends=True)
    edits=[]; partial=[]
    for pair in pairs:
        bounds=pair["locator"].get("lines",[])
        if len(bounds)!=2 or not all(type(i) is int for i in bounds) or not (1<=bounds[0]<=bounds[1]<=len(lines)):
            raise ValueError("Missing original line range for "+pair["id"])
        a,b=bounds[0]-1,bounds[1]
        old="\n".join(line.rstrip("\r\n") for line in lines[a:b])
        if old!=pair["source"]:
            raise ValueError("Original line range differs from the ledger: "+pair["id"])
        new=pair["translation"]
        reason=None
        if not new or pair["status"]!="checked":
            reason="unresolved translation"
        if args.source.suffix.lower()==".md":
            heading=re.match(r"^( {0,3}#{1,6})\s+",old)
            if heading:
                new=heading[1]+" "+re.sub(r"^ {0,3}#{1,6}\s+","",new)
            if table_signature(old)!=table_signature(new):
                reason="translated table has different rows, columns or separator"
        line_ending=next((m[0] for line in lines[a:b] if (m:=re.search(r"\r\n|\n|\r",line))),"\n")
        final_ending=re.search(r"(?:\r\n|\n|\r)$",lines[b-1])
        repl=new.replace("\r\n","\n").replace("\r","\n").replace("\n",line_ending)+(final_ending[0] if final_ending else "")
        if reason:
            partial.append({"id":pair["id"],"lines":bounds,"reason":reason})
        edits.append((a,b,"".join(lines[a:b]) if reason else repl))
    ordered=sorted(edits)
    if any(b>a2 for (a,b,_),(a2,b2,_) in zip(ordered,ordered[1:])):
        raise ValueError("Source ranges overlap. Review merged/split segments against the original.")
    for a,b,val in reversed(ordered):
        lines[a:b]=[val]
    result="".join(lines).encode("utf-8")
    if raw.startswith(b"\xef\xbb\xbf"):
        result=b"\xef\xbb\xbf"+result
    args.out.parent.mkdir(exist_ok=True,parents=True)
    with tempfile.NamedTemporaryFile(dir=args.out.parent,delete=False) as f:
        f.write(result)
    os.replace(f.name,args.out)
    save(args.out.with_suffix(".audit.json"),{"status":"partial" if partial else "checked","source_sha256":source_hash,
         "output_sha256":sha256(result).hexdigest(),"published_pairs_digest":digest(pairs),
         "source":args.source.name,"file":args.out.name,"source_ranges":len(pairs),"source_retained":partial,
         "linked_material":"Preserve the source-relative asset layout when moving a Markdown manuscript."})
    return 2 if partial else 0


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path);p.add_argument("--ledger-dir",required=True,type=Path);p.add_argument("--out",required=True,type=Path)
    try:
        sys.exit(publish(p.parse_args()))
    except (OSError,ValueError,KeyError,TypeError) as err:
        p.exit(1,str(err)+"\n")
