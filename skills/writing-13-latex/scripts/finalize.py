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

from build_evidence import apply_contract, copy_sources, project_contract_result, publish_exports, source_diff, summarize_diff_integrity
from compile_latex import compile_latex_project
from contract_delivery import pick_status_value
from inspect_project import inspect_latex_project
from lint_and_fix_tex import lint_and_fix_project
from manuscript_checks import check_manuscript
from tex_utils import sha256_file, write_json_atomic
from verify_manuscript import verify


def read_object(path: Path) -> Dict[str, Any]:
    obj = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(obj, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return obj


def empty_build() -> Dict[str, Any]:
    return {
        "manifest": {
            "schema_version": "writing-13-build-manifest/v1", "status": "failed",
            "engine": "undetermined", "bib_tool": None, "main_tex": None,
            "passes_executed": [], "page_count": 0, "pdf_sha256": None,
            "rendered_unresolved_markers": [], "previews": [], "output_pdf": None, "repro_command": None,
        },
        "diagnostics": {
            "schema_version": "writing-13-diagnostics/v1", "error_count": 1, "warning_count": 0,
            "diagnostics": [], "rerun_requested": False, "has_undefined_refs": False,
            "has_undefined_cites": False, "overfull_hbox_count": 0, "root_causes": [{"category": "missing_main_tex"}],
        },
    }


def select_engine(pmap: dict, hint: Optional[str]) -> str:
    engine = str(hint or pmap.get("recommended_engine", "pdflatex")).strip().lower()
    if engine not in {"pdflatex", "xelatex", "lualatex"}:
        raise ValueError(f"Unsupported TeX engine {engine!r}")
    return engine


def _safe_main_hint(root: Path, hint: Optional[str]) -> Optional[str]:
    if not hint:
        return None
    path = (root / hint).resolve()
    if not path.is_relative_to(root):
        raise ValueError("main_tex must be inside the source project")
    return path.relative_to(root).as_posix()


def copy_build_logs(build: dict, root: Path, pmap: dict, evidence: Path, name: str) -> None:
    if not pmap.get("found"):
        return
    main = root / pmap["main_tex"]
    paths = []
    for ext in (".log", ".blg"):
        log = main.with_suffix(ext)
        if log.is_file():
            dest = evidence / (name + ext)
            shutil.copy2(log, dest)
            paths.append("evidence/" + dest.name)
    build["diagnostics"]["log_file"] = next((p for p in paths if p.endswith(".log")), None)
    build["diagnostics"]["log_files"] = paths
    build["manifest"]["build_logs"] = paths


def build_measurements(build: dict, found: bool, *, skipped: bool = False) -> Dict[str, Any]:
    if skipped:
        return {"attempted": False, "reason": "Original build deferred during the draft pass."}
    if not found:
        return {"attempted": False, "reason": "No matching TeX entrypoint in this revision."}
    manifest, diag = build["manifest"], build["diagnostics"]
    return {
        "attempted": bool(manifest["passes_executed"]),
        "entrypoint": manifest["main_tex"], "engine": manifest["engine"],
        "version": manifest.get("engine_version"), "status": manifest["status"],
        "passes": [{"tool": p["tool"], "exit_code": p["returncode"]} for p in manifest["passes_executed"]],
        "error_count": diag["error_count"], "warnings": diag["warning_count"],
        "overfull_hboxes": diag["overfull_hbox_count"],
        "page_boundary_check": manifest.get("layout_audit", {}).get("status", "unverified"),
        "unresolved_keys": diag.get("unresolved_keys", []),
        "page_count": manifest["page_count"], "pdf_sha256": manifest["pdf_sha256"],
        "diagnostic_logs": manifest.get("build_logs", []),
    }


def review_data(report: dict) -> None:
    for field in ("source_mapping", "task_checks", "change_records", "uncertainties", "confirmed_comments"):
        entries = report.get(field, [])
        if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
            raise ValueError(f"report.{field} must be a list of objects")
    if not isinstance(report.get("contract_values", {}), dict):
        raise ValueError("report.contract_values must be an object")


def copy_unbuilt_project(source: Path, dest: Path, hint: Optional[str], build_cwd: Optional[str]) -> Dict[str, Any]:
    pmap = inspect_latex_project(source, main_tex_hint=_safe_main_hint(source, hint), build_cwd_hint=build_cwd)
    omit = []
    if pmap.get("found"):
        main = Path(pmap["main_tex"])
        omit = [main.with_suffix(ext) for ext in (".pdf", ".log", ".blg", ".out")]
    copy_sources(source, dest, skip_case=True, omit=omit)
    return pmap


def publish(stage: Path, output: Path) -> None:
    core = {"evidence", "previews", "latex_project"}
    names = sorted(core)
    extras = {
        p.relative_to(stage).as_posix(): sha256_file(p)
        for p in sorted(stage.rglob("*"))
        if p.relative_to(stage).parts[0] not in core and p.relative_to(stage) != Path("result.json") and p.is_file()
    }
    names.extend(extras)
    ledger = Path("evidence") / "published_files.json"
    if (output / ledger).is_file():
        for rel, digest in read_object(output / ledger).items():
            relative = Path(rel)
            if (relative.is_absolute() or relative.anchor or ".." in relative.parts or not relative.parts
                    or relative.parts[0] in core | {"result.json"} or relative.parts[0].startswith(".")):
                continue
            path = (output / rel).resolve()
            if rel not in extras and path.is_relative_to(output) and path.is_file() and sha256_file(path) == digest:
                names.append(rel)
    write_json_atomic(stage / ledger, extras)
    old = output / "evidence" / "delivery_record.json"
    if not old.is_file():
        old = output / "result.json"
    if old.is_file():
        old_artifacts = read_object(old).get("artifacts") or {}
        if isinstance(old_artifacts, dict):
            if old_artifacts.get("evidence_checks_json") == "evidence_checks.json" and "evidence_checks.json" not in names:
                names.append("evidence_checks.json")
            old_pdf = old_artifacts.get("output_pdf")
            if isinstance(old_pdf, str):
                path = (output / old_pdf).resolve()
                if path.parent == output and path.suffix.lower() == ".pdf" and path.name not in names:
                    names.append(path.name)
    names.append("result.json")
    backup = stage / ".previous"
    backup.mkdir()
    installed, saved = [], []
    try:
        for name in names:
            target = output / name
            if (not target.resolve().is_relative_to(output) or target.is_symlink()
                    or any(p.is_symlink() for p in target.parents if p.is_relative_to(output))):
                raise ValueError(f"Refusing to publish through a symlink at {target}")
            if name not in core and target.is_dir():
                raise ValueError(f"Requested file conflicts with an existing directory: {target}")
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                (backup / name).parent.mkdir(parents=True, exist_ok=True)
                target.replace(backup / name)
                saved.append(name)
            if (stage / name).exists():
                (stage / name).replace(target)
                installed.append(name)
    except BaseException:
        for name in reversed(installed):
            (output / name).replace(stage / name)
        for name in reversed(saved):
            (backup / name).replace(output / name)
        raise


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
            diff_integrity = summarize_diff_integrity(original, delivery, file_changes)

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
            "diff_integrity": diff_integrity,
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
            if manifest.get("status") == "failed":
                warnings.append({"code": "compile_failed_honest_report", "category": item.get("category"), "message": item.get("message")})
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
                "diff_integrity": diff_integrity,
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
