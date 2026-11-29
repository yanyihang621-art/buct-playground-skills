#!/usr/bin/env python3
"""Consolidated 8-suite verification & baseline comparison for writing-04-references."""

from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path
from typing import Any, Dict

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from build_reference_result import run_reference_pipeline
from finalize import run_finalize
from format_references import format_library
from io_utils import write_json_atomic, write_text_lf
from prepare import run_prepare
from sync_manuscript_citations import sync_manuscript
from verify_citations import verify_citations


def _t1_multi_source_and_bilingual_dedup(d: Path) -> Dict[str, Any]:
    d.mkdir(parents=True, exist_ok=True)
    inp = d / "input"
    inp.mkdir(parents=True, exist_ok=True)
    bib = r"""@string{JCAT = "Journal of Catalysis"}
@article{zhang2024_cu,
  author = {Wei Zhang and Li Chen and Ming Wang and Tao Liu},
  title = {High Catalytic Selectivity in {CO2} Hydrogenation over Cu-ZnO-Al2O3},
  title_zh = {Cu-ZnO-Al2O3催化CO2加氢高选择性研究},
  journal = JCAT,
  year = {2024},
  volume = {430},
  pages = {115--124},
  doi = {10.1016/j.jcat.2024.115124}
}
@misc{zhang2023_preprint,
  author = {Wei Zhang and Li Chen and Ming Wang and Tao Liu},
  title = {High Catalytic Selectivity in CO2 Hydrogenation over Cu-ZnO-Al2O3},
  journal = {arXiv preprint arXiv:2311.09876},
  year = {2023},
  eprint = {2311.09876}
}
@article{zhang2024_kinetics,
  author = {Wei Zhang and Hua Li},
  title = {Kinetic Isotope Effects in Methanol Steam Reforming over Pd-Zn},
  journal = {ACS Catalysis},
  year = {2024},
  volume = {14},
  pages = {410--419},
  doi = {10.1021/acscatal.4c00410}
}
"""
    ris = """TY  - JOUR
ID  - chen2023_mof
AU  - Chen, Yi
AU  - Zhao, Jun
TI  - Operando FTIR Study of MOF Active Sites
JO  - Applied Catalysis B
PY  - 2023
VL  - 325
SP  - 122300
DO  - 10.1016/j.apcatb.2023.122300
ER  -
"""
    enw = """%0 Journal Article
%A 张伟
%A 陈力
%T Cu-ZnO-Al2O3催化CO2加氢高选择性研究
%J 催化学报
%D 2024
%V 430
%P 115-124
%F zhang2024_zh
"""
    draft = """# CO2 加氢催化研究进展

Cu-ZnO-Al2O3 催化剂在 CO2 加氢反应中展现出极高的选择性与稳定性 [CITE:zhang2023_preprint]。
中文重复文献应与英文正式版归并为同一引用 [@zhang2024_zh]。
同时，Methanol steam reforming kinetics over Pd-Zn 同样受表面氢溢流控制 [@zhang2024_kinetics]。
在金属有机框架催化方面，已有学者开展了系统的文献综述 [@chen2023_mof]。
"""
    case = {"case_id": "t1_dedup_bilingual", "style": "gbt7714", "manuscript_file": "draft.md", "bib_files": ["lib1.bib", "lib2.ris", "lib3.enw"]}
    write_text_lf(inp / "lib1.bib", bib)
    write_text_lf(inp / "lib2.ris", ris)
    write_text_lf(inp / "lib3.enw", enw)
    write_text_lf(inp / "draft.md", draft)
    write_json_atomic(inp / "case.json", case)
    res = run_reference_pipeline(inp, d / "work", d / "out", case_path=inp / "case.json")
    prov = json.loads((d / "out" / "evidence" / "field_provenance.json").read_text(encoding="utf-8"))
    passed = (
        res["qa_report"]["passed"]
        and res["dedup_report"]["raw_record_count"] == 5
        and res["dedup_report"]["canonical_record_count"] == 3
        and len(res["dedup_report"]["anti_false_merge_guards"]) >= 1
        and "zhang2024_cu" in prov
        and res["sync_res"]["synced_manuscript"].count("[1]") >= 2
    )
    return {"passed": passed, "raw": res["dedup_report"]["raw_record_count"], "canonical": res["dedup_report"]["canonical_record_count"], "res": res, "draft_path": inp / "draft.md"}


def _t2_all_11_styles() -> Dict[str, Any]:
    records = [
        {
            "ref_id": "ref_0001", "cite_key": "alpha2024", "aliases": ["alpha2024"],
            "entry_type": "article", "title": "Catalytic CO2 Conversion", "authors": ["Wei Zhang", "Li Chen"],
            "year": 2024, "venue": "Journal of Catalysis", "volume": "430", "issue": "2", "pages": "115-124",
            "doi": "10.1016/j.jcat.2024.115124", "language": "en",
        },
        {
            "ref_id": "ref_0002", "cite_key": "beta2023", "aliases": ["beta2023"],
            "entry_type": "book", "title": "Handbook of Catalysis", "authors": ["Alice Brown"],
            "year": 2023, "venue": "Academic Press", "publisher": "Academic Press", "address": "London",
            "pages": "45-80", "language": "en",
        },
    ]
    styles = ("gbt7714", "gbt7714_ay", "apa7", "ieee", "nature", "vancouver", "acs", "chicago", "harvard", "footnote", "bibtex", "ris")
    rendered = {}
    for st in styles:
        txt = format_library(records, st)
        sync = sync_manuscript("Prior catalysis work [@alpha2024] and textbook [@beta2023].\n", {"records": records}, style=st)
        rendered[st] = bool(txt.strip()) and sync["citation_map"]["cited_count"] == 2
    return {"passed": all(rendered.values()), "styles": rendered}


def _t3_non_citation_brackets_and_partial_sync() -> Dict[str, Any]:
    records = [
        {
            "ref_id": "ref_0001", "cite_key": "k1", "aliases": ["k1"],
            "entry_type": "article", "title": "Range Resilience", "authors": ["Alan Alpha"],
            "year": 2022, "venue": "Energy", "doi": "10.1016/j.energy.2022.100001", "language": "en",
        }
    ]
    ms = "The normalized score lies in [0, 1] and array arr[2] in [2024], while prior work [7] proved convergence.\n\n## References\n\n[7] Alpha A. Range Resilience. Energy, 2022. DOI:10.1016/j.energy.2022.100001\n"
    res = sync_manuscript(ms, {"records": records}, style="gbt7714", allow_partial_sync=True)
    ok_brackets = "[0, 1]" in res["synced_manuscript"] and "arr[2]" in res["synced_manuscript"] and "[2024]" in res["synced_manuscript"]
    ok_cite = "[1]" in res["synced_manuscript"] and len(res["citation_map"]["unresolved_keys"]) == 0
    # Partial sync with one missing key preserves the resolved [1] instead of rolling back everything
    ms_partial = "Resolved claim [7] and missing claim [@missing_ref].\n\n## References\n\n[7] Alpha A. Range Resilience. Energy, 2022. DOI:10.1016/j.energy.2022.100001\n"
    partial = sync_manuscript(ms_partial, {"records": records}, style="gbt7714", allow_partial_sync=True)
    ok_no_rollback = "[1]" in partial["synced_manuscript"] and "[@missing_ref]" in partial["synced_manuscript"] and partial["citation_map"]["cited_count"] == 1
    return {"passed": ok_brackets and ok_cite and ok_no_rollback, "ok_brackets": ok_brackets, "ok_cite": ok_cite, "ok_no_rollback": ok_no_rollback}


def _t4_direct_edit_and_closed_contract(d: Path) -> Dict[str, Any]:
    inp = d / "input"
    inp.mkdir(parents=True, exist_ok=True)
    bib = """@article{smith2024,
  author = {John Smith},
  title = {Closed Contract Citation Verification},
  journal = {Science Advances},
  year = {2024},
  doi = {10.1126/sciadv.0001},
  abstract = {The catalyst retained 92% activity over 100 hours.}
}
"""
    draft = "The catalyst retained 92% activity over 100 hours.\n"
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "additionalProperties": False,
        "required": ["case_id", "status", "revised_manuscript", "citation_count"],
        "properties": {
            "case_id": {"type": "string"},
            "status": {"type": "string", "enum": ["success", "partial", "failed"]},
            "revised_manuscript": {"type": "string"},
            "citation_count": {"type": "integer"},
        },
    }
    case = {"case_id": "t4_closed_contract", "style": "ieee", "manuscript_file": "draft.md", "bib_files": ["refs.bib"], "output_contract": schema}
    write_text_lf(inp / "refs.bib", bib)
    write_text_lf(inp / "draft.md", draft)
    write_json_atomic(inp / "case.json", case)

    work, out = d / "work", d / "out"
    run_prepare(inp, inp / "case.json", work, out)
    skeleton = json.loads((out / "result.json").read_text(encoding="utf-8"))
    # Agent edits manuscript_draft.md directly and provides answer.json + review.json
    write_text_lf(work / "manuscript_draft.md", "The catalyst retained 92% activity over 100 hours [@smith2024].\n")
    write_json_atomic(work / "review.json", {
        "style": "ieee",
        "claim_reviews": [{
            "cite_key": "smith2024",
            "claim_quote": "The catalyst retained 92% activity over 100 hours",
            "verdict": "supported",
            "source_field": "abstract",
            "source_quote": "The catalyst retained 92% activity over 100 hours.",
            "reason": "Direct match in supplied abstract.",
        }],
    })
    write_json_atomic(work / "answer.json", {"citation_count": 1})
    fin = run_finalize(case_path=inp / "case.json", work_dir=work, out_dir=out)
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    passed = (
        skeleton.get("status") == "partial"
        and result.get("status") == "success"
        and set(result.keys()) == {"case_id", "status", "revised_manuscript", "citation_count"}
        and "[1]" in result["revised_manuscript"]
        and not fin["must_fix"]
    )
    return {"passed": passed, "status": result.get("status"), "keys": sorted(result.keys())}


def _t5_docx_apa_export(d: Path) -> Dict[str, Any]:
    inp = d / "input"
    inp.mkdir(parents=True, exist_ok=True)
    bib = """@article{brown2022a,
  author = {Alice Brown and Bob Green},
  title = {First Paper on Electrode Stability},
  journal = {Electrochimica Acta},
  year = {2022},
  volume = {410},
  pages = {101-112},
  doi = {10.1016/j.electacta.2022.101}
}
@article{brown2022b,
  author = {Alice Brown and Bob Green},
  title = {Second Paper on Membrane Durability},
  journal = {Journal of Membrane Science},
  year = {2022},
  volume = {650},
  pages = {22-35},
  doi = {10.1016/j.memsci.2022.22}
}
"""
    ms = "# Results\n\nBoth electrode stability [@brown2022a] and membrane durability [@brown2022b] improved.\n"
    write_text_lf(inp / "refs.bib", bib)
    write_text_lf(inp / "draft.md", ms)
    write_json_atomic(inp / "case.json", {"case_id": "t5_apa_docx", "style": "apa7", "manuscript_file": "draft.md", "bib_files": ["refs.bib"]})
    res = run_reference_pipeline(inp, d / "work", d / "out", case_path=inp / "case.json", want_docx=True)
    docx_p = d / "out" / "synced_manuscript.docx"
    ok_docx = docx_p.is_file()
    if ok_docx:
        with zipfile.ZipFile(docx_p) as zf:
            xml = zf.read("word/document.xml").decode("utf-8")
            ok_docx = "2022a" in xml and "2022b" in xml
    return {"passed": ok_docx and res["qa_report"]["passed"], "docx_exists": docx_p.is_file()}


def _t6_tex_project_and_compile(d: Path) -> Dict[str, Any]:
    inp = d / "input"
    (inp / "sections").mkdir(parents=True, exist_ok=True)
    bib = """@article{smith2022_dft,
  author = {John Smith and Alice Brown},
  title = {Density Functional Theory Study of Copper Surfaces},
  journal = {Physical Review B},
  year = {2022},
  volume = {105},
  pages = {125401},
  doi = {10.1103/PhysRevB.105.125401}
}
"""
    main_tex = r"""\documentclass{article}
\begin{document}
\section{Introduction}
\input{sections/intro}
\end{document}
"""
    intro_tex = "Copper surfaces facilitate CO2 activation [@smith2022_dft].\n"
    write_text_lf(inp / "refs.bib", bib)
    write_text_lf(inp / "paper.tex", main_tex)
    write_text_lf(inp / "sections" / "intro.tex", intro_tex)
    write_json_atomic(inp / "case.json", {"case_id": "t6_tex", "style": "gbt7714", "manuscript_file": "paper.tex", "bib_files": ["refs.bib"]})
    res = run_reference_pipeline(inp, d / "work", d / "out", case_path=inp / "case.json")
    sub = (d / "out" / "tex_project" / "sections" / "intro.tex")
    ok = sub.is_file() and r"\cite{smith2022_dft}" in sub.read_text(encoding="utf-8")
    if shutil.which("pdflatex") and shutil.which("bibtex"):
        rep = json.loads((d / "out" / "evidence" / "tex_project_report.json").read_text(encoding="utf-8"))
        ok = ok and rep.get("compile", {}).get("status") == "verified"
    return {"passed": ok}


def _t7_negative_qa_tests(r1: Dict[str, Any]) -> Dict[str, bool]:
    ms = r1["sync_res"]["synced_manuscript"]
    cmap = r1["sync_res"]["citation_map"]
    lib = r1["canonical_library"]
    dedup = r1["dedup_report"]
    raw = r1["raw_library"]

    c1 = copy.deepcopy(cmap)
    c1["cited_order"][1]["number"] = 99
    q1 = verify_citations(ms, c1, lib, dedup, raw)

    c2 = copy.deepcopy(cmap)
    c2["unresolved_keys"].append({"raw_key": "nonexistent_2025", "line": 3})
    q2 = verify_citations(ms, c2, lib, dedup, raw)

    l3 = copy.deepcopy(lib)
    l3["records"][0]["doi"] = "10.0000/fabricated-doi"
    q3 = verify_citations(ms, cmap, l3, dedup, raw)

    c4 = copy.deepcopy(cmap)
    c4["in_text_occurrences"][1]["context_sentence"] = "Quantum entanglement in photonic qubits enables fault-tolerant teleportation."
    c4["in_text_occurrences"][1]["cite_keys"] = ["zhang2024_kinetics"]
    q4 = verify_citations(ms, c4, lib, dedup, raw)
    context = c4["in_text_occurrences"][1]
    cited = next(r for r in lib["records"] if r["cite_key"] == "zhang2024_kinetics")
    audit = {
        "line": context["line"], "cite_key": cited["cite_key"], "claim_quote": "photonic qubits",
        "source_field": "title", "source_quote": cited["title"], "verdict": "mismatch",
        "reason": "The cited paper studies methanol reforming, not quantum teleportation.",
    }
    reviewed = verify_citations(ms, c4, lib, dedup, raw, semantic_reviews=[audit])
    audit["source_quote"] = "This invented quote is absent."
    tampered = verify_citations(ms, c4, lib, dedup, raw, semantic_reviews=[audit])

    q5 = verify_citations(ms + "\n[CITE:todo_fix]", cmap, lib, dedup, raw)
    return {
        "neg_1_numbering_gap_caught": (not q1["passed"]) and (not q1["checks"]["numbering_continuity"]),
        "neg_2_dangling_ref_caught": (not q2["passed"]) and (not q2["checks"]["bidirectional_sync"]),
        "neg_3_fake_doi_caught": (not q3["passed"]) and (not q3["checks"]["metadata_and_doi_validity"]),
        "neg_4a_lexical_warning": q4["checks"]["claim_reference_alignment"] and any(row.get("reason") == "no_lexical_overlap_review" for row in q4["review_queue"]),
        "neg_4b_reviewed_mismatch": any(v.get("reason") == "reviewed_mismatch" for v in reviewed["must_fix"]),
        "neg_4c_unlocated_quote": any(v.get("reason") == "unsupported_review_or_unlocated_quote" for v in tampered["must_fix"]),
        "neg_5_placeholder_leak_caught": (not q5["passed"]) and (not q5["checks"]["placeholder_and_honesty"]),
    }


def _t8_worked_example(d: Path) -> Dict[str, Any]:
    example = SCRIPT_DIR.parent / "examples"
    case_path = d / "input" / "case.json"
    case = json.loads((example / "example_case.json").read_text(encoding="utf-8"))
    write_json_atomic(case_path, case)
    review = json.loads((example / "example_review.json").read_text(encoding="utf-8"))
    out = run_reference_pipeline(case_path.parent, d / "work", d / "output", review=review)
    final = out["result"]
    valid = (
        final["status"] in ("completed", "success")
        and final["metrics"]["reviewed_claim_source_pairs"] == 1
        and final["claim_evidence"][0]["quote_located"]
        and "[1]" in final["revised_manuscript"]
        and final["editor_note"] == review["contract_values"]["editor_note"]
    )
    return {"passed": valid}


def _compare_baseline(r1: Dict[str, Any], input_file: Path) -> Dict[str, Any]:
    tag = re.compile(r"\[(?:@|CITE:)[^\]]+\]")
    before = len(tag.findall(input_file.read_text(encoding="utf-8")))
    after = len(tag.findall(r1["sync_res"]["synced_manuscript"]))
    return {
        "comparison": "Original input vs synchronized output on same local fixture",
        "input_keyed_tags": before,
        "output_keyed_tags": after,
        "observed_change": before > 0 and after == 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run writing-04-references 8-suite test suite.")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--compare-baseline", action="store_true")
    args = parser.parse_args()

    root = Path(args.out_dir)
    t1 = _t1_multi_source_and_bilingual_dedup(root / "t1")
    t2 = _t2_all_11_styles()
    t3 = _t3_non_citation_brackets_and_partial_sync()
    t4 = _t4_direct_edit_and_closed_contract(root / "t4")
    t5 = _t5_docx_apa_export(root / "t5")
    t6 = _t6_tex_project_and_compile(root / "t6")
    t7 = _t7_negative_qa_tests(t1["res"])
    t8 = _t8_worked_example(root / "t8")

    all_ok = all([t1["passed"], t2["passed"], t3["passed"], t4["passed"], t5["passed"], t6["passed"], *t7.values(), t8["passed"]])
    summary: Dict[str, Any] = {
        "all_passed": all_ok,
        "suites": {
            "t1_multi_source_bilingual_dedup": {"passed": t1["passed"], "raw": t1["raw"], "canonical": t1["canonical"]},
            "t2_all_11_styles": t2,
            "t3_non_citation_brackets_partial_sync": t3,
            "t4_direct_edit_closed_contract": t4,
            "t5_docx_apa_export": t5,
            "t6_tex_project_compile": t6,
            "t7_negative_qa_tests": t7,
            "t8_worked_example": t8,
        },
    }
    if args.compare_baseline:
        summary["baseline_comparison"] = _compare_baseline(t1["res"], t1["draft_path"])
        summary["all_passed"] = summary["all_passed"] and summary["baseline_comparison"]["observed_change"]

    write_json_atomic(root / "self_test_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
