#!/usr/bin/env python3
"""Prepare Writing 13 workspace: stage baseline/project, dual-column readers, font/asset probes, baseline compile, case_brief.md, and early checkpoint result.json."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from compile_latex import compile_latex_project
from contract_delivery import build_skeleton, format_contract_tree, is_closed_contract, pick_status_value
from inspect_project import inspect_latex_project
from lint_and_fix_tex import lint_and_fix_project
from prepare_case import stage
from tex_utils import write_json_atomic, write_text_lf

_SKIP_BRIEF_KEYS = {"case_id", "output_contract", "expected_output", "schema"}


def _sync_baseline_stage(input_dir: Path, work_dir: Path, reset: bool) -> dict:
    stage_dir = work_dir / "stage_tmp"
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    if reset:
        for sub in ("baseline", "project", "reader", "unpacked"):
            p = work_dir / sub
            if p.exists():
                shutil.rmtree(p)
        (work_dir / "materials.json").unlink(missing_ok=True)
    if (work_dir / "project").is_dir() and (work_dir / "materials.json").is_file() and not reset:
        # Preserve Agent's edits in work/project while refreshing materials index if needed
        return json.loads((work_dir / "materials.json").read_text(encoding="utf-8-sig"))
    stage(input_dir, stage_dir)
    for item in stage_dir.iterdir():
        dest = work_dir / item.name
        if item.name == "project" and dest.exists():
            continue
        if dest.exists():
            if dest.is_dir():
                shutil.rmtree(dest)
            else:
                dest.unlink()
        shutil.move(str(item), str(dest))
    shutil.rmtree(stage_dir, ignore_errors=True)
    return json.loads((work_dir / "materials.json").read_text(encoding="utf-8-sig"))


def _build_case_brief(
    case_id: str,
    case_data: dict,
    task_md_path: Optional[Path],
    contract: Any,
    materials: dict,
    pmap: dict,
    lint: dict,
    init_build: Optional[dict],
    work_dir: Path,
) -> str:
    lines = [
        f"# Case Brief — {case_id}",
        f"- Project Found: `{pmap.get('found')}` | Main TeX: `{pmap.get('main_tex')}` | Engine: `{pmap.get('recommended_engine')}` | Bib Tool: `{pmap.get('bib_tool')}` | Build CWD: `{pmap.get('build_cwd')}`",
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
        "## 3. Project Structure, Toolchain & Installed Fonts",
        f"- Editable Project Dir: `{work_dir / 'project'}` (edit sources here; pristine original is in `{work_dir / 'baseline'}`)",
        f"- Report Template: `{work_dir / 'report_template.json'}` (save to `{work_dir / 'report.json'}`)",
        f"- Answer Template: `{work_dir / 'answer_template.json'}`",
    ])
    if pmap.get("main_candidates"):
        lines.append(f"- Main candidates: `{pmap['main_candidates']}`")
    if pmap.get("tex_files"):
        lines.append(f"- TeX files ({len(pmap['tex_files'])}): `{pmap['tex_files']}`")
    if pmap.get("bib_files"):
        lines.append(f"- Bib files: `{pmap['bib_files']}`")
    if pmap.get("graphic_files"):
        lines.append(f"- Graphic files: `{pmap['graphic_files']}`")
    if pmap.get("missing_assets"):
        lines.append(f"- **Missing local assets**: `{json.dumps(pmap['missing_assets'], ensure_ascii=False)}`")
    if pmap.get("missing_system_packages"):
        lines.append(f"- **Missing system TeX packages**: `{pmap['missing_system_packages']}`")
    if pmap.get("missing_fonts"):
        lines.append(f"- **Missing requested fonts**: `{pmap['missing_fonts']}`")
    fp = pmap.get("font_probe") or {}
    if fp.get("available"):
        lines.append(f"- Installed CJK fonts (sample): `{fp.get('cjk_fonts', [])[:12]}`")
        lines.append(f"- Installed Latin fonts (sample): `{fp.get('latin_fonts', [])[:12]}`")
    ts = pmap.get("template_summary") or {}
    if ts.get("local_files"):
        lines.append(f"- Local template files: `{ts['local_files']}` | Metadata macros: `{ts.get('metadata_commands', [])}`")
    lines.append("")

    if init_build:
        man = init_build.get("manifest", {})
        diag = init_build.get("diagnostics", {})
        lines.append(f"## 4. Baseline Compile Snapshot (`status={man.get('status')}`, errors={diag.get('error_count', 0)}, pages={man.get('page_count', 0)})")
        for rc in diag.get("root_causes", [])[:10]:
            lines.append(f"- `[{rc.get('category')}]` `{rc.get('file')}:{rc.get('line')}` — {rc.get('message')} (hint: {rc.get('hint')})")
        if diag.get("unresolved_keys", {}).get("citation") or diag.get("unresolved_keys", {}).get("reference"):
            lines.append(f"- Unresolved keys: `{diag['unresolved_keys']}`")
        lines.append("")

    if lint.get("static_issues"):
        lines.append(f"## 5. Static Lint Advisories ({len(lint['static_issues'])})")
        for it in lint["static_issues"][:20]:
            lines.append(f"- `[{it.get('rule')}]` `{it.get('file')}:{it.get('line')}` — {it.get('message')}")
        lines.append("")

    lines.append(f"## 6. Staged Materials & Readers ({len(materials.get('files', []))})")
    for f in materials.get("files", []):
        rv = f" -> reader `{work_dir / f['text_view']}`" if f.get("text_view") else ""
        lines.append(f"- `{f.get('source')}` (project: `{f.get('project_path', '-')}`){rv}")
    if materials.get("warnings"):
        lines.append("### Material Warnings")
        for w in materials["warnings"]:
            lines.append(f"- `{w.get('source')}`: {w.get('detail')}")
    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def run_prepare(
    input_dir: Path,
    case_path: Path,
    work_dir: Path,
    out_dir: Path,
    *,
    reset: bool = False,
    main_tex: Optional[str] = None,
    engine: Optional[str] = None,
    build_cwd: Optional[str] = None,
    skip_baseline_compile: bool = False,
) -> Dict[str, Any]:
    input_dir = input_dir.resolve()
    work_dir = work_dir.resolve()
    out_dir = out_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    case_data: Dict[str, Any] = {}
    if case_path.is_file():
        case_data = json.loads(case_path.read_text(encoding="utf-8-sig"))
        if not isinstance(case_data, dict):
            raise ValueError("case.json must contain a JSON object")
    case_id = str(case_data.get("case_id") or case_data.get("id") or "local_latex_case")
    contract = case_data.get("output_contract")

    task_md = (case_path.parent / "task.md") if case_path.is_file() else (input_dir / "task.md")
    if not task_md.is_file() and (input_dir / "task.md").is_file():
        task_md = input_dir / "task.md"

    materials = _sync_baseline_stage(input_dir, work_dir, reset=reset)
    project_dir = work_dir / "project"
    baseline_dir = work_dir / "baseline"

    entry_hint = main_tex or case_data.get("main_tex")
    cwd_hint = build_cwd if build_cwd is not None else case_data.get("build_cwd")
    pmap = inspect_latex_project(project_dir, main_tex_hint=entry_hint, build_cwd_hint=cwd_hint, probe_tools=True)
    write_json_atomic(work_dir / "project_map.json", pmap)

    lint = lint_and_fix_project(project_dir, pmap["main_tex"], apply_fixes=False) if pmap.get("found") else {"static_issues": [], "proposed_changes": []}
    write_json_atomic(work_dir / "lint_preview.json", lint)

    init_build_path = work_dir / "initial_build.json"
    init_build = None
    if not skip_baseline_compile and (not init_build_path.is_file() or reset):
        orig_map = inspect_latex_project(baseline_dir, main_tex_hint=entry_hint, build_cwd_hint=cwd_hint, probe_tools=False)
        if orig_map.get("found"):
            eng = str(engine or case_data.get("engine") or orig_map.get("recommended_engine", "pdflatex")).lower()
            init_build = compile_latex_project(
                baseline_dir, orig_map["main_tex"], engine=eng, bib_tool=orig_map.get("bib_tool"),
                timeout_s=30, build_cwd_hint=cwd_hint,
            )
            write_json_atomic(init_build_path, init_build)
    elif init_build_path.is_file():
        init_build = json.loads(init_build_path.read_text(encoding="utf-8-sig"))

    tmpl_src = SKILL_ROOT / "templates" / "report_template.json"
    if tmpl_src.is_file():
        shutil.copyfile(tmpl_src, work_dir / "report_template.json")
    else:
        write_json_atomic(work_dir / "report_template.json", {
            "source_mapping": [], "task_checks": [], "change_records": [],
            "uncertainties": [], "confirmed_comments": [], "artifact_exports": {}, "contract_values": {},
        })

    answer_template = {
        "fields": build_skeleton(contract, case_id, status_intent="success"),
        "status": pick_status_value(contract, "success"),
        "uncertainties": [],
    }
    write_json_atomic(work_dir / "answer_template.json", answer_template)

    brief = _build_case_brief(case_id, case_data, task_md if task_md.is_file() else None, contract, materials, pmap, lint, init_build, work_dir)
    write_text_lf(work_dir / "case_brief.md", brief)

    state = {
        "case_id": case_id,
        "input_dir": str(input_dir),
        "case_path": str(case_path),
        "work_dir": str(work_dir),
        "out_dir": str(out_dir),
        "main_tex": pmap.get("main_tex") or entry_hint,
        "engine": engine or case_data.get("engine") or pmap.get("recommended_engine"),
        "build_cwd": cwd_hint if cwd_hint is not None else pmap.get("build_cwd"),
    }
    write_json_atomic(work_dir / "prepare_state.json", state)

    # Immediately write early checkpoint result.json
    skeleton = build_skeleton(contract, case_id, status_intent="partial")
    if not is_closed_contract(contract):
        skeleton["build_status"] = init_build["manifest"]["status"] if init_build else "pending"
        skeleton["case_status"] = "incomplete"
    write_json_atomic(out_dir / "result.json", skeleton)

    print(json.dumps({
        "case_id": case_id,
        "found": pmap.get("found"),
        "main_tex": pmap.get("main_tex"),
        "engine": state["engine"],
        "bib_tool": pmap.get("bib_tool"),
        "baseline_errors": init_build["diagnostics"]["error_count"] if init_build else None,
        "missing_assets": len(pmap.get("missing_assets", [])),
        "missing_fonts": pmap.get("missing_fonts", []),
        "case_brief": str(work_dir / "case_brief.md"),
        "project_dir": str(project_dir),
    }, ensure_ascii=False))
    return state


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare Writing 13 workspace, project copy, readers, font/package probes, and early checkpoint.")
    parser.add_argument("--input", default="/input")
    parser.add_argument("--case", default="/input/case.json")
    parser.add_argument("--work", default="/app/work/w13")
    parser.add_argument("--out", default="/app/output")
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--main-tex", default=None)
    parser.add_argument("--engine", choices=("pdflatex", "xelatex", "lualatex"), default=None)
    parser.add_argument("--build-cwd", default=None)
    parser.add_argument("--skip-baseline-compile", action="store_true")
    args = parser.parse_args()
    run_prepare(
        Path(args.input), Path(args.case), Path(args.work), Path(args.out),
        reset=args.reset, main_tex=args.main_tex, engine=args.engine,
        build_cwd=args.build_cwd, skip_baseline_compile=args.skip_baseline_compile,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
