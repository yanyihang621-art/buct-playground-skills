#!/usr/bin/env python3
"""Discover a TeX entry point, template macros, installed assets/fonts, and build tools."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from tex_utils import probe_fonts, probe_tex_assets, probe_tool_version, run_cmd, write_json_atomic

DOC_CLASS_RE = re.compile(r"\\documentclass\s*(?:\[[^\]]*\]\s*)?\{([^}]+)\}")
PKG_RE = re.compile(r"\\(?:usepackage|RequirePackage)\s*(?:\[([^\]]*)\]\s*)?\{([^}]+)\}")
ENGINE_RE = re.compile(r"^\s*%\s*!\s*TeX\s+(?:TS-)?program\s*=\s*(pdflatex|xelatex|lualatex)\b", re.I | re.M)
INCLUDE_RE = re.compile(r"\\(input|include|subfile)\b\s*(?:\{([^}]+)\}|([^\s{}%]+))|\\(subimport|import)\s*\{([^}]*)\}\s*\{([^}]+)\}")
GRAPHICS_RE = re.compile(r"\\includegraphics\*?\s*(?:\[[^\]]*\]\s*)?\{([^}]+)\}")
BIB_RE = re.compile(r"\\(bibliography|addbibresource)\s*(?:\[[^\]]*\]\s*)?\{([^}]+)\}")
BIBITEM_RE = re.compile(r"\\bibitem\s*(?:\[[^\]]*\]\s*)?\{([^{}\s]+)\}")
MACRO_DEF_RE = re.compile(r"\\(?:newcommand|renewcommand|DeclareRobustCommand|NewDocumentCommand)\*?\s*\{\\([A-Za-z@]+)\}")
REQ_META_RE = re.compile(r"\\(title|author|affil|affiliation|institute|keywords|abstract|email|corref|IEEEauthorblockN|acmConference)\b")


def _text(path: Path):
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    cleaned = re.sub(r"(?<!\\)((?:\\\\)*)%[^\n]*", r"\1", raw)
    return raw, cleaned


def _databases_unavailable(work: Path, missing: list[dict]) -> bool:
    """Check BibTeX's own search path, including BIBINPUTS, before accepting a typeset copy."""
    refs = {p["ref"] for p in missing if p["type"] == "bib_file"}
    if not refs or len(refs) > 64 or any("\0" in ref or "\n" in ref or "\r" in ref for ref in refs):
        return False
    names = sorted(ref if ref.lower().endswith(".bib") else ref + ".bib" for ref in refs)
    try:
        probe = run_cmd(["kpsewhich", "--format=bib", "--", *names], work, timeout_s=5)
    except OSError:
        return False
    return (0 < probe["returncode"] <= len(names)
            and not probe["stdout_tail"].strip() and not probe["stderr_tail"].strip())


def _summarize_template(root: Path, local_template_files: list[str], docclass: str | None) -> dict:
    macros: list[str] = []
    required_meta: list[str] = []
    for rel in local_template_files:
        p = (root / rel)
        if not p.is_file():
            continue
        _, cleaned = _text(p)
        for m in MACRO_DEF_RE.finditer(cleaned):
            if m.group(1) not in macros:
                macros.append("\\" + m.group(1))
        for m in REQ_META_RE.finditer(cleaned):
            if "\\" + m.group(1) not in required_meta:
                required_meta.append("\\" + m.group(1))
    return {
        "documentclass": docclass,
        "local_files": local_template_files,
        "defined_macros": macros[:40],
        "metadata_commands": required_meta[:25],
    }


def inspect_latex_project(
    project_dir: Path,
    main_tex_hint: str | None = None,
    *,
    build_cwd_hint: str | Path | None = None,
    probe_tools: bool = True,
) -> dict:
    root = project_dir.resolve()
    named_roots = {"main", "paper", "manuscript", "article", "thesis"}
    ancillary = {"template", "templates", "example", "examples", "sample", "samples", "docs"}

    def rank(path: Path):
        relative = path.relative_to(root)
        return (
            bool(ancillary.intersection(p.lower() for p in relative.parts)),
            path.stem.lower() not in named_roots,
            len(relative.parts),
            relative.as_posix(),
        )

    sources = sorted((p for p in root.rglob("*.tex") if p.is_file() and p.resolve().is_relative_to(root)), key=rank)
    candidates = [p for p in sources if DOC_CLASS_RE.search(_text(p)[1])]
    explicit = (root / main_tex_hint).resolve() if main_tex_hint else None
    if explicit:
        main = explicit if explicit.is_relative_to(root) and explicit.is_file() and explicit.suffix.lower() == ".tex" else None
    else:
        main = candidates[0] if candidates else None

    result: dict = {
        "schema_version": "writing-13-project-map/v2",
        "found": main is not None,
        "project_dir": str(project_dir),
        "main_tex": None,
        "main_candidates": [p.relative_to(root).as_posix() for p in candidates],
        "missing_assets": [],
        "tex_files": [],
        "bib_files": [],
        "graphic_files": [],
        "local_template_files": [],
        "packages": [],
        "fonts_requested": [],
        "dynamic_paths": [],
    }
    if not main:
        result["missing_assets"].append({"type": "main_tex", "ref": str(main_tex_hint or "documentclass"), "from": "."})
        return result

    if build_cwd_hint is not None:
        work = (root / build_cwd_hint).resolve()
        if not work.is_relative_to(root) or not work.is_dir():
            raise ValueError("Build directory must be an existing directory inside the project.")
        directories = [work]
    else:
        directories = list(dict.fromkeys((main.parent, root)))
    inspected = [_scan_from(root, main, work) for work in directories]
    if any(scan["bib_files"] for scan in inspected):
        # A different working directory can make a real database visible. Never let
        # a formatted copy win over it, even when other local assets are missing.
        inspected = [scan for scan in inspected if not scan.get("supplied_bbl")]
    winner = min(
        inspected,
        key=lambda scan: (
            len(scan["missing_assets"]),
            -sum(len(scan[k]) for k in ("tex_files", "bib_files", "graphic_files", "local_template_files")),
            not bool(scan.get("supplied_bbl")),
        ),
    )
    result.update(winner)
    result["template_summary"] = _summarize_template(root, result["local_template_files"], result.get("documentclass"))

    if probe_tools:
        result["toolchain"] = {
            tool: probe_tool_version(tool) for tool in (result["recommended_engine"], result["bib_tool"]) if tool
        }
        # Probe system availability of documentclass and packages via kpsewhich
        local_stems = {Path(f).stem for f in result["local_template_files"]}
        asset_queries = []
        if result.get("documentclass") and result["documentclass"] not in local_stems:
            asset_queries.append(result["documentclass"] + ".cls")
        for pkg in result.get("packages", []):
            if pkg not in local_stems:
                asset_queries.append(pkg + ".sty")
        probed = probe_tex_assets(asset_queries)
        result["missing_system_packages"] = [k for k, v in probed.items() if v is None]

        # Probe system fonts when XeLaTeX/LuaLaTeX or explicit font commands are used
        if result["recommended_engine"] in ("xelatex", "lualatex") or result.get("fonts_requested"):
            finfo = probe_fonts()
            result["font_probe"] = finfo
            installed = {f.casefold() for f in finfo.get("families", [])}
            if finfo.get("available"):
                missing_fonts = [
                    req for req in result.get("fonts_requested", [])
                    if req.casefold() not in installed and not any(req.casefold() in inst for inst in installed)
                ]
                result["missing_fonts"] = missing_fonts
            else:
                result["missing_fonts"] = []
    return result


def _scan_from(root: Path, main: Path, work: Path):
    result = {
        "missing_assets": [],
        "tex_files": [],
        "bib_files": [],
        "graphic_files": [],
        "local_template_files": [],
        "packages": [],
        "fonts_requested": [],
        "dynamic_paths": [],
    }
    raw, main_text = _text(main)
    magic = ENGINE_RE.search(raw)
    doc_class = DOC_CLASS_RE.search(main_text)
    result.update(main_tex=main.relative_to(root).as_posix(), documentclass=doc_class.group(1) if doc_class else None)
    search_graphics: list[Path] = []
    visited = set()
    unicode_needed = False
    lua_needed = False
    biblatex_backend = None
    bibliography_commands = set()
    writes_bib = False

    def add(key, value):
        if value not in result[key]:
            result[key].append(value)

    def resolve_ref(ref, bases, extensions, kind, origin, line, report=True):
        if not ref or any(ch in ref for ch in ("\\", "#", "{", "}")):
            add("dynamic_paths", {"type": kind, "ref": ref, "from": origin, "line": line})
            return None
        for base in bases:
            for ext in extensions:
                candidate = (base / (ref + ext)).resolve()
                if candidate.is_relative_to(root) and candidate.is_file():
                    return candidate
        if report:
            add("missing_assets", {"type": kind, "ref": ref, "from": origin, "line": line})
        return None

    def walk(path, base, kind):
        nonlocal unicode_needed, lua_needed, writes_bib, biblatex_backend
        key = (path, base)
        if key in visited or len(visited) >= 512:
            return
        visited.add(key)
        origin = path.relative_to(root).as_posix()
        add(kind, origin)
        _, txt = _text(path)
        writes_bib |= bool(re.search(r"\\begin\s*\{filecontents\*?\}\s*(?:\[[^\]]*\]\s*)?\{[^}]*\.bib\}", txt, re.I))

        def line_at(match):
            return txt.count("\n", 0, match.start()) + 1

        unicode_needed |= bool(re.search(r"[\u3400-\u9fff]", txt))
        if result["documentclass"] and result["documentclass"].startswith("ctex"):
            unicode_needed = True
        for pattern in re.finditer(r"\\graphicspath\s*\{((?:\s*\{[^{}]*\}\s*)+)\}", txt):
            for directory in re.findall(r"\{([^{}]*)\}", pattern.group(1)):
                search_graphics.append(base / directory)
        classes = list(re.finditer(r"\\(?:documentclass|LoadClass)\s*(?:\[[^\]]*\]\s*)?\{([^}]+)\}", txt))
        for match in classes:
            resolved = resolve_ref(match[1], [base, work], [".cls"], "class", origin, line_at(match), False)
            if resolved:
                walk(resolved, base, "local_template_files")
        for match in PKG_RE.finditer(txt):
            for pkg in (x.strip() for x in match[2].split(",")):
                add("packages", pkg)
                unicode_needed |= pkg in ("fontspec", "xeCJK", "ctex", "unicode-math")
                lua_needed |= pkg in ("luacode", "luatexja", "luaotfload")
                if pkg == "biblatex":
                    biblatex_backend = "bibtex" if re.search(r"\bbackend\s*=\s*bibtex(?:8)?\b", match[1] or "", re.I) else "biber"
                resolved = resolve_ref(pkg, [base, work], [".sty"], "package", origin, line_at(match), False)
                if resolved:
                    walk(resolved, base, "local_template_files")
        for name in re.findall(r"\\set(?:main|sans|mono|CJKmain|CJKsans|CJKmono)font\s*(?:\[[^\]]*\]\s*)?\{([^{}]+)\}", txt):
            add("fonts_requested", name)
        for m in INCLUDE_RE.finditer(txt):
            ref = (m[2] or m[3] or m[6]).strip()
            include_base = base
            if m[4]:
                include_base = ((base if m[4] == "subimport" else work) / m[5]).resolve()
            resolved = resolve_ref(ref, [include_base, work], ["", ".tex"], "tex_include", origin, line_at(m))
            if resolved:
                walk(resolved, include_base, "tex_files")
        for m in BIB_RE.finditer(txt):
            bibliography_commands.add(m[1])
            for ref in (x.strip() for x in m[2].split(",")):
                resolved = resolve_ref(ref, [base, work], ["", ".bib"], "bib_file", origin, line_at(m))
                if resolved:
                    add("bib_files", resolved.relative_to(root).as_posix())
        for m in GRAPHICS_RE.finditer(txt):
            ref = m[1].strip()
            resolved = resolve_ref(
                ref,
                [base, work, *search_graphics],
                ["", ".pdf", ".png", ".jpg", ".jpeg", ".eps", ".mps"],
                "graphic",
                origin,
                line_at(m),
            )
            if resolved:
                add("graphic_files", resolved.relative_to(root).as_posix())

    walk(main, work, "tex_files")
    engine = magic[1].lower() if magic else "lualatex" if lua_needed else "xelatex" if unicode_needed else "pdflatex"
    bib_tool = (biblatex_backend or "bibtex") if bibliography_commands else None
    bbl = work / (main.stem + ".bbl")
    if (bibliography_commands == {"bibliography"} and not biblatex_backend and not writes_bib
            and not result["bib_files"] and not any(p["type"] == "bib_file" for p in result["dynamic_paths"])
            and bbl.is_file() and not bbl.is_symlink() and bbl.resolve().is_relative_to(root)):
        _, text = _text(bbl)
        body = re.search(r"\\begin\s*\{thebibliography\}(.*?)\\end\s*\{thebibliography\}", text, re.S)
        if body and BIBITEM_RE.search(body[1]) and _databases_unavailable(work, result["missing_assets"]):
            # The journal supplied the typeset list only. The database stays listed as missing.
            bib_tool = None
            result["supplied_bbl"] = bbl.relative_to(root).as_posix()
    result.update(recommended_engine=engine, bib_tool=bib_tool, build_cwd=work.relative_to(root).as_posix())
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-dir", required=True)
    parser.add_argument("--main-tex")
    parser.add_argument("--build-cwd", help="Existing project-relative build directory")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    res = inspect_latex_project(Path(args.project_dir), args.main_tex, build_cwd_hint=args.build_cwd)
    write_json_atomic(Path(args.out), res)
    print(json.dumps({k: res.get(k) for k in ("found", "main_tex", "build_cwd", "recommended_engine", "bib_tool", "missing_assets", "missing_system_packages", "missing_fonts")}, ensure_ascii=False))
    return 0 if res["found"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
