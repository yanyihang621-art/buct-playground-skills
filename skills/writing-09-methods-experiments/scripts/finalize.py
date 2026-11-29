#!/usr/bin/env python3
"""Finalize Writing 09 Methods & Experiments deliverables, verify consistency, export formats, and bind output_contract."""

from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from doc_io import docx_passages, read_text, write_json_atomic, write_text_lf
from evidence import IndexStore
from export_manuscript import case_exports, export_manuscript
from output_contract import (
    allows_null,
    contract_issues,
    contract_specs,
    field_conforms,
    is_closed_contract,
    pick_status_value,
    required_contract_fields,
)
from param_matrix import render_parameter_matrix_md, render_provenance_scan_md, render_repro_gap_md
from verify_methods import verify_methods


_FIELD_ALIASES = {
    "param": "name", "parameter": "name",
    "file": "source", "path": "source",
    "excerpt": "quote", "snippet": "quote",
    "message": "question", "question": "question",
}


def _project_to_spec(value: Any, spec: Any) -> Any:
    """Project list/dict payloads into declared schema properties via aliases (respecting additionalProperties:false)."""
    if not isinstance(spec, dict):
        return value
    if isinstance(value, list) and isinstance(spec.get("items"), dict):
        return [_project_to_spec(item, spec["items"]) for item in value]
    if isinstance(value, dict) and isinstance(spec.get("properties"), dict):
        props = spec["properties"]
        closed_obj = spec.get("additionalProperties") is False
        out = {} if closed_obj else dict(value)
        for ck, cspec in props.items():
            if ck in value:
                out[ck] = _project_to_spec(value[ck], cspec)
            else:
                alias = _FIELD_ALIASES.get(ck)
                if alias and alias in value:
                    out[ck] = _project_to_spec(value[alias], cspec)
        return out
    return value


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _merge_matrix(matrix: dict, ledger: dict) -> dict:
    """Allow ledger.parameters and ledger.conflicts to enrich or refine auto-extracted matrix."""
    merged = {
        **matrix,
        "parameters": list(matrix.get("parameters", [])),
        "conflicts": list(matrix.get("conflicts", [])),
    }
    by_name = {p["name"]: p for p in merged["parameters"]}
    for item in ledger.get("parameters") or []:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        name = str(item["name"]).strip()
        if name in by_name:
            for k, v in item.items():
                if v not in (None, "", []):
                    by_name[name][k] = v
        else:
            new_row = {
                "name": name,
                "base_name": name.split(".")[-1],
                "scope": "",
                "value": item.get("value", ""),
                "unit": item.get("unit", ""),
                "target_component": item.get("target_component", ""),
                "effective_tier": item.get("effective_tier", "author_ledger"),
                "source": item.get("source", ""),
                "locator": item.get("locator", ""),
                "status": item.get("status", "consistent"),
                "all_observations": [],
            }
            merged["parameters"].append(new_row)
            by_name[name] = new_row
    for c in ledger.get("conflicts") or []:
        if isinstance(c, dict) and c not in merged["conflicts"]:
            merged["conflicts"].append(c)
    merged["parameter_count"] = len(merged["parameters"])
    return merged


def _render_repro_and_questions(repro_checks: dict, ingested: dict, ledger: dict, prov_scan: dict | None = None, is_zh: bool = False) -> str:
    lines = [render_repro_gap_md(repro_checks, ingested)]
    if prov_scan:
        lines.extend(["", render_provenance_scan_md(prov_scan, is_zh=is_zh)])
    questions = ledger.get("author_questions") or []
    limitations = ledger.get("limitations") or []
    if limitations:
        lines.extend(["", "## Limitations & Failure Modes" if not is_zh else "## 限制条件与失效场景"])
        for lim in limitations:
            lines.append(f"- {lim if isinstance(lim, str) else json.dumps(lim, ensure_ascii=False)}")
    if questions:
        lines.extend(["", "## Author Confirmation Questions" if not is_zh else "## 需作者确认事项"])
        for q in questions:
            if isinstance(q, dict):
                lines.append(f"- **{q.get('field', 'general')}**: {q.get('question', q.get('message', ''))}")
            else:
                lines.append(f"- {q}")
    return "\n".join(lines).rstrip() + "\n"


def _compute_diff(original_file: Optional[Path], input_dir: Path, chapter: str, out_dir: Path) -> Optional[str]:
    if original_file is None:
        return None
    candidate = original_file if original_file.is_file() else (input_dir / original_file)
    if not candidate.is_file():
        return None
    if candidate.suffix.lower() == ".docx":
        old = "\n".join(txt for _, _, txt in docx_passages(candidate))
    else:
        old = read_text(candidate)
    diff = list(difflib.unified_diff(old.splitlines(), chapter.splitlines(), fromfile=candidate.name, tofile="methods_and_experiments.md", lineterm=""))
    if not diff:
        return None
    write_text_lf(out_dir / "manuscript.diff", "\n".join(diff) + "\n")
    return "manuscript.diff"


def run_finalize(
    case_path: Path,
    work_dir: Path,
    out_dir: Path,
    *,
    draft_path: Optional[Path] = None,
    ledger_path: Optional[Path] = None,
    answer_path: Optional[Path] = None,
    original_file: Optional[Path] = None,
    manuscript_file: Optional[str] = None,
    formats: Optional[List[str]] = None,
    language_override: Optional[str] = None,
) -> int:
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    case_data = _load_json(case_path) if case_path.is_file() else {}
    contract = case_data.get("output_contract")
    meta = _load_json(work_dir / "meta.json")
    ingested = _load_json(work_dir / "ingested.json")
    matrix = _load_json(work_dir / "parameter_matrix.json")
    repro_checks = _load_json(work_dir / "repro_gap_scan.json")
    prov_file = work_dir / "provenance_scan.json"
    prov_scan = _load_json(prov_file) if prov_file.is_file() else {}
    index_entries = _load_json(work_dir / "index.json")
    index_store = IndexStore(index_entries)

    case_id = str(meta.get("case_id") or case_data.get("case_id") or "local_methods_case")
    lang = str(language_override or meta.get("language") or "en")
    is_zh = lang.lower().startswith(("zh", "chinese", "中文"))
    task_mode = str(meta.get("task_mode") or "full_methods_exp")

    if meta.get("unreadable") or not index_entries:
        status_val = pick_status_value(contract, "unable")
        closed = is_closed_contract(contract)
        specs = contract_specs(contract)
        res = build_empty_unable(case_id, status_val, ingested.get("issues", []), closed, specs)
        write_json_atomic(out_dir / "result.json", res)
        report_out = {
            "pass": False,
            "status": status_val,
            "must_fix": [{"check": "input", "reason": "no_readable_materials"}],
            "warnings_count": 0,
            "metrics": {},
        }
        write_json_atomic(work_dir / "validation_report.json", report_out)
        print(json.dumps(report_out))
        return 1

    d_file = draft_path or (work_dir / "draft.md")
    chapter_raw = d_file.read_text(encoding="utf-8-sig") if d_file.is_file() else ""

    l_file = ledger_path or (work_dir / "ledger.json")
    ledger = _load_json(l_file) if l_file.is_file() else {}
    if not isinstance(ledger, dict):
        ledger = {}

    a_file = answer_path or (work_dir / "answer.json")
    answer_data = _load_json(a_file) if a_file.is_file() else {}
    ans_fields: Dict[str, Any] = {}
    ans_status: Optional[str] = ledger.get("status")
    ans_uncertainties: list = []
    if isinstance(answer_data, dict):
        if isinstance(answer_data.get("fields"), dict):
            ans_fields.update(answer_data["fields"])
        else:
            ans_fields.update({k: v for k, v in answer_data.items() if k not in ("status", "uncertainties")})
        if isinstance(answer_data.get("status"), str):
            ans_status = answer_data["status"]
        if isinstance(answer_data.get("uncertainties"), list):
            ans_uncertainties.extend(answer_data["uncertainties"])

    merged_matrix = _merge_matrix(matrix, ledger)
    qa = verify_methods(chapter_raw, ingested, merged_matrix, ledger, index_store, task_mode=task_mode, provenance_scan=prov_scan)
    must_fix = list(qa["must_fix"])

    # Export manuscript & supporting tables
    case_formats, names = case_exports(case_data)
    if manuscript_file:
        names["md"] = manuscript_file
    if isinstance(ledger.get("artifact_names"), dict):
        names.update(ledger["artifact_names"])

    artifacts: Dict[str, str] = {}
    if chapter_raw.strip():
        artifacts, export_issues = export_manuscript(
            chapter_raw, out_dir, [*case_formats, *(formats or [])], names, lang
        )
        for ei in export_issues:
            must_fix.append({"check": "export", **ei})

    param_table_md = render_parameter_matrix_md(merged_matrix, is_zh=is_zh)
    repro_md = _render_repro_and_questions(repro_checks, ingested, ledger, prov_scan=prov_scan, is_zh=is_zh)

    write_text_lf(out_dir / "parameter_table.md", param_table_md)
    write_text_lf(out_dir / "reproducibility_and_questions.md", repro_md)
    artifacts["parameter_table_md"] = "parameter_table.md"
    artifacts["reproducibility_and_questions_md"] = "reproducibility_and_questions.md"

    sidecars = {
        "parameter_table": merged_matrix,
        "run_metrics": ingested.get("run_observations", []),
        "evidence_ledger": ledger,
        "qa_report": qa,
    }
    for sname, sdata in sidecars.items():
        write_json_atomic(out_dir / f"{sname}.json", sdata)
        artifacts[f"{sname}_json"] = f"{sname}.json"

    diff_file = _compute_diff(original_file, Path(meta["input_dir"]), chapter_raw, out_dir)
    if diff_file:
        artifacts["manuscript_diff"] = diff_file

    uncertainties = [*(ingested.get("issues") or []), *(ledger.get("uncertainties") or []), *ans_uncertainties]
    questions = ledger.get("author_questions") or []
    changes = ledger.get("change_records") or []
    claims = ledger.get("claim_evidence") or []
    derivations = ledger.get("derivations") or []
    sources_list = [{"doc_id": s["doc_id"], "file": s["path"], "role": s["role"]} for s in ingested.get("sources", [])]

    intent = "partial" if must_fix else "success"
    if ans_status in ("unable", "unverifiable", "refused"):
        intent = "unable"
    elif ans_status == "partial":
        intent = "partial"
    status_val = pick_status_value(contract, intent)

    planned_vs_executed = ledger.get("planned_vs_executed") or prov_scan.get("planned_vs_executed", [])
    negative_results = ledger.get("negative_results") or prov_scan.get("negative_results", [])
    experiment_alignment = ledger.get("experiment_alignment") or []
    failure_mode_audit = {
        "mode_1_signals": prov_scan.get("mode_1_signals", {}),
        "mode_3_seed_inventory": prov_scan.get("mode_3_seed_inventory", {}),
        "mode_4_fairness": prov_scan.get("mode_4_fairness", {}),
        "is_protocol_only": prov_scan.get("is_protocol_only", False),
    }

    products: Dict[str, Any] = {
        "case_id": case_id,
        "status": status_val,
        "language": lang,
        "manuscript": chapter_raw,
        "chapter": chapter_raw,
        "markdown": chapter_raw,
        "methods_and_experiments": chapter_raw,
        "main_result": chapter_raw,
        "manuscript_path": artifacts.get("methods_and_experiments_md"),
        "parameters": merged_matrix["parameters"],
        "parameter_table": param_table_md,
        "parameter_matrix": merged_matrix,
        "reproducibility_checklist": repro_md,
        "reproducibility": repro_md,
        "author_questions": questions,
        "questions": questions,
        "conflicts": merged_matrix.get("conflicts", []),
        "evidence": claims,
        "claim_evidence": claims,
        "source_map": claims,
        "derivations": derivations,
        "run_comparisons": derivations,
        "run_metrics": ingested.get("run_observations", []),
        "sources": sources_list,
        "change_records": changes,
        "uncertainties": uncertainties,
        "limitations": ledger.get("limitations") or uncertainties,
        "planned_vs_executed": planned_vs_executed,
        "negative_results": negative_results,
        "experiment_alignment": experiment_alignment,
        "failure_mode_audit": failure_mode_audit,
        "artifacts": artifacts,
        "metrics": qa["metrics"],
        "verification": qa["checks"],
    }
    for ext in ("md", "docx", "tex", "pdf", "png"):
        p = artifacts.get(f"methods_and_experiments_{ext}")
        if p:
            products[f"manuscript_{ext}"] = p
            products[f"{ext}_path"] = p
            products[f"output_{ext}"] = p
            if ext in ("pdf", "png"):
                products[f"preview_{ext}"] = p
                products[f"{ext}_preview"] = p

    closed = is_closed_contract(contract)
    specs = contract_specs(contract)
    required = required_contract_fields(contract)

    methods_report = {
        "schema_version": "writing-09-methods-result/v3",
        "challenge_id": "product-arena-05-64faa4a2",
        "case_id": case_id,
        "status": status_val,
        "language": lang,
        "task_mode": task_mode,
        "summary": (
            f"{status_val}. {len(sources_list)} source(s), {merged_matrix['parameter_count']} parameter(s), "
            f"{len(claims)} claim link(s), {len(questions)} author question(s)."
        ),
        "methods_and_experiments": chapter_raw,
        "metrics": qa["metrics"],
        "artifacts": artifacts,
        "sources": sources_list,
        "parameters": merged_matrix["parameters"],
        "conflicts": merged_matrix.get("conflicts", []),
        "claim_evidence": claims,
        "derivations": derivations,
        "change_records": changes,
        "author_questions": questions,
        "uncertainties": uncertainties,
        "planned_vs_executed": planned_vs_executed,
        "negative_results": negative_results,
        "experiment_alignment": experiment_alignment,
        "failure_mode_audit": failure_mode_audit,
        "verification": {
            "passed": len(must_fix) == 0,
            "checks": qa["checks"],
            "must_fix": must_fix,
            "warnings_count": len(qa["warnings"]),
        },
    }
    write_json_atomic(out_dir / "methods_report.json", methods_report)

    result: Dict[str, Any] = {} if closed else dict(methods_report)
    for key, spec in specs.items():
        if key in ans_fields:
            result[key] = ans_fields[key]
            continue
        if key == "case_id":
            result[key] = case_id
            continue
        if key == "status":
            result[key] = status_val
            continue
        if key in products and products[key] is not None:
            candidate = _project_to_spec(products[key], spec)
            if field_conforms(spec, candidate, contract):
                result[key] = candidate
        if key not in result and key in required:
            result[key] = None if allows_null(spec, contract) else ([] if isinstance(spec, dict) and spec.get("type") == "array" else "")

    if not closed:
        for k, v in ans_fields.items():
            if k not in result:
                result[k] = v
    else:
        result = {k: v for k, v in result.items() if k in set(specs.keys())}

    c_issues = contract_issues(contract, result)
    for ci in c_issues:
        must_fix.append({"check": "contract", **ci})
    if must_fix and "status" in result:
        result["status"] = pick_status_value(contract, "partial")

    write_json_atomic(out_dir / "result.json", result)
    report_out = {
        "pass": len(must_fix) == 0,
        "status": result.get("status"),
        "must_fix": must_fix,
        "warnings_count": len(qa["warnings"]),
        "metrics": qa["metrics"],
    }
    write_json_atomic(work_dir / "validation_report.json", report_out)
    print(json.dumps(report_out, ensure_ascii=False))
    return 0 if report_out["pass"] else 1


def build_empty_unable(case_id: str, status_val: str, issues: list, closed: bool, specs: dict) -> dict:
    if not closed:
        return {
            "schema_version": "writing-09-methods-result/v3",
            "challenge_id": "product-arena-05-64faa4a2",
            "case_id": case_id,
            "status": status_val,
            "summary": "No readable experimental materials found.",
            "uncertainties": issues,
            "verification": {"passed": False, "must_fix": [{"code": "no_readable_materials"}]},
        }
    skel = {}
    for k, spec in specs.items():
        if k == "case_id":
            skel[k] = case_id
        elif k == "status":
            skel[k] = status_val
        elif k == "uncertainties":
            skel[k] = issues
        else:
            skel[k] = [] if isinstance(spec, dict) and spec.get("type") == "array" else ""
    return skel


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify and finalize Writing 09 Methods & Experiments deliverables.")
    parser.add_argument("--case", default="/input/case.json")
    parser.add_argument("--work", default="/app/work/w09")
    parser.add_argument("--out", default="/app/output")
    parser.add_argument("--draft", type=Path, default=None)
    parser.add_argument("--ledger", type=Path, default=None)
    parser.add_argument("--answer", type=Path, default=None)
    parser.add_argument("--original-file", type=Path, default=None)
    parser.add_argument("--manuscript-file", default=None)
    parser.add_argument("--language", default=None)
    parser.add_argument("--format", action="append", default=[], choices=("md", "docx", "tex", "pdf", "png"))
    args = parser.parse_args()

    return run_finalize(
        Path(args.case),
        Path(args.work),
        Path(args.out),
        draft_path=args.draft,
        ledger_path=args.ledger,
        answer_path=args.answer,
        original_file=args.original_file,
        manuscript_file=args.manuscript_file,
        formats=args.format,
        language_override=args.language,
    )


if __name__ == "__main__":
    raise SystemExit(main())
