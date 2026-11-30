"""Prepare case evidence and verify citations in the agent's finished answer."""
import argparse
import json
from pathlib import Path
import re
import sys
from evidence import entries
from parse_pdf import parse,save


def required_names(contract):
    if isinstance(contract,dict):
        if isinstance(contract.get("required"),list):
            return [x for x in contract["required"] if isinstance(x,str)]
        if isinstance(contract.get("properties"),dict): return list(contract["properties"])
        for key in ("required_fields","fields"):
            if key in contract: return required_names(contract[key])
        return [k for k in contract if k not in {"description","type","format","example","additionalProperties","title","$schema"}]
    if isinstance(contract,list):
        fields=[x if isinstance(x,str) else x.get("name",x.get("field")) if isinstance(x,dict) else None for x in contract]
        return [f for f in fields if isinstance(f,str)]
    return []


def prepare(args,case):
    args.out.mkdir(parents=True,exist_ok=True)
    result_path=args.out/"result.json"
    if result_path.exists():
        raise ValueError(f"Result already exists; use verify or choose a fresh --out: {result_path}")
    cid=case.get("case_id",case.get("id"))
    if cid is None: raise ValueError("Missing case_id: examine the supplied input schema.")
    contract=case.get("output_contract",{})
    draft={k:None for k in required_names(contract)}
    draft.update(case_id=cid,status="partial",sources=[],uncertainty=["Case questions await evidence review."],
                 change_records=[],documents=[])
    save(result_path,draft)
    inputs=args.pdf or sorted(p for p in args.case.parent.rglob("*") if p.is_file() and p.suffix.lower()==".pdf")
    for i,p in enumerate(dict.fromkeys(inputs),1):
        key=f"doc{i:02d}"
        target=args.out/"evidence"/key
        try:
            report=parse(p,target,previews=args.preview,budget=args.ocr_pages)
            draft["documents"].append({"document":key,"file":str(p.name),"sha256":report["sha256"],
                "status":report["status"],"ledger":str((target/"document.json").relative_to(args.out).as_posix()),
                "pages":len(report["pages"])})
        except Exception as exc:
            draft["documents"].append({"document":key,"file":p.name,"status":"unable_to_determine","reason":str(exc)[:300]})
        save(result_path,draft)
    if not inputs or not any(d.get("pages") for d in draft["documents"]):
        draft["status"]="unable_to_determine"
        draft["uncertainty"].append("No readable PDF found; check material paths and decoder diagnostics.")
    draft["change_records"].append({"action":"prepare evidence","input_count":len(inputs)})
    save(result_path,draft)
    print(f"Prepared {len(inputs)} input(s); read actual task and complete {result_path}")


def verify(args,case):
    result=json.loads((args.out/"result.json").read_text(encoding="utf8"))
    errors=[]
    if result.get("case_id")!=case.get("case_id",case.get("id")): errors.append("case_id mismatch")
    for key in required_names(case.get("output_contract",{})):
        if key not in result: errors.append(f"missing contract field {key}")
        elif result[key] is None and result.get("status") in ("success","成功"): errors.append(f"null required field {key}")
    catalog={}
    for d in result.get("documents",[]):
        if not d.get("ledger"): continue
        doc=json.loads((args.out/d["ledger"]).read_text(encoding="utf8"))
        catalog[d["document"]]={e["id"]:(p["page"],e) for p,e in entries(doc)}
        if doc["sha256"]!=d["sha256"]: errors.append(f'{d["document"]}: digest mismatch')
    for s in result.get("sources",[]):
        if not isinstance(s,dict): errors.append("source must be an object"); continue
        item=catalog.get(s.get("document"),{}).get(s.get("id"))
        if not item or item[0]!=s.get("page"): errors.append(f"unknown location {s.get('id')}"); continue
        e=item[1]
        if "bbox" in s and s["bbox"]!=e["bbox"]: errors.append(f"{e['id']}: bbox mismatch")
        if s.get("quote") and s["quote"] not in (e.get("text") or ""): errors.append(f"{e['id']}: quote mismatch")
    if result.get("status") in ("success","成功") and not result.get("sources"): errors.append("success without evidence")
    if result.get("status") in ("partial","unable_to_determine","refused") and not result.get("uncertainty"):
        errors.append("explain missing evidence")
    print(json.dumps({"valid":not errors,"errors":errors},ensure_ascii=False))
    return 1 if errors else 0


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["prepare","verify"])
    parser.add_argument("--case",type=Path,default=Path("/input/case.json"))
    parser.add_argument("--out",type=Path,default=Path("/app/output"))
    parser.add_argument("--pdf",type=Path,action="append")
    parser.add_argument("--preview",action="store_true")
    parser.add_argument("--ocr-pages",type=int,default=8)
    args=parser.parse_args()
    try:
        case=json.loads(args.case.read_text(encoding="utf-8-sig"))
        return prepare(args,case) if args.action=="prepare" else verify(args,case)
    except (ValueError,OSError,KeyError,TypeError) as exc:
        print(str(exc),file=sys.stderr);return 2


if __name__=="__main__":
    sys.exit(main())
