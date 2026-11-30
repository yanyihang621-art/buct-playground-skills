"""Original interface example and mutation checks. No official cases or services."""
import argparse
import copy
from hashlib import sha256
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from ledger import audit, load, prepare, save


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    out=args.out
    if out.exists() and any(out.iterdir()):
        parser.error("Use an empty example output directory.")
    out.mkdir(parents=True,exist_ok=True)
    texts=["Only the calibrated sensors reached 12.0 mV; the control sensors remained at 3.0 mV [4].",
           "The drift may depend on temperature. The equation $V=IR$ does not establish causality."]
    rows=[dict(id=f"ex-{n}",source=t,locator={"file":"original-demo.txt","paragraph":n},kind="paragraph")
          for n,t in enumerate(texts,1)]
    sample=out/"original-demo.txt"
    sample.write_text("\n\n".join(texts),encoding="utf-8")
    source_hash=sha256(sample.read_bytes()).hexdigest()
    for row in rows:
        row["locator"]["sha256"]=source_hash
    rows[0]["bindings"]=[dict(label="已校准传感器",value="12.0",side="after"),
                          dict(label="对照传感器",value="3.0",side="after")]
    book=dict(case_id="interface-example",target_language="zh-CN",segments=rows,glossary=[
        dict(source="calibrated sensors",target="已校准传感器"),dict(source="control sensors",target="对照传感器"),
        dict(source="drift",target="漂移")])
    save(out/"inventory.json",book)
    opts=SimpleNamespace(inventory=out/"inventory.json",out=out)
    prepare(opts)
    records=load(out/"ledger.json")["segments"]
    draft=load(out/"draft.json")
    tokens=[{l["source"]:l["marker"] for l in r["locks"]} for r in records]
    a,b=tokens
    draft["segments"][0].update(translation=f"只有{a['calibrated sensors']}达到{a['12.0 mV']}；{a['control sensors']}仍为{a['3.0 mV']}{a['[4]']}。",
        review="only 修饰已校准组；12.0 mV 属于已校准组，3.0 mV 属于对照组。")
    draft["segments"][1].update(translation=f"{b['drift']}可能随温度而变。方程 {b['$V=IR$']} 无法确立因果关系。",
        review="may 保留推测，does not establish 保留否定，公式逐字核对。")
    for label in ["clean","omission","swapped","missing_formula","duplicate_citation","missing_review","extra_number"]:
        changed=copy.deepcopy(draft)
        first,second=changed["segments"]
        if label=="omission":
            changed["segments"].pop()
        elif label=="swapped":
            first["translation"]=first["translation"].replace(a["12.0 mV"],"TEMP").replace(a["3.0 mV"],a["12.0 mV"]).replace("TEMP",a["3.0 mV"])
        elif label=="missing_formula":
            second["translation"]=second["translation"].replace(b["$V=IR$"],"V/R")
        elif label=="duplicate_citation":
            first["translation"]+=a["[4]"]
        elif label=="missing_review":
            second["review"]=""
        elif label=="extra_number":
            second["translation"]+=" 99"
        save(out/"draft.json",changed)
        rc=audit(opts)
        observed={i["kind"] for i in load(out/"audit.json")["issues"]}
        expected={"clean":None,"omission":"missing_translation","swapped":"entity_value_binding",
            "missing_formula":"lock_mismatch","duplicate_citation":"lock_mismatch",
            "missing_review":"semantic_review_pending","extra_number":"numeric_difference"}[label]
        if (label=="clean" and (rc or observed)) or (label!="clean" and (rc!=2 or expected not in observed)):
            raise RuntimeError(f"{label}: {observed}")
        print(f"PASS {label}")
    save(out/"draft.json",draft)
    audit(opts)
    print("Restored clean bilingual example. Mutation checks are diagnostic tests, not benchmark scores.")


if __name__=="__main__":
    main()
