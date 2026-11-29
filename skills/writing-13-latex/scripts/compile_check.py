#!/usr/bin/env python3
"""Fast edit-compile-fix loop check on work/project without touching project files."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from compile_latex import compile_latex_project
from inspect_project import inspect_latex_project
from lint_and_fix_tex import lint_and_fix_project
from tex_utils import write_json_atomic, write_text_lf


def _excerpt(project_dir: Path, rel: str | None, line: int | None) -> list[str]:
    if not rel or not line:
        return []
    p = (project_dir / rel).resolve()
    if not p.is_file():
        return []
    lines = p.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    lo, hi = max(1, line - 1), min(len(lines), line + 1)
    return [f"{n}: {lines[n - 1]}" for n in range(lo, hi + 1)]


def run_compile_check(
    work_dir: Path,
    *,
    main_tex: str | None = None,
    engine: str | None = None,
    build_cwd: str | None = None,
    apply_lint: bool = False,
    timeout_s: int = 60,
) -> dict:
    work_dir = work_dir.resolve()
    project = work_dir / "project"
    state_p = work_dir / "prepare_state.json"
    state = json.loads(state_p.read_text(encoding="utf-8-sig")) if state_p.is_file() else {}
    entry = main_tex or state.get("main_tex")
    cwd_hint = build_cwd if build_cwd is not None else state.get("build_cwd")

    pmap = inspect_latex_project(project, main_tex_hint=entry, build_cwd_hint=cwd_hint, probe_tools=False)
    if not pmap.get("found"):
        res = {"status": "failed", "error": "no .tex entrypoint found", "missing_assets": pmap.get("missing_assets", [])}
        write_json_atomic(work_dir / "last_compile.json", {"manifest": {"status": "failed"}, "diagnostics": {"error_count": 1, "root_causes": []}})
        return res

    lint_applied = []
    if apply_lint:
        lint_res = lint_and_fix_project(project, pmap["main_tex"], apply_fixes=True)
        lint_applied = lint_res.get("changes_applied", [])
        if lint_res.get("patch_diff"):
            write_text_lf(work_dir / "lint.diff", lint_res["patch_diff"] + "\n")
        pmap = inspect_latex_project(project, main_tex_hint=pmap["main_tex"], build_cwd_hint=cwd_hint, probe_tools=False)

    eng = str(engine or state.get("engine") or pmap.get("recommended_engine", "pdflatex")).lower()
    previews_dir = work_dir / "previews"
    built = compile_latex_project(
        project, pmap["main_tex"], engine=eng, bib_tool=pmap.get("bib_tool"),
        previews_dir=previews_dir, timeout_s=timeout_s, build_cwd_hint=cwd_hint,
    )
    write_json_atomic(work_dir / "last_compile.json", built)
    man = built["manifest"]
    diag = built["diagnostics"]
    clipped = sorted({f["page"] for f in man.get("layout_audit", {}).get("findings", []) if f.get("severity") == "error"})
    roots = [{**rc, "context": _excerpt(project, rc.get("file"), rc.get("line"))} for rc in diag.get("root_causes", [])]
    return {
        "status": man.get("status"),
        "engine": man.get("engine"),
        "bib_tool": man.get("bib_tool"),
        "page_count": man.get("page_count"),
        "error_count": diag.get("error_count"),
        "warning_count": diag.get("warning_count"),
        "overfull_hbox_count": diag.get("overfull_hbox_count"),
        "unresolved_keys": diag.get("unresolved_keys"),
        "rendered_unresolved_markers": man.get("rendered_unresolved_markers"),
        "clipped_pages": clipped,
        "lint_applied_count": len(lint_applied),
        "previews": man.get("previews", []),
        "root_causes": roots[:8],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--work", default="/app/work/w13")
    ap.add_argument("--main-tex", default=None)
    ap.add_argument("--engine", choices=("pdflatex", "xelatex", "lualatex"), default=None)
    ap.add_argument("--build-cwd", default=None)
    ap.add_argument("--apply-lint", action="store_true")
    ap.add_argument("--timeout", type=int, default=60)
    args = ap.parse_args()
    summary = run_compile_check(
        Path(args.work), main_tex=args.main_tex, engine=args.engine,
        build_cwd=args.build_cwd, apply_lint=args.apply_lint, timeout_s=args.timeout,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary.get("status") == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
