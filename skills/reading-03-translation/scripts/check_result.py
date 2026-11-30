"""Validate a case-specific result plus the sidecar bilingual evidence files."""
import argparse
import html
import re
from pathlib import Path
from ledger import load,digest
from case_output import inspect


def required_fields(contract):
    if isinstance(contract,list):
        return [k for item in contract for k in ([item] if isinstance(item,str) else
                [item.get("key") or item.get("name") or item.get("field")] if isinstance(item,dict) else []) if k]
    if not isinstance(contract,dict):
        return []
    if isinstance(contract.get("required"),list):
        return contract["required"]
    for k in ("required_fields","fields","properties"):
        value=contract.get(k)
        if isinstance(value,list):
            return required_fields(value)
        if isinstance(value,dict):
            return list(value)
    if contract.get("type") or any(k in contract for k in ("description","example","format","schema","artifacts")):
        return []
    return list(contract)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--case",type=Path,required=True)
    p.add_argument("--result",type=Path,required=True)
    p.add_argument("--ledger-dir",type=Path,required=True)
    args=p.parse_args()
    case,result=load(args.case),load(args.result)
    book=load(args.ledger_dir/"ledger.json")
    checked=load(args.ledger_dir/"audit.json")
    bilingual=load(args.ledger_dir/"bilingual.json")
    problems=inspect(case,result,args.result.resolve().parent)["errors"]
    pairs=bilingual["segments"]
    if checked.get("pairs_digest") and checked["pairs_digest"]!=digest(pairs):
        problems.append("Aligned passages changed after audit")
    edition=result.get("edition")
    if isinstance(edition,dict) and isinstance(edition.get("aligned_passages"),list):
        submitted=edition["aligned_passages"]
        if all(isinstance(r,dict) and "id" in r and "translation" in r for r in submitted):
            if [(r["id"],r["translation"]) for r in submitted]!=[(r["id"],r["translation"]) for r in pairs]:
                problems.append("Submitted aligned passages and reviewed translation differ")
            manuscript=edition.get("manuscript")
            if isinstance(manuscript,str) and ("\n" in manuscript or len(manuscript)>350):
                normalize=lambda t:" ".join(html.unescape(re.sub(r"<[^>]+>"," ",t)).split())
                rest=normalize(manuscript)
                for pair in pairs:
                    expected=normalize(pair["translation"])
                    if expected and expected in rest:
                        rest=rest.partition(expected)[2]
                    elif expected:
                        problems.append("The inline reading edition lost or changed passage "+pair["id"])
                        break
    if not case.get("case_id") or any(case["case_id"]!=v.get("case_id") for v in (result,book,checked,bilingual)):
        problems.append("case_id mismatch")
    contract=case.get("output_contract",{})
    fields=required_fields(contract)
    for pair in bilingual["segments"]:
        if not pair["locator"]:
            problems.append("Missing locator: "+pair["id"])
    if checked["issues"] and str(result.get("status","")).lower() in {"success","complete","completed","ok","成功"}:
        problems.append("Success claimed while audit findings remain")
    if not fields:
        print("No machine-readable required-field list. Compare task.md and output_contract manually.")
    for issue in problems:
        print(issue)
    print(f"{len(fields)} declared keys checked; {len(problems)} contract problems")
    return bool(problems)


if __name__=="__main__":
    raise SystemExit(main())
