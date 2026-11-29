#!/usr/bin/env python3
"""Prepare Writing 09 workspace: multi-format ingestion, 4-tier parameter matrix, run metrics, repro pre-scan, case_brief.md, and skeleton result.json."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from doc_io import write_json_atomic, write_text_lf
from exp_ingest import export_readers_and_index, ingest_experiment_materials
from output_contract import build_skeleton, format_contract_tree, is_closed_contract, pick_status_value
from param_matrix import (
    reconcile_parameters,
    render_parameter_matrix_md,
    render_provenance_scan_md,
    render_repro_gap_md,
    render_run_metrics_md,
    scan_failure_modes_and_provenance,
    scan_repro_gaps,
)

_SKIP_BRIEF_KEYS = {"case_id", "output_contract", "expected_output", "schema"}


def _detect_task_mode(case_data: dict, task_md_text: str) -> str:
    blob = " ".join([
        str(case_data.get("task_type") or ""),
        str(case_data.get("instructions") or ""),
        str(case_data.get("requirements") or ""),
        task_md_text[:1000],
    ]).casefold()
    if re.search(r"\b(?:revise|revision|polish|update|correct)\b|修改|润色|修订|校对", blob) and not re.search(r"write from scratch|从头撰写", blob):
        return "revision"
    if re.search(r"reproduc.*audit|checklist only|复现核查|仅复现", blob):
        return "repro_audit"
    if re.search(r"methods only|only.{0,20}methods|仅.{0,6}方法", blob):
        return "methods_only"
    if re.search(r"experiments? only|only.{0,20}experiments?|仅.{0,6}实验", blob):
        return "experiments_only"
    return "full_methods_exp"


def _detect_language(case_data: dict, ingested: dict) -> str:
    for k in ("output_language", "language", "lang"):
        val = case_data.get(k)
        if isinstance(val, str) and val.strip():
            return "zh" if val.strip().lower().startswith("zh") or "中文" in val else "en"
    instr = str(case_data.get("instructions") or case_data.get("requirements") or "")
    if re.search(r"中文|汉语|Chinese", instr, re.I):
        return "zh"
    if re.search(r"English|英文|英语", instr, re.I):
        return "en"
    zh_chars = sum(len(re.findall(r"[\u4e00-\u9fff]", p["text"])) for p in ingested.get("passages", [])[:25])
    return "zh" if zh_chars > 80 else "en"


def _build_case_brief(
    case_id: str,
    case_data: dict,
    task_md_path: Optional[Path],
    contract: Any,
    ingested: dict,
    matrix: dict,
    repro_checks: dict,
    prov_scan: dict,
    task_mode: str,
    language: str,
    work_dir: Path,
) -> str:
    lines: List[str] = [
        f"# Case Brief — {case_id}",
        f"- Detected Language: `{language}` | Task Mode: `{task_mode}`",
        f"- Sources: {len(ingested.get('sources', []))} | Parameters: {matrix.get('parameter_count', 0)} | Run Metrics: {len(ingested.get('run_observations', []))} | Conflicts: {len(matrix.get('conflicts', []))}",
        "",
        "## 1. Task Instructions & Case Fields (Untruncated)",
    ]
    for k, v in case_data.items():
        if k in _SKIP_BRIEF_KEYS:
            continue
        if isinstance(v, str) and v.strip():
            lines.extend([f"### `{k}`", v.strip(), ""])
        elif isinstance(v, (list, dict)) and v:
            lines.extend([f"### `{k}`", "```json", json.dumps(v, ensure_ascii=False, indent=2), "```", ""])

    if task_md_path and task_md_path.is_file():
        txt = task_md_path.read_text(encoding="utf-8-sig", errors="replace").strip()
        if txt:
            lines.extend(["### `task.md`", txt, ""])

    lines.extend([
        "## 2. Output Contract",
        "```text",
        format_contract_tree(contract, max_len=24000),
        "```",
        "",
        f"## 3. Source Files & Readers ({len(ingested.get('sources', []))})",
        "| doc_id | Path | Role | Format | Passages | Reader |",
        "|---|---|---|---|---:|---|",
    ])
    for s in ingested.get("sources", []):
        rpath = work_dir / "reader" / f"{s['doc_id']}.md"
        lines.append(
            f"| `{s['doc_id']}` | `{s['path']}` | `{s['role']}` | `{s['format']}` | {s['passage_count']} | `{rpath if rpath.is_file() else '-'}` |"
        )
    lines.extend([
        "",
        "## 4. Parameter Provenance, Run Metrics & Reproducibility Pre-Scan",
        f"- Parameter Matrix: `{work_dir / 'parameter_matrix.md'}`",
        f"- Run & Baseline Metrics: `{work_dir / 'run_metrics.md'}`",
        f"- Reproducibility Gap Pre-Scan: `{work_dir / 'repro_gap_scan.md'}`",
        "",
        render_parameter_matrix_md(matrix, is_zh=(language == "zh")),
        "",
        render_run_metrics_md(ingested.get("run_observations", []), max_rows=30),
        "",
        render_repro_gap_md(repro_checks, ingested),
        "",
        render_provenance_scan_md(prov_scan, is_zh=(language == "zh")),
    ])
    return "\n".join(lines).rstrip() + "\n"


def run_prepare(
    input_dir: Path,
    case_path: Path,
    work_dir: Path,
    out_dir: Path,
    *,
    ocr_mode: str = "auto",
) -> Dict[str, Any]:
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    case_data: Dict[str, Any] = {}
    if case_path.is_file():
        case_data = json.loads(case_path.read_text(encoding="utf-8-sig"))
    case_id = str(case_data.get("case_id") or "local_methods_case")

    ingested = ingest_experiment_materials(
        input_dir,
        case_data if case_data else None,
        parse_work_dir=work_dir / "parsed",
        ocr_mode=ocr_mode,
    )
    index_entries = export_readers_and_index(ingested, work_dir)
    matrix = reconcile_parameters(ingested.get("param_observations", []))
    repro_checks = scan_repro_gaps(ingested, matrix)
    prov_scan = scan_failure_modes_and_provenance(ingested, matrix, case_data)

    task_md = (case_path.parent / "task.md") if case_path.is_file() else (input_dir / "task.md")
    if not task_md.is_file() and (input_dir / "task.md").is_file():
        task_md = input_dir / "task.md"
    task_md_text = task_md.read_text(encoding="utf-8-sig", errors="replace") if task_md.is_file() else ""

    task_mode = _detect_task_mode(case_data, task_md_text)
    language = _detect_language(case_data, ingested)

    write_json_atomic(work_dir / "ingested.json", ingested)
    write_json_atomic(work_dir / "index.json", index_entries)
    write_json_atomic(work_dir / "parameter_matrix.json", matrix)
    write_json_atomic(work_dir / "run_metrics.json", ingested.get("run_observations", []))
    write_json_atomic(work_dir / "repro_gap_scan.json", repro_checks)
    write_json_atomic(work_dir / "provenance_scan.json", prov_scan)
    write_text_lf(work_dir / "parameter_matrix.md", render_parameter_matrix_md(matrix, is_zh=(language == "zh")))
    write_text_lf(work_dir / "run_metrics.md", render_run_metrics_md(ingested.get("run_observations", [])))
    write_text_lf(work_dir / "repro_gap_scan.md", render_repro_gap_md(repro_checks, ingested))

    all_unreadable = not index_entries
    meta_payload = {
        "case_id": case_id,
        "case_path": str(case_path),
        "input_dir": str(input_dir),
        "work_dir": str(work_dir),
        "out_dir": str(out_dir),
        "task_mode": task_mode,
        "language": language,
        "sources": ingested.get("sources", []),
        "parameter_count": matrix.get("parameter_count", 0),
        "run_metric_count": len(ingested.get("run_observations", [])),
        "conflict_count": len(matrix.get("conflicts", [])),
        "unreadable": all_unreadable,
    }
    write_json_atomic(work_dir / "meta.json", meta_payload)

    contract = case_data.get("output_contract")
    skeleton = build_skeleton(contract, case_id, status_intent="unable" if all_unreadable else "partial")
    if not is_closed_contract(contract):
        skeleton["status_reason"] = (
            "no readable experimental inputs" if all_unreadable else "skeleton written by prepare; chapter authoring pending"
        )
    write_json_atomic(out_dir / "result.json", skeleton)

    answer_template = {
        "fields": build_skeleton(contract, case_id, status_intent="success"),
        "status": pick_status_value(contract, "unable" if all_unreadable else "success"),
        "uncertainties": [],
    }
    write_json_atomic(work_dir / "answer_template.json", answer_template)

    tmpl_src = SKILL_ROOT / "templates" / "ledger_template.json"
    if tmpl_src.is_file():
        write_text_lf(work_dir / "ledger_template.json", tmpl_src.read_text(encoding="utf-8"))

    brief = _build_case_brief(
        case_id, case_data, task_md, contract, ingested, matrix, repro_checks, prov_scan, task_mode, language, work_dir
    )
    brief_path = work_dir / "case_brief.md"
    write_text_lf(brief_path, brief)

    summary_lines = [
        f"CASE_ID: {case_id} | lang={language} | mode={task_mode}",
        f"INDEXED: {len(ingested.get('sources', []))} source(s), {matrix['parameter_count']} param(s), {len(ingested.get('run_observations', []))} run row(s), {len(matrix['conflicts'])} same-tier conflict(s)",
        f"CASE_BRIEF: {brief_path}",
        f"ANSWER_TEMPLATE: {work_dir / 'answer_template.json'}",
        "--- CONTRACT SUMMARY ---",
        format_contract_tree(contract, max_len=4000),
        "--- NEXT ---",
        f"1. Read {brief_path} and reader/*.md (or search with find.py --work {work_dir}).",
        f"2. Author clean prose in {work_dir / 'draft.md'} (NO special inline tags) and optional {work_dir / 'ledger.json'} / {work_dir / 'answer.json'}.",
        f"3. Run finalize.py --case {case_path} --work {work_dir} --out {out_dir}.",
    ]
    out_txt = "\n".join(summary_lines)
    if len(out_txt) > 12000:
        out_txt = out_txt[:11950] + f"\n...(truncated; read {brief_path})"
    print(out_txt)
    return meta_payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare Writing 09 workspace, parameter matrix, case brief, and skeleton result.json.")
    parser.add_argument("--input", "--input-dir", dest="input_dir", default="/input")
    parser.add_argument("--case", default="/input/case.json")
    parser.add_argument("--work", "--work-dir", dest="work_dir", default="/app/work/w09")
    parser.add_argument("--out", "--output-dir", dest="out_dir", default="/app/output")
    parser.add_argument("--ocr", choices=("auto", "always", "off"), default="auto")
    args = parser.parse_args()

    run_prepare(Path(args.input_dir), Path(args.case), Path(args.work_dir), Path(args.out_dir), ocr_mode=args.ocr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
