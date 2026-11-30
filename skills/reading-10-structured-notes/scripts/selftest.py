"""Runnable example with deliberately broken evidence and denominator checks."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from notes import check, render
from source_index import index
from check_case import check as check_case


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        paper=root/"toy.md"
        paper.write_text("# Observation\n\nEight sensors were screened. Six sensors passed calibration.\n\n# Response\n\nFive of six calibrated sensors stayed within 2 mV.\n",encoding="utf-8")
        data=index([paper])
        a,b=data["blocks"]
        note={"id":"R1","section":b["section"],"kind":"finding","claim":"Five of six calibrated sensors stayed within 2 mV.",
              "conditions":"Only calibrated sensors","evidence":[{"anchor":b["id"],"quote":b["text"]}],"status":"supported","tags":["calibration"]}
        book={"case_id":"demo","title":"Sensor note","notes":[note]}
        assert check(book,data)["passed"] and not check(book,data)["warnings"]
        assert b["locator"] in render(book,data)
        ledger=root/"index.json"
        ledger.write_text(json.dumps(data),encoding="utf-8")
        found=subprocess.check_output([sys.executable,str(Path(__file__).with_name("notes.py")),"find",str(ledger),"within"],text=True)
        assert json.loads(found.splitlines()[0])["id"]==b["id"]
        note["evidence"][0]["anchor"]=a["id"]
        assert not check(book,data)["passed"]
        note["evidence"][0]["anchor"]=b["id"]
        note["claim"]="The tolerance was 20 mV."
        assert check(book,data)["warnings"]
        note["status"]="conflicting"
        assert not check(book,data)["passed"]
        paper.write_text(paper.read_text(encoding="utf-8")+"Revision.\n",encoding="utf-8")
        assert index([paper])["blocks"][0]["id"]!=a["id"]
        assert index([root/"missing.pdf"])["sources"][0]["status"]=="unreadable"
        case={"case_id":"demo","output_contract":{"type":"object","required":["answer"],
              "properties":{"answer":{"type":"array","items":{"type":"number"}}}}}
        assert not check_case(case,{"case_id":"demo","answer":[2]})[0]
        assert check_case(case,{"case_id":"wrong","answer":[True]})[0]
        print("PASS: evidence, ordering, retrieval, wrong anchor, changed number, conflict, revision, missing source.")
        print("PASS: original case identifier and nested output-contract types.")


if __name__=="__main__":
    main()
