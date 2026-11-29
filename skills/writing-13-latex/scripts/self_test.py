#!/usr/bin/env python3
"""Consolidated 10-suite real TeX compilation & workflow verification for writing-13-latex."""

from __future__ import annotations

import argparse
import copy
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from build_evidence import apply_contract, project_contract_result
from compile_check import run_compile_check
from compile_latex import compile_latex_project
from finalize import run_finalize
from lint_and_fix_tex import lint_and_fix_project
from manuscript_checks import check_manuscript
from parse_tex_log import parse_tex_logs
from prepare import run_prepare
from prepare_case import pdf_text, stage
from tex_utils import write_json_atomic, write_text_lf
from verify_manuscript import verify


def _run_pipeline(inp: Path, work: Path, out: Path, *, case_path: Path | None = None, report_path: Path | None = None) -> Dict[str, Any]:
    cp = case_path or (inp / "case.json")
    run_prepare(inp, cp, work, out, skip_baseline_compile=True)
    return run_finalize(case_path=cp, work_dir=work, out_dir=out, report_path=report_path)


def _l1_clean_bibtex_and_repro(root: Path) -> Dict[str, Any]:
    inp = root / "input"
    inp.mkdir(parents=True, exist_ok=True)
    bib = r"""@article{zhang2024_co2,
  author = {Wei Zhang and Li Chen},
  title = {Catalytic Selectivity in CO2 Hydrogenation},
  journal = {Journal of Catalysis},
  year = {2024},
  volume = {430},
  pages = {115--124}
}
"""
    tex = r"""\documentclass[11pt]{article}
\usepackage{amsmath}
\usepackage{booktabs}
\begin{document}
\title{Reproducible Catalytic Kinetics Study}
\author{Wei Zhang}
\maketitle
\section{Introduction}
Prior work established high selectivity over Cu-ZnO-Al$_2$O$_3$~\cite{zhang2024_co2}.
The rate law is expressed in Eq.~\eqref{eq:rate}:
\begin{equation}
  r = k \, p_{\mathrm{CO_2}}
  \label{eq:rate}
\end{equation}
\begin{table}[h]
\centering
\caption{Catalytic performance comparison.}
\begin{tabular}{lcc}
\toprule
Catalyst & Temp (K) & Selectivity (\%) \\
\midrule
Cu-ZnO-Al$_2$O$_3$ & 573 & 91.8 \\
\bottomrule
\end{tabular}
\end{table}
\bibliographystyle{plain}
\bibliography{refs}
\end{document}
"""
    write_text_lf(inp / "refs.bib", bib)
    write_text_lf(inp / "main.tex", tex)
    case_p = inp / "case.json"
    write_json_atomic(case_p, {"case_id": "l1_clean_bibtex", "main_tex": "main.tex", "auto_fix": True, "render_previews": True})

    work, out = root / "work", root / "output"
    run_prepare(inp, case_p, work, out)
    skeleton = json.loads((out / "result.json").read_text(encoding="utf-8"))
    fin = run_finalize(case_path=case_p, work_dir=work, out_dir=out, verify_repro=True)
    ok = (
        skeleton.get("case_status") == "incomplete"
        and fin["result"]["status"] == "success"
        and fin["result"]["metrics"]["page_count"] >= 1
        and fin["result"]["metrics"]["rendered_unresolved_count"] == 0
        and bool(fin["manifest"].get("repro_verified", {}).get("passed"))
        and len(fin["manifest"]["previews"]) >= 1
    )
    return {"passed": ok, "fin": fin}


def _l2_broken_tex_repair_and_baseline(root: Path) -> Dict[str, Any]:
    inp = root / "input"
    inp.mkdir(parents=True, exist_ok=True)
    tex = r"""\documentclass{article}
\usepackage{hyperref}
\begin{document}
\section{Results}
The measured selectivity reached 91.8% at 573 K, as computed by Eq.~\eqref{eq:bal}.
\begin{align}
  E_a &= 45.2\,\mathrm{kJ/mol} \label{eq:bal}
\end{align}
\begin{table}[h]
\centering
\begin{tabular}{lc}
\toprule
Metric & Value \\
\midrule
Selectivity & 91.8% \\
\bottomrule
\end{tabular}
\end{table}
\end{document}
"""
    write_text_lf(inp / "broken.tex", tex)
    write_text_lf(inp / "lab_note.txt", "The measured selectivity reached 91.8% at 573 K.")
    case_p = inp / "case.json"
    write_json_atomic(case_p, {"case_id": "l2_broken_autofix", "main_tex": "broken.tex"})

    work, out = root / "work", root / "output"
    run_prepare(inp, case_p, work, out)
    # Agent runs compile_check --apply-lint, fixes remaining % in prose, writes report, and finalizes
    chk1 = run_compile_check(work, apply_lint=True)
    proj_tex = work / "project" / "broken.tex"
    write_text_lf(proj_tex, proj_tex.read_text(encoding="utf-8").replace("91.8% at 573 K", r"91.8\% at 573 K"))
    chk2 = run_compile_check(work)
    write_json_atomic(work / "report.json", {
        "source_mapping": [{
            "source": "lab_note.txt", "source_quote": "91.8% at 573 K",
            "target": "broken.tex", "target_quote": r"91.8\% at 573 K",
            "pdf_quote": "91.8% at 573 K", "explanation": "Restored swallowed temperature condition.",
        }],
        "task_checks": [{"requirement": "Preserve 91.8% at 573 K and compile cleanly", "status": "passed", "evidence": "broken.pdf p.1"}],
    })
    fin = run_finalize(case_path=case_p, work_dir=work, out_dir=out)
    final_txt = pdf_text(out / fin["result"]["artifacts"]["output_pdf"])
    ok = (
        fin["init_diagnostics"]["error_count"] >= 1
        and chk2["status"] == "completed"
        and fin["result"]["case_status"] == "complete"
        and fin["result"]["metrics"]["final_error_count"] == 0
        and "91.8% at 573 K" in " ".join(final_txt.split())
    )
    return {"passed": ok, "chk1_errors": chk1["error_count"], "fin": fin}


def _l3_xelatex_unicode_and_fonts(root: Path) -> Dict[str, Any]:
    inp = root / "input"
    inp.mkdir(parents=True, exist_ok=True)
    tex = r"""\documentclass{article}
\usepackage{fontspec}
\begin{document}
\section{Unicode Engine Check}
XeLaTeX deterministic build verification with UTF-8 punctuation --- em-dash and $\Delta H^{\circ} = -49.5\,\mathrm{kJ/mol}$.
\end{document}
"""
    write_text_lf(inp / "unicode.tex", tex)
    case_p = inp / "case.json"
    write_json_atomic(case_p, {"case_id": "l3_xelatex", "main_tex": "unicode.tex"})
    r3 = _run_pipeline(inp, root / "work", root / "output", case_path=case_p)
    ok = r3["result"]["status"] in ("completed", "success") and r3["manifest"]["engine"] == "xelatex" and r3["result"]["metrics"]["page_count"] >= 1
    return {"passed": ok}


def _l4_missing_cls_honest_failure(root: Path) -> Dict[str, Any]:
    inp = root / "input"
    inp.mkdir(parents=True, exist_ok=True)
    write_text_lf(inp / "fail.tex", "\\documentclass{nonexistent_journal_2099}\n\\begin{document}\nHello.\n\\end{document}\n")
    case_p = inp / "case.json"
    write_json_atomic(case_p, {"case_id": "l4_missing_cls", "main_tex": "fail.tex", "render_previews": False})
    r4 = _run_pipeline(inp, root / "work", root / "output", case_path=case_p)
    ok = r4["result"]["case_status"] == "failed" and r4["result"]["status"] in ("failed", "unable") and r4["result"]["metrics"]["page_count"] == 0 and len(r4["result"]["uncertainties"]) >= 1
    return {"passed": ok}


def _l5_non_adjacent_pdf_row_and_swapped_rejection(root: Path) -> Dict[str, Any]:
    examples = SCRIPT_DIR.parent / "examples"
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        staged = Path(tmp) / "case"
        stage(examples / "project", staged)
        project = staged / "project"
        # Add a middle unit column so flow and pressure are non-adjacent on the same visual row!
        results_tex = project / "sections" / "results.tex"
        results_tex.write_text(
            "\\begin{table}[h]\n\\centering\n\\caption{Non-adjacent row check.}\\label{tab:drop}\n"
            "\\begin{tabular}{lcc}\n\\toprule\nFlow & Unit & Drop (Pa) \\\\\n\\midrule\n"
            "1.0 & L/min & 12.4 \\\\\n2.0 & L/min & 21.7 \\\\\n\\bottomrule\n\\end{tabular}\n\\end{table}\n",
            encoding="utf-8",
        )
        report_data = json.loads((examples / "example_report.json").read_text(encoding="utf-8"))
        report_data["source_mapping"][0]["target_quote"] = "1.0 & L/min & 12.4"
        report_data["source_mapping"][1]["target_quote"] = "2.0 & L/min & 21.7"
        report = staged / "report.json"
        write_json_atomic(report, report_data)

        def check():
            build = compile_latex_project(project, "main.tex")
            assert build["manifest"]["status"] == "completed"
            return verify(examples / "project", staged, project, report, Path(build["manifest"]["output_pdf"]))

        orig = check()
        revised = results_tex.read_text(encoding="utf-8").replace("1.0 & L/min & 12.4", "1.0 & L/min & 21.7").replace("2.0 & L/min & 21.7", "2.0 & L/min & 12.4")
        write_text_lf(results_tex, revised)
        swapped = check()
        ok = (
            orig["verified"] == 2
            and all(row.get("pdf_row_matches") for row in orig["checks"])
            and swapped["failed"] == 2
            and all(not row.get("pdf_row_matches") for row in swapped["checks"])
        )
    return {"passed": ok}


def _l6_log_stack_and_biber_blg(root: Path) -> Dict[str, Any]:
    root.mkdir(parents=True, exist_ok=True)
    log = root / "multi.log"
    blg = root / "multi.blg"
    log.write_text(
        "(./main.tex (./sections/methods.tex\n"
        "! Undefined control sequence.\n"
        "l.14 \\badmacro\n"
        ")\n"
        "Overfull \\hbox (24.5pt too wide) in paragraph at lines 22--22\n"
        "LaTeX Warning: Reference `fig:missing' on page 1 undefined on input line 18.\n"
        ")\n",
        encoding="utf-8",
    )
    blg.write_text("[120] Biber.pm:131> ERROR - BibTeX subsystem: syntax error in refs.bib\n", encoding="utf-8")
    diag = parse_tex_logs(log, blg)
    files = {d.get("file") for d in diag["diagnostics"]}
    cats = {d["category"] for d in diag["diagnostics"]}
    ok = (
        "sections/methods.tex" in files
        and "bib_error" in cats
        and diag["has_undefined_refs"]
        and diag["overfull_hbox_count"] == 1
    )
    return {"passed": ok}


def _l7_wide_table_clipping_detected_and_fixed(root: Path) -> Dict[str, Any]:
    inp = root / "input"
    inp.mkdir(parents=True, exist_ok=True)
    wide = (
        "\\documentclass{article}\n\\usepackage{booktabs}\n\\begin{document}\n"
        "\\begin{tabular}{llllllllll}\n\\toprule\n"
        + " & ".join(f"Col{i}" for i in range(1, 11)) + " \\\\\n\\midrule\n"
        + " & ".join(f"VeryLongDataValue{i}" for i in range(1, 11)) + " \\\\\n"
        "\\bottomrule\n\\end{tabular}\n\\end{document}\n"
    )
    write_text_lf(inp / "wide.tex", wide)
    b1 = compile_latex_project(inp, "wide.tex")
    clipped = b1["manifest"]["layout_audit"]["status"] == "clipped"
    fixed = (
        "\\documentclass{article}\n\\usepackage{booktabs,tabularx}\n\\begin{document}\n"
        "\\begin{tabularx}{\\linewidth}{XXXX}\n\\toprule\n"
        "Col1 & Col2 & Col3 & Col4 \\\\\n\\midrule\n"
        "Val1 & Val2 & Val3 & Val4 \\\\\n\\bottomrule\n\\end{tabularx}\n\\end{document}\n"
    )
    write_text_lf(inp / "wide.tex", fixed)
    b2 = compile_latex_project(inp, "wide.tex")
    return {"passed": clipped and b2["manifest"]["layout_audit"]["status"] == "checked"}


def _l8_closed_contract_and_status_enum(l1_res: Dict[str, Any]) -> Dict[str, Any]:
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "additionalProperties": False,
        "required": ["case_id", "status", "paper"],
        "properties": {
            "case_id": {"type": "string"},
            "status": {"type": "string", "enum": ["success", "partial", "failed"]},
            "paper": {
                "type": "object",
                "required": ["pdf_path", "temperatures"],
                "properties": {"pdf_path": {"type": "string"}, "temperatures": {"type": "array", "items": {"$ref": "#/$defs/value"}}},
            },
        },
        "$defs": {"value": {"type": "number"}},
    }
    cases = {
        "valid_contract_and_file": (l1_res["artifacts"]["output_pdf"], [573], True, "success"),
        "missing_requested_pdf": ("absent.pdf", [573], False, "partial"),
        "wrong_nested_fact_type": (l1_res["artifacts"]["output_pdf"], ["573 K"], False, "partial"),
    }
    checks = {}
    out_dir = Path(l1_res["artifacts"]["output_pdf"]).parent if Path(l1_res["artifacts"]["output_pdf"]).is_absolute() else None
    for name, (path, vals, valid, exp_status) in cases.items():
        trial = copy.deepcopy(l1_res)
        trial["status"] = "completed"
        apply_contract(trial, schema, {"paper": {"pdf_path": path, "temperatures": vals}}, output_dir=out_dir)
        proj = project_contract_result(trial, schema)
        checks[name] = (trial["verification"]["passed"] is valid) and (set(proj) == {"case_id", "status", "paper"}) and (proj["status"] == exp_status)
    return {"passed": all(checks.values()), "checks": checks}


def _l9_nested_project_and_idempotent_prepare(root: Path) -> Dict[str, Any]:
    inp = root / "source with spaces"
    write_text_lf(inp / "paper" / "main.tex", "\\documentclass{article}\n\\begin{document}\n\\input{sections/results}\n\\end{document}\n")
    write_text_lf(inp / "sections" / "results.tex", "The reference temperature was 573 K.\n")
    case = inp / "case.json"
    write_json_atomic(case, {"case_id": "l9_nested", "main_tex": "paper/main.tex"})
    work, out = root / "work", root / "output"
    run_prepare(inp, case, work, out, build_cwd=".", skip_baseline_compile=True)
    # Edit project file, then re-run prepare.py without --reset and ensure edit survives!
    res_tex = work / "project" / "sections" / "results.tex"
    write_text_lf(res_tex, "The reference temperature was 573 K (verified).\n")
    run_prepare(inp, case, work, out, build_cwd=".", skip_baseline_compile=True)
    preserved = "(verified)" in res_tex.read_text(encoding="utf-8")
    fin = run_finalize(case_path=case, work_dir=work, out_dir=out, build_cwd=".")
    return {"passed": preserved and fin["result"]["case_status"] == "complete"}


def _l10_worked_example_and_placeholder_guard(root: Path) -> Dict[str, Any]:
    examples = SCRIPT_DIR.parent / "examples"
    work, out = root / "work", root / "output"
    run_prepare(examples / "project", examples / "example_case.json", work, out)
    fin = run_finalize(case_path=examples / "example_case.json", work_dir=work, out_dir=out, report_path=examples / "example_report.json")
    # Also verify placeholder rejection
    bad = root / "bad_proj"
    bad.mkdir(parents=True, exist_ok=True)
    write_text_lf(bad / "main.tex", "\\documentclass{article}\n\\begin{document}\n\\title{Your Paper Title}\n\\author{Firstname Lastname}\n\\maketitle\n[INSERT RESULTS HERE]\n\\end{document}\n")
    b = compile_latex_project(bad, "main.tex")
    mc = check_manuscript(bad, "main.tex", Path(b["manifest"]["output_pdf"]))
    return {"passed": fin["result"]["case_status"] == "complete" and len(mc["blockers"]) >= 2}


def _compare_baseline(l2_fin: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "original_project_same_compiler": {"initial_error_count": l2_fin["init_diagnostics"]["error_count"]},
        "skill_pipeline": {
            "initial_error_count": l2_fin["init_diagnostics"]["error_count"],
            "final_error_count": l2_fin["diagnostics"]["error_count"],
            "compiled_after_fix": l2_fin["result"]["case_status"] == "complete",
            "tools_executed": [p["tool"] for p in l2_fin["manifest"]["passes_executed"]],
            "png_visual_audit": len(l2_fin["manifest"]["previews"]) >= 1,
        },
        "skill_wins": l2_fin["init_diagnostics"]["error_count"] > 0 and l2_fin["diagnostics"]["error_count"] == 0 and l2_fin["result"]["case_status"] == "complete",
    }


def _l11_ars_latex_guards_and_diff_preservation(root: Path) -> Dict[str, Any]:
    proj = root / "lint_proj"
    proj.mkdir(parents=True, exist_ok=True)
    bad_tex = (
        "\\documentclass[man,12pt]{apa7}\n"
        "\\usepackage{xurl}\n"
        "\\usepackage{hyperref}\n"
        "\\usepackage{biblatex}\n"
        "\\usepackage{longtable}\n"
        "\\begin{document}\n"
        "See \\citep{foo}.\n"
        "\\begin{longtable}{p{0.50\\linewidth}p{0.50\\linewidth}}\n"
        "A & B \\\\\n"
        "\\end{longtable}\n"
        "\\end{document}\n"
    )
    write_text_lf(proj / "bad.tex", bad_tex)
    lint_res = lint_and_fix_project(proj, "bad.tex", apply_fixes=False)
    rules_found = {it.get("rule") for it in lint_res.get("static_issues", [])}
    expected_rules = {"apa7_man_raggedright", "xurl_before_hyperref", "natbib_biblatex_mismatch", "longtable_tabcolsep_overflow"}
    ok_lint = expected_rules.issubset(rules_found) and all(
        it.get("severity") == "advisory" for it in lint_res.get("static_issues", []) if it.get("rule") in expected_rules
    )

    # Provenance separation + untouched file preservation in multi-file project
    inp = root / "multi_inp"
    (inp / "sections").mkdir(parents=True, exist_ok=True)
    write_text_lf(inp / "main.tex", "\\documentclass{article}\n\\begin{document}\n\\input{sections/a}\n\\input{sections/b}\n\\end{document}\n")
    write_text_lf(inp / "sections" / "a.tex", "Section A keeps 42.5 mg/L unchanged.\n")
    write_text_lf(inp / "sections" / "b.tex", "Section B needs fix 91.8% here.\n")
    write_text_lf(inp / "notes.txt", "Measured 91.8% at 573 K.")
    case_p = inp / "case.json"
    write_json_atomic(case_p, {"case_id": "l11_guards", "main_tex": "main.tex"})
    work, out = root / "work", root / "output"
    run_prepare(inp, case_p, work, out, skip_baseline_compile=True)
    b_path = work / "project" / "sections" / "b.tex"
    write_text_lf(b_path, "Section B fixed 91.8\\% here.\n")
    write_json_atomic(work / "report.json", {
        "source_mapping": [
            {
                "source": "notes.txt", "source_quote": "91.8%",
                "target": "sections/b.tex", "target_quote": r"91.8\%",
                "pdf_quote": "91.8%", "explanation": "Verified conversion rate.",
            },
            {
                "source": "absent_appendix.pdf", "source_status": "source_missing",
                "target": "sections/a.tex",
                "explanation": "External appendix not supplied in input; kept untouched as advisory.",
            },
        ],
        "task_checks": [{"requirement": "Preserve untouched section and separate source_missing", "status": "passed", "evidence": "main.pdf p.1"}],
    })
    fin = run_finalize(case_path=case_p, work_dir=work, out_dir=out)
    ev = json.loads((out / "evidence_checks.json").read_text(encoding="utf-8"))
    ev_states = [c.get("evidence_state") for c in ev.get("checks", [])]
    di = fin["result"]["verification"].get("diff_integrity", {})
    ok_prov = (
        fin["result"]["status"] == "success"
        and "verified_exact_match" in ev_states
        and "source_missing" in ev_states
        and di.get("untouched_files_preserved", 0) >= 2
    )
    return {"passed": ok_lint and ok_prov, "rules": sorted(rules_found & expected_rules), "evidence_states": ev_states, "diff_integrity": di}


def main() -> int:
    parser = argparse.ArgumentParser(description="Run real TeX compilation 11-suite self-tests for writing-13-latex.")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--compare-baseline", action="store_true")
    args = parser.parse_args()

    root = Path(args.out_dir)
    l1 = _l1_clean_bibtex_and_repro(root / "l1")
    l2 = _l2_broken_tex_repair_and_baseline(root / "l2")
    l3 = _l3_xelatex_unicode_and_fonts(root / "l3")
    l4 = _l4_missing_cls_honest_failure(root / "l4")
    l5 = _l5_non_adjacent_pdf_row_and_swapped_rejection(root / "l5")
    l6 = _l6_log_stack_and_biber_blg(root / "l6")
    l7 = _l7_wide_table_clipping_detected_and_fixed(root / "l7")
    # Pass real output dir for l8 file existence check
    l1_res_copy = copy.deepcopy(l1["fin"]["result"])
    l1_res_copy["artifacts"]["output_pdf"] = str((root / "l1" / "output" / l1["fin"]["result"]["artifacts"]["output_pdf"]).name)
    # Run l8 against l1 output_dir explicitly
    schema_l8 = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object", "additionalProperties": False, "required": ["case_id", "status", "paper"],
        "properties": {"case_id": {"type": "string"}, "status": {"type": "string", "enum": ["success", "partial", "failed"]},
                       "paper": {"type": "object", "required": ["pdf_path", "temperatures"],
                                 "properties": {"pdf_path": {"type": "string"}, "temperatures": {"type": "array", "items": {"$ref": "#/$defs/value"}}}}},
        "$defs": {"value": {"type": "number"}},
    }
    l8_cases = {
        "valid": (l1["fin"]["result"]["artifacts"]["output_pdf"], [573], True, "success"),
        "missing_pdf": ("absent.pdf", [573], False, "partial"),
        "wrong_type": (l1["fin"]["result"]["artifacts"]["output_pdf"], ["573 K"], False, "partial"),
    }
    l8_sub = {}
    for nm, (pth, vals, vld, est) in l8_cases.items():
        tr = copy.deepcopy(l1["fin"]["result"])
        tr["status"] = "completed"
        apply_contract(tr, schema_l8, {"paper": {"pdf_path": pth, "temperatures": vals}}, output_dir=root / "l1" / "output")
        prj = project_contract_result(tr, schema_l8)
        l8_sub[nm] = (tr["verification"]["passed"] is vld) and (set(prj) == {"case_id", "status", "paper"}) and (prj["status"] == est)
    l8 = {"passed": all(l8_sub.values()), "checks": l8_sub}
    l9 = _l9_nested_project_and_idempotent_prepare(root / "l9")
    l10 = _l10_worked_example_and_placeholder_guard(root / "l10")
    l11 = _l11_ars_latex_guards_and_diff_preservation(root / "l11")

    suites = {
        "l1_clean_bibtex_repro": {"passed": l1["passed"]},
        "l2_broken_tex_repair": {"passed": l2["passed"], "chk1_errors": l2["chk1_errors"]},
        "l3_xelatex_unicode": l3,
        "l4_missing_cls_honest_failure": l4,
        "l5_non_adjacent_pdf_row": l5,
        "l6_log_stack_biber_blg": l6,
        "l7_wide_table_clipping": l7,
        "l8_closed_contract_status_enum": l8,
        "l9_nested_idempotent_prepare": l9,
        "l10_worked_example_placeholders": l10,
        "l11_ars_latex_guards_and_diff_preservation": l11,
    }
    all_ok = all(v["passed"] for v in suites.values())
    summary: Dict[str, Any] = {"all_passed": all_ok, "suites": suites}
    if args.compare_baseline:
        summary["baseline_comparison"] = _compare_baseline(l2["fin"])
        summary["all_passed"] = summary["all_passed"] and summary["baseline_comparison"]["skill_wins"]

    write_json_atomic(root / "self_test_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
