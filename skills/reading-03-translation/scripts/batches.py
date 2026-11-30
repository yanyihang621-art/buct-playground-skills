"""Prepare bounded translation batches with source context and merge manually translated rows."""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import re
from ledger import digest,load,save


def source_key(row):
    loc=row["locator"]
    return loc.get("sha256"),loc.get("file") or loc.get("source")


def size(text):
    remainder,han_count=re.subn(r"[\u3400-\u9fff]"," ",text)
    return han_count+len(re.findall(r"[^\W_]+",remainder))


def issue(project,out,limit,context):
    book=load(project/"ledger.json");draft=load(project/"draft.json")
    if book["inventory_digest"]!=draft["inventory_digest"]:raise ValueError("Inventory and draft differ")
    entries=book["segments"];rows={r["id"]:r for r in draft["segments"]}
    batches=[];current=[];words=0
    for k,e in enumerate(entries):
        row=rows[e["id"]];count=max(1,size(e["source"]))
        if current and (words+count>limit or source_key(e)!=source_key(entries[current[-1]])):
            batches.append(current);current=[];words=0
        if row["translation"].strip() or e.get("source_issue"):
            if current:batches.append(current);current=[];words=0
            continue
        current.append(k);words+=count
    if current:batches.append(current)
    out.mkdir(parents=True,exist_ok=True)
    if any(out.glob("batch-*.json")):raise ValueError("Choose an empty batch destination so edited worksheets are preserved")
    for i,indices in enumerate(batches,1):
        scope=source_key(entries[indices[0]])
        def readonly(ind):
            e=entries[ind];return dict(id=e["id"],source=e["source"],locator=e["locator"],existing_draft=rows[e["id"]]["translation"])
        before=range(max(0,indices[0]-context),indices[0])
        after=range(indices[-1]+1,min(len(entries),indices[-1]+context+1))
        packet=dict(case_id=book["case_id"],inventory_digest=book["inventory_digest"],
                    target_language=book.get("target_language"),
                    context_before=[readonly(k) for k in before if source_key(entries[k])==scope],
                    context_after=[readonly(k) for k in after if source_key(entries[k])==scope],segments=[])
        for k in indices:
            e=entries[k];row=rows[e["id"]]
            packet["segments"].append(dict(id=e["id"],source=e["source"],masked=e["masked"],locks=e["locks"],
                locator=e["locator"],base=digest(row),translation=row["translation"],review=row.get("review",""),uncertainty=row.get("uncertainty","")))
        save(out/f"batch-{i:03}.json",packet)
    return len(batches)


@contextmanager
def draft_lock(folder):
    """The operating system releases the advisory lock even if a merge is interrupted."""
    import os
    path=folder/".translation-merge.lock"
    with path.open("a+b") as stream:
        stream.seek(0,2)
        if stream.tell()==0:stream.write(b"0");stream.flush()
        stream.seek(0)
        if os.name=="nt":
            import msvcrt
            msvcrt.locking(stream.fileno(),msvcrt.LK_LOCK,1)
            try:yield
            finally:stream.seek(0);msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            fcntl.flock(stream,fcntl.LOCK_EX)
            try:yield
            finally:fcntl.flock(stream,fcntl.LOCK_UN)


def merge(project,path):
    packet=load(path)
    with draft_lock(project):
        book=load(project/"ledger.json");draft=load(project/"draft.json")
        if packet["inventory_digest"]!=book["inventory_digest"] or draft["inventory_digest"]!=book["inventory_digest"]:
            raise ValueError("The source inventory or glossary changed; create a new worksheet")
        entries={e["id"]:e for e in book["segments"]};rows={r["id"]:r for r in draft["segments"]}
        changed=[];seen=set()
        for e in packet["segments"]:
            k=e["id"]
            if k in seen or k not in entries:raise ValueError("Worksheet includes a duplicate or unknown segment ID")
            seen.add(k)
            if any(e[field]!=entries[k][field] for field in ("source","locator","masked","locks")):
                raise ValueError("Worksheet source, location or protected markers changed: "+k)
            proposed={field:e.get(field,"") for field in ("translation","review","uncertainty")}
            if not all(isinstance(v,str) for v in proposed.values()):raise ValueError("Worksheet values must be text")
            if not proposed["translation"].strip():continue
            if all(rows[k].get(field,"")==v for field,v in proposed.items()):continue
            if digest(rows[k])!=e["base"]:raise ValueError("Draft already changed at "+k+"; reconcile both translations before merging")
            rows[k].update(proposed);changed.append(k)
        if changed:save(project/"draft.json",draft)
        return changed


if __name__=="__main__":
    main=argparse.ArgumentParser(description=__doc__);sub=main.add_subparsers(dest="cmd",required=True)
    p=sub.add_parser("prepare");p.add_argument("project",type=Path);p.add_argument("--out",required=True,type=Path)
    p.add_argument("--words",type=int,default=500);p.add_argument("--context",type=int,default=1)
    m=sub.add_parser("merge");m.add_argument("project",type=Path);m.add_argument("packet",type=Path)
    o=main.parse_args()
    try:
        if o.cmd=="prepare":
            if o.words<1 or o.context<0:main.error("Use a positive batch size and nonnegative context")
            print(issue(o.project,o.out,o.words,o.context),"batches")
        else:print(json.dumps(dict(updated=merge(o.project,o.packet)),ensure_ascii=False))
    except (OSError,ValueError,KeyError,TypeError) as exc:main.error(str(exc))
