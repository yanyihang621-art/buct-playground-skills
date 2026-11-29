#!/usr/bin/env python3
"""Finalize Writing 13 deliverables: compile, clean-repro check, 7-check verification, evidence, and contract output."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from build_evidence import apply_contract, copy_sources, project_contract_result, publish_exports, source_diff
from build_latex_result import build_measurements, copy_build_logs, copy_unbuilt_project, empty_build, publish, read_object, review_data, select_engine
from compile_latex import compile_latex_project
from inspect_project import inspect_latex_project
from lint_and_fix_tex import lint_and_fix_project
from manuscript_checks import check_manuscript
from output_contract import pick_status_value
from tex_utils import write_json_atomic
from verify_manuscript import verify


def run_finalize(
    *,
    case_path: Path = Path("/input/case.json"),
    work_dir: Path = Path("/app/work/w13"),
    out_dir: Path = Path("/app/output"),
    report_path: Optional[Path] = None,
    answer_path: Optional[Path] = None,
    main_tex: Optional[str] = None,
    engine: Optional[str] = None,
    build_cwd: Optional[str] = None,
    verify_repro: bool = False,
    no_previews: bool = False,
) -> Dict[str, Any]:
    work = work_dir.resolve()
    output = out_dir.resolve()
    work.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)

    state_file = work / "prepare_state.json"
    state = read_object(state_file) if state_file.is_file() else {}
    case_file = Path(case_path if case_path.is_file() else state.get("case_path") or (Path(state.get("input_dir", "/input")) / "case.json"))
    case = read_object(case_file) if case_file.is_file() else {}

    rep_file = report_path or (work / "report.json")
    report = read_object(rep_file) if rep_file.is_file() else {}
    review_data(report)

    ans_file = answer_path or (work / "answer.json")
    answer_data = read_object(ans_file) if ans_file.is_file() else None
    ans_fields: Dict[str, Any] = {}
    ans_status: Optional[str] = None
    ans_uncertainties: list = []
    if isinstance(answer_data, dict):
        if isinstance(answer_data.get("fields"), dict):
            ans_fields = dict(answer_data["fields"])
        else:
            ans_fields = {k: v for k, v in answer_data.items() if k not in ("status", "uncertainties")}
        if isinstance(answer_data.get("status"), str):
            ans_status = answer_data["status"]
        if isinstance(answer_data.get("uncertainties"), list):
            ans_uncertainties = list(answer_data["uncertainties"])

    baseline_dir = work / "baseline" if (work / "baseline").is_dir() else Path(state.get("input_dir", case_file.parent)).resolve()
    edited_dir = work / "project" if (work / "project").is_dir() else baseline_dir
    material_dir = Path(state.get("input_dir") or case_file.parent).resolve()

    entry = main_tex or case.get("main_tex") or state.get("main_tex")
    engine_hint = engine or case.get("engine") or state.get("engine")
    cwd_hint = build_cwd if build_cwd is not None else (case.get("build_cwd") if "build_cwd" in case else state.get("build_cwd"))
    do_prev = False if no_previews else case.get("render_previews", True)

    with tempfile.TemporaryDirectory(dir=output, prefix=".latex-stage-") as stmp:
        stage_out = Path(stmp)
        evidence, previews, delivery = (stage_out / name for name in ("evidence", "previews", "latex_project"))
        for d in (evidence, previews, delivery):
            d.mkdir()

        with tempfile.TemporaryDirectory(dir=work, prefix="latex-final-") as btmp:
            scratch = Path(btmp)
            original = scratch / "original"
            final = scratch / "final"
            original_map = copy_unbuilt_project(baseline_dir, original, case.get("main_tex") or entry, case.get("build_cwd"))
            pmap = copy_unbuilt_project(edited_dir, final, entry, cwd_hint)
            lint = lint_and_fix_project(final, pmap["main_tex"], apply_fixes=False) if pmap.get("found") else {"changes_applied": [], "static_issues": []}

            shutil.copytree(final, delivery, dirs_exist_ok=True)
            file_changes, source_index = source_diff(original, delivery, evidence)

            built = empty_build()
            if pmap.get("found"):
                built = compile_latex_project(
                    final, pmap["main_tex"], engine=select_engine(pmap, engine_hint),
                    bib_tool=pmap.get("bib_tool"), previews_dir=previews if do_prev else None,
                    timeout_s=60, build_cwd_hint=cwd_hint, verify_clean_repro=verify_repro,
                )
                copy_build_logs(built, final, pmap, evidence, "final")

            init_file = work / "initial_build.json"
            if init_file.is_file():
                init = read_object(init_file)
            elif original_map.get("found"):
                init = compile_latex_project(
                    original, original_map["main_tex"], engine=select_engine(original_map, engine_hint),
                    bib_tool=original_map.get("bib_tool"), timeout_s=35, build_cwd_hint=case.get("build_cwd"),
                )
                copy_build_logs(init, original, original_map, evidence, "initial")
                write_json_atomic(init_file, init)
            else:
                init = empty_build()

            manifest, diagnostics = built["manifest"], built["diagnostics"]
            if manifest.get("output_pdf"):
                pdf = Path(manifest["output_pdf"])
                shutil.copy2(pdf, stage_out / pdf.name)
                manifest["output_pdf"] = pdf.name
            manifest["previews"] = [Path(p).relative_to(stage_out).as_posix() for p in manifest.get("previews", [])]
            if manifest.get("repro_script"):
                repro = Path(manifest["repro_script"])
                if repro.is_file():
                    repro_out = delivery / repro.relative_to(final)
                    if repro_out.exists() and repro.read_bytes() != repro_out.read_bytes():
                        repro_out = repro_out.with_name("reproduce_submission.sh")
                    shutil.copy2(repro, repro_out)
                    manifest["repro_script"] = repro_out.relative_to(stage_out).as_posix()
                else:
                    manifest["repro_script"] = None

        pmap["project_dir"] = "latex_project"
        manifest["packages_detected"] = pmap.get("packages", [])
        write_json_atomic(evidence / "project_map.json", pmap)
        write_json_atomic(evidence / "diagnostics_initial.json", init["diagnostics"])
        write_json_atomic(evidence / "diagnostics_final.json", diagnostics)
        write_json_atomic(evidence / "build_manifest.json", manifest)
        write_json_atomic(evidence / "source_inventory.json", source_index)
        write_json_atomic(evidence / "file_changes.json", file_changes)
        write_json_atomic(evidence / "build_comparison.json", {
            "scope": "Observed original and revised source builds in the current environment.",
            "original": build_measurements(init, original_map.get("found")),
            "revised": build_measurements(built, pmap.get("found")),
            "changed_source_files": [item["file"] for item in file_changes],
        })
        if rep_file.is_file():
            write_json_atomic(evidence / "case_review.json", report)

        checks = report.get("task_checks", [])
        unresolved = manifest.get("rendered_unresolved_markers") or []
        warnings = list(report.get("uncertainties", [])) + ans_uncertainties
        must_fix: list = []

        layout = manifest.get("layout_audit", {})
        clipped_pages = sorted({item["page"] for item in layout.get("findings", []) if item.get("severity") == "error"})
        review_pages = sorted({item["page"] for item in layout.get("findings", []) if item.get("severity") in ("error", "review")})
        if clipped_pages:
            must_fix.append({"check": "layout_no_clipping", "code": "page_boundary_clipped", "pages": clipped_pages})
        elif review_pages:
            warnings.append({"code": "page_boundary_review", "pages": review_pages})

        for item in pmap.get("missing_assets", []):
            warnings.append({"code": "missing_asset", "detail": item})
        for item in lint.get("static_issues", []):
            warnings.append({"code": "static_lint_issue", **item})
        for item in diagnostics.get("root_causes", []):
            must_fix.append({"check": "compile_zero_errors", "code": "compile_root_cause", **item})
        if unresolved:
            must_fix.append({"check": "zero_unresolved_refs_cites", "code": "rendered_unresolved_markers", "items": unresolved})
        if diagnostics.get("has_undefined_refs") or diagnostics.get("has_undefined_cites"):
            must_fix.append({"check": "zero_unresolved_refs_cites", "code": "unresolved_log_reference", "keys": diagnostics.get("unresolved_keys")})

        blockers = [c for c in checks if c.get("passed") is False or (
            c.get("status") and str(c["status"]).lower() not in {"pass", "passed", "ok", "verified", "completed", "met", "satisfied", "not_applicable", "n/a"}
        )]
        if blockers:
            must_fix.append({"check": "task_requirements", "code": "open_task_requirements", "checks": blockers})

        pdf_ok = bool(manifest.get("output_pdf") and manifest["page_count"] > 0)
        previews_ok = (not do_prev) or bool(manifest["previews"])
        if pdf_ok and not previews_ok:
            must_fix.append({"check": "reproducible_delivery", "code": "preview_unavailable"})
        if verify_repro and manifest.get("repro_verified") and not manifest["repro_verified"].get("passed"):
            must_fix.append({"check": "reproducible_delivery", "code": "clean_repro_failed", **manifest["repro_verified"]})

        artifacts: Dict[str, Any] = {
            "main_tex": f"latex_project/{pmap['main_tex']}" if pmap.get("found") else None,
            "latex_project_dir": "latex_project",
            "output_pdf": manifest.get("output_pdf"),
            "previews": manifest["previews"],
            "build_repro_sh": manifest.get("repro_script"),
            "build_manifest_json": "evidence/build_manifest.json",
            "project_map_json": "evidence/project_map.json",
            "diagnostics_initial_json": "evidence/diagnostics_initial.json",
            "diagnostics_final_json": "evidence/diagnostics_final.json",
            "patch_diff": "evidence/patch.diff",
            "source_inventory_json": "evidence/source_inventory.json",
            "build_comparison_json": "evidence/build_comparison.json",
            "file_changes_json": "evidence/file_changes.json",
        }
        if rep_file.is_file():
            artifacts["case_review_json"] = "evidence/case_review.json"

        placeholders_ok = True
        if pmap.get("found"):
            mcheck = check_manuscript(delivery, pmap["main_tex"], stage_out / artifacts["output_pdf"] if artifacts["output_pdf"] else None)
            write_json_atomic(evidence / "manuscript_checks.json", mcheck)
            artifacts["manuscript_checks_json"] = "evidence/manuscript_checks.json"
            if mcheck["blockers"]:
                placeholders_ok = False
                must_fix.append({"check": "no_template_placeholders", "code": "manuscript_template_fields", "blockers": mcheck["blockers"]})
            elif mcheck["review"]:
                warnings.append({"code": "manuscript_template_review", "review": mcheck["review"]})

        evidence_checks = None
        source_ev_ok = True
        if (work / "materials.json").is_file() and rep_file.is_file():
            try:
                evidence_checks = verify(material_dir, work, delivery, rep_file, stage_out / artifacts["output_pdf"] if artifacts["output_pdf"] else None)
            except (OSError, KeyError, TypeError, ValueError) as exc:
                evidence_checks = {"checked": 0, "verified": 0, "needs_manual_review": 0, "failed": 1, "error": str(exc), "checks": []}
            write_json_atomic(stage_out / "evidence_checks.json", evidence_checks)
            artifacts["evidence_checks_json"] = "evidence_checks.json"
            if evidence_checks["failed"]:
                source_ev_ok = False
                must_fix.append({"check": "source_evidence_verified", "code": "source_evidence_check_failed", "path": "evidence_checks.json"})
            if evidence_checks["needs_manual_review"]:
                warnings.append({"code": "source_evidence_needs_manual_review", "count": evidence_checks["needs_manual_review"]})

        repro_ok = bool(manifest.get("repro_script")) and previews_ok and (not verify_repro or (manifest.get("repro_verified") or {}).get("passed", False))
        checks_7 = {
            "compile_zero_errors": diagnostics["error_count"] == 0 and pdf_ok,
            "zero_unresolved_refs_cites": not unresolved and not diagnostics.get("has_undefined_refs") and not diagnostics.get("has_undefined_cites"),
            "layout_no_clipping": not clipped_pages,
            "no_template_placeholders": placeholders_ok,
            "source_evidence_verified": source_ev_ok,
            "reproducible_delivery": repro_ok,
            "contract_and_artifacts": True,
        }

        case_id = case.get("case_id") or state.get("case_id") or "local_latex_case"
        contract = case.get("output_contract")
        intent = "unable" if manifest["status"] == "failed" else ("partial" if must_fix else "success")
        if ans_status in ("unable", "failed", "refused", "unverifiable"):
            intent = "unable"
        elif ans_status == "partial" and intent == "success":
            intent = "partial"
        status_val = pick_status_value(contract, intent)
        build_status = manifest["status"]
        case_status = "failed" if manifest["status"] == "failed" else ("complete" if not must_fix else "partial")

        initial_errors = init["diagnostics"]["error_count"] if original_map.get("found") else None
        result: Dict[str, Any] = {
            "schema_version": "writing-13-latex-result/v2",
            "challenge_id": "product-arena-07-865de7e4",
            "case_id": case_id,
            "status": status_val,
            "build_status": build_status,
            "case_status": case_status,
            "main_result": {"editable_source": artifacts["main_tex"], "pdf": artifacts["output_pdf"]},
            "metrics": {
                "initial_error_count": initial_errors,
                "final_error_count": diagnostics["error_count"],
                "overfull_hbox_count": diagnostics["overfull_hbox_count"],
                "rendered_unresolved_count": len(unresolved),
                "page_count": manifest["page_count"],
                "layout_clipped_pages": clipped_pages,
                "layout_review_pages": review_pages,
                "passes_count": len(manifest["passes_executed"]),
            },
            "artifacts": artifacts,
            "source_mapping": report.get("source_mapping", []),
            "task_checks": checks,
            "change_records": report.get("change_records", []) + lint.get("changes_applied", []) + file_changes,
            "uncertainties": warnings,
            "summary": report.get("summary") or (
                f"{manifest.get('engine', 'LaTeX')}: {manifest['page_count']} pages, "
                f"{diagnostics['error_count']} final errors, {len(file_changes)} changed files."
            ),
            "verification": {
                "passed": len(must_fix) == 0,
                "checks": checks_7,
                "must_fix": must_fix,
                "warnings_count": len(warnings),
                "pdf_nonempty": pdf_ok,
                "page_boundary_check": layout.get("status", "unverified"),
                "zero_unresolved_rendered": pdf_ok and not unresolved,
                "repro_script_emitted": bool(manifest.get("repro_script")),
                "repro_verified": manifest.get("repro_verified"),
                "reviewed_task_checks": len(checks),
                "source_mapping_entries": len(report.get("source_mapping", [])),
            },
        }
        if evidence_checks is not None:
            result["verification"]["source_evidence"] = {
                k: evidence_checks[k] for k in ("checked", "verified", "failed", "needs_manual_review")
            }

        export_issues = publish_exports(stage_out, report)
        merged_custom = {**(report.get("contract_values") or {}), **ans_fields}
        apply_contract(result, contract, merged_custom, output_dir=stage_out, export_issues=export_issues)
        c_issues = result["verification"].get("contract_issues", [])
        if c_issues:
            checks_7["contract_and_artifacts"] = False
            must_fix.append({"check": "contract_and_artifacts", "code": "output_contract_gap", "details": c_issues})
            result["verification"]["passed"] = False
            result["case_status"] = "failed" if manifest["status"] == "failed" else "partial"
            result["status"] = pick_status_value(contract, "unable" if manifest["status"] == "failed" else "partial")

        write_json_atomic(evidence / "delivery_record.json", result)
        projected = project_contract_result(result, contract)
        write_json_atomic(stage_out / "result.json", projected)
        publish(stage_out, output)

    return {
        "result": result,
        "projected": projected,
        "manifest": manifest,
        "diagnostics": diagnostics,
        "init_diagnostics": init["diagnostics"],
        "must_fix": must_fix,
        "warnings": warnings,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--work", default="/app/work/w13")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--report", type=Path, default=None)
    ap.add_argument("--answer", type=Path, default=None)
    ap.add_argument("--main-tex", default=None)
    ap.add_argument("--engine", choices=("pdflatex", "xelatex", "lualatex"), default=None)
    ap.add_argument("--build-cwd", default=None)
    ap.add_argument("--verify-repro", action="store_true")
    ap.add_argument("--no-previews", action="store_true")
    args = ap.parse_args()

    res = run_finalize(
        case_path=Path(args.case),
        work_dir=Path(args.work),
        out_dir=Path(args.out),
        report_path=args.report,
        answer_path=args.answer,
        main_tex=args.main_tex,
        engine=args.engine,
        build_cwd=args.build_cwd,
        verify_repro=args.verify_repro,
        no_previews=args.no_previews,
    )
    dr = res["result"]
    print(json.dumps({
        "case_id": dr["case_id"],
        "status": res["projected"].get("status"),
        "build_status": dr["build_status"],
        "case_status": dr["case_status"],
        "must_fix_count": len(res["must_fix"]),
        "warnings_count": len(res["warnings"]),
        "must_fix": res["must_fix"][:10],
        "metrics": dr["metrics"],
        "artifacts": dr["artifacts"],
    }, ensure_ascii=False))
    return 0 if not res["must_fix"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
