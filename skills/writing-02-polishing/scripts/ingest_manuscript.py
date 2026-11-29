"""Locate manuscript text and keep editable sources separate from reference material."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import shutil
import subprocess
from pathlib import Path

from export_docx import read_docx
from pdf_utils import dehyphenate_lines


TEXT = {".txt", ".tex", ".md", ".markdown", ".rst"}
MANUSCRIPT = TEXT | {".pdf", ".docx"}
CONTEXT = {".json", ".csv", ".tsv", ".bib", ".yaml", ".yml"}
ROLE_CONTEXT = re.compile(
    r"referenc|glossar|termbase|terminolog|style|guideline|instruction|constraint|background|"
    r"rubric|source.paper|support|dictionary|term.list|term.table|evidence|fact.sheet|"
    r"参考|文献|指南|术语|词表|风格|约束|证据|底稿事实", re.I)
ROLE_DRAFT = re.compile(r"manuscript|draft|chapter|section|abstract|paragraph|passage|待润色|原稿|草稿|章节|摘要", re.I)
IGNORE = {"config.json", "challenge.json", "case.json", "resources.yaml", "readme.md"}
DRAFT_KEYS = {"manuscript", "manuscript_text", "draft", "draft_text", "source_text", "original_text",
              "text_to_polish", "passage", "paragraphs", "sections", "chapters", "original",
              "原稿", "待润色文本", "正文", "原文", "段落", "manuscripts"}
FILE_KEYS = {"manuscript_file", "manuscript_files", "draft_file", "draft_files", "manuscript_path"}
CONTAINERS = {"input", "inputs", "data", "materials", "resources", "input_materials", "documents",
              "payload", "content", "files", "document", "input_data", "source_materials", "attachments",
              "assets", "source_documents", "artifacts"}
GLOSSARY_KEYS = {"glossary", "custom_glossary", "terminology", "term_map", "termbase", "术语表"}
GLOSSARY_ROLE = re.compile(r"glossar|terminolog|termbase|term.?table|term.?list|词表|术语", re.I)
TERM_FROM = ("term", "variant", "source", "source_term", "original", "incorrect", "原词", "原文", "变体", "zh")
TERM_TO = ("preferred", "canonical", "target", "preferred_term", "target_term", "preferred_form",
           "approved", "规范词", "首选词", "推荐形式", "推荐译法", "译文", "en")
PROSE_KEYS = {"title", "heading", "section_title", "text", "body", "paragraphs", "sections", "sentences",
              "source_text", "original_text", "manuscript_text", "content", "paragraph", "正文"}
PATH_KEYS = {"path", "file", "filename", "file_path", "relative_path"}


def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("gb18030", errors="replace")


def _pdf_rows(path: Path, issues: list, source: str, primary: bool, parse_work_dir: Path | None = None, ocr_mode: str = "auto"):
    """Extract column-aware reading-order paragraphs and inline tables via parse_pdf, with fallback."""
    try:
        from parse_pdf import run_parse_pipeline
        stage = (parse_work_dir or path.parent / ".parsed") / hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:10]
        doc = run_parse_pipeline(path, stage, ocr_mode=ocr_mode, save_crops=False)
        diag = doc.get("diagnostics", {})
        if diag.get("encrypted"):
            issues.append({"code": "encrypted_pdf", "source": source, "blocking": primary,
                           "message": "Encrypted PDF requires a password."})
            return []
        if diag.get("corrupt"):
            issues.append({"code": "unreadable_material", "source": source, "blocking": primary,
                           "message": "Corrupt or unreadable PDF."})
            return []
        for u in doc.get("uncertainties", []):
            issues.append({
                "code": u.get("code", "pdf_uncertainty"),
                "source": source,
                "pages": u.get("pages", []),
                "blocking": False,
                "message": u.get("message", ""),
            })
        tables_by_id = {t["table_id"]: t for t in doc.get("tables", []) if t.get("table_id")}
        emitted_tables: set[str] = set()
        rows = []
        for blk in doc.get("blocks", []):
            role = blk.get("role", "body")
            page = blk.get("page")
            anchor = blk.get("block_id") or "blk"
            if role == "table_ref":
                tid = blk.get("table_id")
                tab = tables_by_id.get(tid) if tid else None
                if tab and tid not in emitted_tables:
                    emitted_tables.add(tid)
                    cap = tab.get("caption") or tab.get("label")
                    if cap:
                        rows.append((cap, {"location": f"p.{page} ({tid} caption)", "page": page, "anchor": tid}))
                    md = tab.get("markdown") or ""
                    for ln in md.splitlines():
                        if ln.strip():
                            rows.append((ln.strip(), {"location": f"p.{page} ({tid})", "page": page, "anchor": tid}))
                    continue
            raw_txt = blk.get("structured_text") or blk.get("text") or ""
            clean = dehyphenate_lines(raw_txt.splitlines())[0]
            if role == "heading" and not clean.startswith("#"):
                clean = "## " + clean
            for part in clean.splitlines():
                part = part.strip()
                if part:
                    rows.append((part, {"location": f"p.{page} ({anchor})", "page": page, "anchor": anchor}))
        for tab in doc.get("tables", []):
            tid = tab.get("table_id")
            if tid and tid not in emitted_tables:
                pages = tab.get("pages") or [None]
                page = pages[0]
                if tab.get("caption"):
                    rows.append((tab["caption"], {"location": f"p.{page} ({tid} caption)", "page": page, "anchor": tid}))
                for ln in (tab.get("markdown") or "").splitlines():
                    if ln.strip():
                        rows.append((ln.strip(), {"location": f"p.{page} ({tid})", "page": page, "anchor": tid}))
        if rows:
            return rows
    except Exception as exc:
        if "password" in str(exc).lower() or "encrypted" in str(exc).lower():
            issues.append({"code": "encrypted_pdf", "source": source, "blocking": primary, "message": str(exc)})
            return []

    # Fallback: pypdf or pdftotext
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            raise ValueError("Encrypted PDF requires a password.")
        pages = [page.extract_text() or "" for page in reader.pages]
    except ImportError:
        tool = shutil.which("pdftotext")
        if not tool:
            raise RuntimeError("PDF requires PyMuPDF, pypdf or pdftotext.")
        result = subprocess.run([tool, "-layout", "-enc", "UTF-8", str(path), "-"],
                                check=True, timeout=30, capture_output=True)
        pages = result.stdout.decode("utf-8", errors="replace").removesuffix("\f").split("\f")
    rows = []
    for page_no, contents in enumerate(pages, 1):
        if not contents.strip():
            issues.append({"code": "pdf_page_without_text", "source": source, "page": page_no,
                           "blocking": False, "message": "Inspect the page image or use OCR."})
        for line_no, text in enumerate(dehyphenate_lines(contents.splitlines())[0].splitlines(), 1):
            if text.strip():
                rows.append((text.strip(), {"location": f"p.{page_no}, line {line_no}", "page": page_no}))
    return rows


def _read_rows(path: Path, issues: list, source: str, primary: bool, parse_work_dir: Path | None = None, ocr_mode: str = "auto"):
    suffix = path.suffix.lower()
    try:
        if suffix == ".docx":
            return read_docx(path)
        if suffix == ".pdf":
            return _pdf_rows(path, issues, source, primary, parse_work_dir=parse_work_dir, ocr_mode=ocr_mode)
        text = _decode(path.read_bytes())
        if "\x00" in text:
            raise ValueError("Undecodable or binary input.")
        return [(s, {"location": f"line {n}"}) for n, s in enumerate(text.splitlines(), 1)]
    except Exception as exc:
        issues.append({"code": "unreadable_material", "source": source, "message": str(exc), "blocking": primary})
        return []


def _term_pairs(config):
    if isinstance(config, dict):
        for key in ("entries", "terms", "glossary", "terminology"):
            if isinstance(config.get(key), (dict, list)):
                yield from _term_pairs(config[key])
                return
        if any(k in config for k in TERM_TO) and any(k in config for k in (*TERM_FROM, "variants")):
            yield from _term_pairs([config])
            return
        for term, pref in config.items():
            if str(term).lower() in {"name", "title", "description", "version", "notes", *PATH_KEYS, "role", "type", "kind"}:
                continue
            if isinstance(term, str) and isinstance(pref, str) and pref.strip() and term.strip():
                yield term.strip(), pref.strip()
    if isinstance(config, list):
        for item in config:
            if isinstance(item, (list, tuple)) and len(item) == 2 and all(isinstance(v, str) for v in item):
                yield item[0], item[1]
            if not isinstance(item, dict):
                continue
            target = next((item[k] for k in TERM_TO if isinstance(item.get(k), str)), "")
            variants = item.get("variants", [])
            variants = variants if isinstance(variants, list) else [variants]
            for k in TERM_FROM:
                if isinstance(item.get(k), str):
                    variants = [*variants, item[k]]
            for variant in variants:
                if isinstance(variant, str) and target.strip() and variant.strip():
                    yield variant.strip(), target.strip()


def _markdown_terms(body):
    """Use only tables with explicitly identified variant and preferred columns."""
    headers = []
    for line in body.splitlines():
        if "|" not in line:
            headers = []
            continue
        cells = [c.strip().strip("`* ") for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
        columns = [c.casefold().replace(" ", "_") for c in cells]
        if set(columns).intersection(TERM_FROM) and set(columns).intersection(TERM_TO):
            headers = columns
        elif headers and len(headers) == len(cells) and not all(re.fullmatch(r":?-+:?", c) for c in cells):
            yield dict(zip(headers, cells))


def _external_glossary(path, body):
    suffix = path.suffix.lower()
    if suffix == ".json":
        return json.loads(body)
    if suffix in {".csv", ".tsv"}:
        sep = "\t" if suffix == ".tsv" else ","
        return [{k.strip().casefold().replace(" ", "_"): v for k, v in row.items() if k}
                for row in csv.DictReader(io.StringIO(body), delimiter=sep)]
    if suffix in {".yaml", ".yml"}:
        import yaml
        return yaml.safe_load(body)
    if suffix in {".md", ".markdown", ".txt"}:
        return list(_markdown_terms(body))
    return None


def _resolve(root, value):
    """Resolve mounted /input paths and relative paths inside the input tree."""
    if not isinstance(value, str) or not value.strip() or "\n" in value or "\0" in value:
        return None
    name = value.replace("\\", "/").removeprefix("/input/")
    try:
        path = (root / name).resolve()
        if path.is_relative_to(root) and path.is_file():
            return path
    except (OSError, ValueError):
        pass
    return None


def _inline(value, pointer):
    if isinstance(value, str) and value.strip():
        yield pointer, value
    if isinstance(value, list):
        for index, item in enumerate(value):
            yield from _inline(item, f"{pointer}/{index}")
    if isinstance(value, dict):
        keyed_sections = pointer.rsplit("/", 1)[-1] in {"sections", "chapters", "paragraphs"}
        for key, part in value.items():
            if key in PROSE_KEYS or (keyed_sections and key not in {"id", "section_id", "metadata", "instructions"}):
                escaped = str(key).replace("~", "~0").replace("/", "~1")
                yield from _inline(part, f"{pointer}/{escaped}")


def _case_items(obj, ptr="case.json#", root=False, role_hint="", material_map=False):
    """Visit input material containers only. Keep requirements and output schemas out of prose."""
    if isinstance(obj, list):
        for n, item in enumerate(obj):
            yield from _case_items(item, f"{ptr}/{n}", role_hint=role_hint, material_map=material_map)
        return
    if not isinstance(obj, dict):
        return
    role = " ".join([role_hint, *(str(obj.get(k, "")) for k in ("role", "kind", "type", "name", "label",
                                                                "document_role", "material_type", "purpose"))])
    is_reference = bool(ROLE_CONTEXT.search(role))
    if is_reference:
        yield ("glossary" if GLOSSARY_ROLE.search(role) else "reference"), ptr, obj
        return
    for key, value in obj.items():
        k = str(key).lower()
        ref = ptr + "/" + str(key).replace("~", "~0").replace("/", "~1")
        if k in GLOSSARY_KEYS:
            yield "glossary", ref, value
        elif k in {"output_contract", "outputs", "output_format", "expected_outputs", "deliverables"}:
            continue
        elif k in {"glossary_overrides"} and isinstance(value, list):
            yield "overrides", ref, value
        elif k in FILE_KEYS:
            yield "path", ref, value
        elif k in PATH_KEYS:
            yield ("path" if ROLE_DRAFT.search(role) else "asset"), ref, value
        elif k in DRAFT_KEYS or (k in {"text", "body", "content"} and isinstance(value, str)):
            if isinstance(value, dict) and PATH_KEYS.intersection(value):
                yield from _case_items(value, ref, role_hint="manuscript")
            elif isinstance(value, list) and any(isinstance(v, dict) and PATH_KEYS.intersection(v) for v in value):
                for i, item in enumerate(value):
                    if isinstance(item, dict):
                        yield from _case_items(item, f"{ref}/{i}", role_hint="manuscript")
                    elif isinstance(item, str):
                        yield "inline", f"{ref}/{i}", item
            else:
                yield from (("inline", p, v) for p, v in _inline(value, ref))
        elif k in CONTAINERS:
            yield from _case_items(value, ref, material_map=True)
        elif ROLE_CONTEXT.search(k) or k in {"task", "task_description", "register", "audience",
                                              "genre", "language", "requirements", "target_venue"}:
            yield "context", ref, value
        elif k in {"abstract", "introduction", "methods", "results", "discussion", "conclusion"} and not is_reference:
            yield from (("inline", p, v) for p, v in _inline(value, ref))
        elif material_map and isinstance(value, (dict, list)) and k not in {"metadata", "constraints", "instructions", "schema"}:
            yield from _case_items(value, ref, role_hint=k, material_map=True)


def _rank_draft_candidate(name: str, path: Path) -> tuple:
    """Rank candidate files when multiple non-reference documents exist without explicit --source."""
    ext_score = {".docx": 4, ".md": 3, ".markdown": 3, ".tex": 3, ".txt": 2, ".rst": 2, ".pdf": 1}.get(path.suffix.lower(), 0)
    role_score = 1 if ROLE_DRAFT.search(name) else 0
    return (role_score, ext_score, path.stat().st_size if path.exists() else 0)


def load_materials(
    input_dir: Path,
    case: dict,
    sources: list[str] | None = None,
    *,
    parse_work_dir: Path | None = None,
    ocr_mode: str = "auto",
):
    root = Path(input_dir).resolve()
    files = {p.relative_to(root).as_posix(): p for p in sorted(root.rglob("*"))
             if p.is_file() and p.resolve().is_relative_to(root) and not p.is_symlink()
             and not any(c.startswith(".") for c in p.relative_to(root).parts)
             and p.name.lower() not in IGNORE}
    context, issues, selected, inline, refs = [], [], [], {}, set()
    terms, overrides, glossary_files = {}, [], set()

    def add_terms(value):
        for key, pref in _term_pairs(value):
            if key in terms and terms[key] != pref:
                overrides.append({"term": key, "preferred": pref})
            else:
                terms[key] = pref

    def add_context(label, value):
        body = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        context.append({"source": label, "text": body[:40000], "truncated": len(body) > 40000})

    def add_path(raw, ref):
        p = _resolve(root, raw)
        if p:
            label = p.relative_to(root).as_posix()
            if label not in selected:
                selected.append(label)
            return
        issues.append({"code": "missing_declared_manuscript", "source": ref,
                       "requested": str(raw), "blocking": True})

    def consume(kind, ref, obj):
        if kind == "overrides":
            overrides.extend(v for v in obj if isinstance(v, dict))
        elif kind == "path":
            for value in obj if isinstance(obj, list) else [obj]:
                add_path(value, ref)
        elif kind == "inline":
            p = _resolve(root, obj)
            if p:
                add_path(obj, ref)
            elif not re.search(r"\s", obj.strip()) and Path(obj.strip()).suffix.lower() in MANUSCRIPT:
                add_path(obj, ref)
            else:
                inline[ref] = obj
        elif kind in {"context", "reference", "glossary"}:
            add_context(ref, obj)
            if kind == "glossary":
                payload = obj
                if isinstance(obj, dict):
                    payload = next((obj[k] for k in ("text", "body", "content", "entries", "terms") if k in obj), obj)
                add_terms(list(_markdown_terms(payload)) if isinstance(payload, str) else payload)
            for value in obj if isinstance(obj, list) else [obj]:
                if isinstance(value, dict):
                    value = next((value[k] for k in value if k in PATH_KEYS), None)
                p = _resolve(root, value)
                if p:
                    label = p.relative_to(root).as_posix()
                    refs.add(label)
                    if kind == "glossary":
                        glossary_files.add(label)

    for item in _case_items(case, root=True):
        consume(*item)

    for label, path in files.items():
        if path.suffix.lower() != ".json" or ROLE_CONTEXT.search(label) or label in refs:
            continue
        if path.name.lower() == "task.json":
            continue
        try:
            data = json.loads(_decode(path.read_bytes()))
        except (UnicodeError, ValueError):
            continue
        entries = []
        for kind, ref, value in _case_items(data, label + "#", root=True):
            if kind in {"context", "reference", "glossary", "overrides"}:
                consume(kind, ref, value)
            elif kind == "inline":
                entries.append(ref)
                inline[ref] = value
            elif kind == "path" and isinstance(value, str):
                relative_to_manifest = (path.parent / value).resolve()
                resolved = _resolve(root, value)
                if relative_to_manifest.is_relative_to(root) and relative_to_manifest.is_file():
                    resolved = relative_to_manifest
                if resolved and resolved != path:
                    target_name = resolved.relative_to(root).as_posix()
                    entries.append(target_name)
                    if label not in selected and target_name not in selected:
                        selected.append(target_name)
        if label in selected and entries:
            pos = selected.index(label)
            selected[pos:pos + 1] = entries

    if sources:
        selected = []
        issues = [item for item in issues if item["code"] != "missing_declared_manuscript"]
        for source in sources:
            if source in inline:
                selected.append(source)
            elif any(k.startswith(source + "#/") for k in inline):
                selected.extend(k for k in inline if k.startswith(source + "#/"))
            else:
                add_path(source, "--source")
    elif not selected and not any(i.get("blocking") for i in issues):
        candidates = [name for name, p in files.items() if p.suffix.lower() in MANUSCRIPT
                      and p.name.lower() != "task.md" and name not in refs and not ROLE_CONTEXT.search(name)]
        named = [name for name in candidates if ROLE_DRAFT.search(name)]
        if inline and not named:
            selected = list(inline)
        elif len(named or candidates) == 1:
            selected = named or candidates
        elif named and all(re.search(r"chapter|section|章节", n, re.I) for n in named):
            def order(name):
                return tuple(int(s) if s.isdigit() else s.lower() for s in re.split(r"(\d+)", name))
            selected = sorted(named, key=order)
        elif named or candidates:
            pool = named or candidates
            best = max(pool, key=lambda n: _rank_draft_candidate(n, files[n]))
            selected = [best]
            issues.append({
                "code": "multiple_manuscript_candidates",
                "selected": best,
                "candidates": pool,
                "blocking": False,
                "message": f"Selected '{best}' automatically; pass --source to choose another candidate if needed.",
            })

    selected = list(dict.fromkeys(selected))
    lines, mapping, formats = [], [], []
    for name in selected:
        if name in inline:
            rows = [(s, {"location": f"line {n}"}) for n, s in enumerate(inline[name].splitlines(), 1)]
            fmt = "txt"
        else:
            p = _resolve(root, name)
            if not p:
                issues.append({"code": "missing_source", "source": name, "blocking": True})
                continue
            fmt = p.suffix.lower().lstrip(".")
            if p.suffix.lower() not in MANUSCRIPT:
                issues.append({"code": "unsupported_manuscript", "source": name, "blocking": True})
                continue
            rows = _read_rows(p, issues, name, True, parse_work_dir=parse_work_dir, ocr_mode=ocr_mode)
        if not rows:
            continue
        formats.append(fmt)
        if lines and lines[-1] and rows[0][0]:
            lines.append("")
            mapping.append({"source": name, "location": "source boundary"})
        for n, (line, loc) in enumerate(rows, 1):
            lines.append(line)
            mapping.append({"source": name, "source_line": n, **loc})

    for name, path in files.items():
        if name in selected or path.suffix.lower() not in MANUSCRIPT | CONTEXT:
            continue
        rows = _read_rows(path, issues, name, False, parse_work_dir=parse_work_dir, ocr_mode=ocr_mode)
        body = "\n".join(line for line, _ in rows)
        add_context(name, body)
        if name in glossary_files or GLOSSARY_ROLE.search(name):
            try:
                add_terms(_external_glossary(path, body))
            except Exception as exc:
                issues.append({"code": "glossary_parse_error", "source": name, "message": str(exc)})
    fmt = formats[0] if len(set(formats)) == 1 else "md"
    trailing_newline = bool(lines)
    if len(selected) == 1 and lines:
        name = selected[0]
        if name in inline:
            trailing_newline = inline[name].endswith(("\r", "\n"))
        elif Path(name).suffix.lower() in TEXT:
            trailing_newline = _decode((root / name).read_bytes()).endswith(("\r", "\n"))
    text = "\n".join(lines) + ("\n" if trailing_newline else "")
    return {"text": text, "is_latex": fmt == "tex", "format": fmt, "line_map": mapping,
            "sources": selected, "context": context, "glossary": terms,
            "glossary_overrides": overrides, "warnings": issues, "all_files": list(files.keys())}
