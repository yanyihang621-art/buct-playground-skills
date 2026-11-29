#!/usr/bin/env python3
"""Query prepared LaTeX project structure, compile errors with source context, installed fonts/packages, or materials."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from tex_utils import probe_fonts, probe_tex_assets


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _excerpt(project_dir: Path, rel: str | None, line: int | None) -> list[str]:
    if not rel or not line:
        return []
    p = (project_dir / rel).resolve()
    if not p.is_file():
        return []
    lines = p.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    lo = max(1, line - 2)
    hi = min(len(lines), line + 2)
    return [f"{n:4d}: {lines[n - 1]}" for n in range(lo, hi + 1)]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--work", default="/app/work/w13")
    ap.add_argument("--project", action="store_true", help="Show project map and template summary")
    ap.add_argument("--errors", action="store_true", help="Show latest compile/baseline root causes with source excerpts")
    ap.add_argument("--fonts", nargs="?", const="", help="List installed system fonts (optional regex filter)")
    ap.add_argument("--pkg", nargs="+", help="Check TeX package/class availability via kpsewhich")
    ap.add_argument("--material", nargs="?", const="", help="Search staged reader text views (optional regex)")
    ap.add_argument("--render-page", nargs=2, metavar=("PDF_PATH", "PAGE"), help="Render PDF page to PNG")
    ap.add_argument("--out-png", type=Path, help="Output PNG path for --render-page")
    args = ap.parse_args()

    work = Path(args.work)
    if args.project:
        print(json.dumps(_load(work / "project_map.json"), ensure_ascii=False, indent=2))
        return 0

    if args.errors:
        src = work / "last_compile.json"
        if not src.is_file():
            src = work / "initial_build.json"
        if not src.is_file():
            print(json.dumps({"error": "no compile diagnostics recorded yet"}))
            return 0
        data = _load(src)
        diag = data.get("diagnostics", {})
        proj = work / "project"
        causes = []
        for rc in diag.get("root_causes", []):
            causes.append({**rc, "context_lines": _excerpt(proj, rc.get("file"), rc.get("line"))})
        print(json.dumps({
            "status": data.get("manifest", {}).get("status"),
            "error_count": diag.get("error_count"),
            "root_causes": causes,
            "unresolved_keys": diag.get("unresolved_keys"),
            "clipped_findings": [f for f in data.get("manifest", {}).get("layout_audit", {}).get("findings", []) if f.get("severity") == "error"],
        }, ensure_ascii=False, indent=2))
        return 0

    if args.fonts is not None:
        info = probe_fonts(limit=300)
        if args.fonts:
            pat = re.compile(args.fonts, re.I)
            info["families"] = [f for f in info["families"] if pat.search(f)]
            info["cjk_fonts"] = [f for f in info["cjk_fonts"] if pat.search(f)]
            info["latin_fonts"] = [f for f in info["latin_fonts"] if pat.search(f)]
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    if args.pkg:
        print(json.dumps(probe_tex_assets(args.pkg), ensure_ascii=False, indent=2))
        return 0

    if args.material is not None:
        pat = re.compile(args.material, re.I) if args.material else None
        hits = []
        rdir = work / "reader"
        if rdir.is_dir():
            for p in sorted(rdir.glob("*.txt")):
                for idx, line in enumerate(p.read_text(encoding="utf-8-sig", errors="replace").splitlines(), 1):
                    if not pat or pat.search(line):
                        hits.append({"file": p.name, "line": idx, "text": line})
                        if len(hits) >= 60:
                            break
        print(json.dumps(hits, ensure_ascii=False, indent=2))
        return 0

    if args.render_page:
        pdf_p = Path(args.render_page[0])
        if not pdf_p.is_absolute():
            cand = work / pdf_p
            if cand.is_file():
                pdf_p = cand
        page_no = int(args.render_page[1])
        out_png = args.out_png or (work / f"page_{page_no:03d}.png")
        out_png.parent.mkdir(parents=True, exist_ok=True)
        import fitz
        with fitz.open(pdf_p) as doc:
            doc[page_no - 1].get_pixmap(dpi=150, alpha=False).save(str(out_png))
        print(json.dumps({"rendered": str(out_png), "page": page_no}, ensure_ascii=False))
        return 0

    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
