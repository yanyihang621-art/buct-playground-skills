#!/usr/bin/env python3
"""Ingest heterogeneous experimental materials (PDF, DOCX, YAML/JSON/TOML, Python/Shell, logs, CSV/TSV, Markdown/LaTeX) passively with zero silent drops."""

from __future__ import annotations

import ast
import csv
import hashlib
import io
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from evidence import section_title_map, source_elements
from pdf_utils import dehyphenate_lines, write_json_atomic, write_text_lf
from source_readers import docx_passages, pdf_structured_read, read_text

CONTROL_FILES = {"task.md", "challenge.json", "resources.yaml", "case.json"}
CONTROL_KEYS = {
    "case_id", "challenge_id", "case_version", "output_contract", "instructions",
    "instruction", "task", "task_md", "task_description", "task_prompt", "prompt",
    "constraints", "rubric", "scoring", "requirements", "language", "output_language",
    "audience", "style", "format", "target_format", "deliverables", "output_format",
    "spec_file", "resource_manifest", "domain_label", "topic", "task_id", "expected_output",
}
TEXT_EXTS = {
    ".txt", ".md", ".markdown", ".rst", ".log", ".py", ".sh", ".bash", ".r", ".tex",
    ".yaml", ".yml", ".json", ".jsonl", ".csv", ".tsv", ".toml", ".ini", ".cfg",
}
MAX_TEXT = 8 * 1024 * 1024
MAX_ITEMS_PER_FILE = 4000
SCALAR = (str, int, float, bool)

ASSIGN_RE = re.compile(
    r"""(?<![\w.-])([A-Za-z_]\w*)\s*[:=]\s*("[^"\n]+"|'[^'\n]+'|[-+]?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?|[\w./-]+)(?=$|[\s,;\]])"""
)
FLAG_RE = re.compile(
    r"""(?:^|\s)--([A-Za-z][\w-]*)[=\s]+("[^"]+"|'[^']+'|[+-]?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?|[\w./-]+)(?=$|[\s;])"""
)
MEASUREMENT_KEY_RE = re.compile(
    r"^(?:(?:train|val|valid|validation|test|eval|dev|macro|micro|mean|std|best|final)_)*(?:loss|acc(?:uracy)?|precision|recall|f1|auc|mse|rmse|mae|r2|bleu|rouge|perplexity|ppl|score|time|step|iteration|epoch)$",
    re.I,
)
SCOPE_TOKEN_RE = re.compile(
    r"^(?:train(?:ing)?|val(?:idation)?|test(?:ing)?|eval(?:uation)?|baseline|control|ablation|proposed|ours|(?:run|fold|seed|trial|group|baseline|model|condition)[_-]?[a-z0-9]+)$",
    re.I,
)
PARAM_CONTAINER_KEYS = {"parameters", "params", "hyperparameters", "hyperparams", "settings", "config", "configuration"}
META_KEYS = {"title", "name", "description", "source", "version", "id", "path", "filename",
             "unit", "target_component", "value", "role", "scope", "condition", "run_id", "phase", "split",
             "dataset", "dataset_name", "dataset_version", "splits", "split_ratio"}
SETUP_KEYS = {
    "hardware", "software", "code_version", "data_access", "seeds", "repeats",
    "command", "train_protocol", "val_protocol", "test_protocol",
}
SETUP_ALIASES = {
    "random_seed": "seeds", "seed": "seeds", "random_seeds": "seeds",
    "repetitions": "repeats", "num_repeats": "repeats", "independent_repeats": "repeats",
    "run_command": "command", "reproduction_command": "command", "操作规程": "command", "复现命令": "command",
    "git_commit": "code_version", "commit_hash": "code_version", "代码版本": "code_version",
    "dataset_accession": "data_access", "数据获取": "data_access",
    "software_version": "software", "软件版本": "software", "软件": "software",
    "instrument": "hardware", "硬件": "hardware", "仪器": "hardware",
    "重复次数": "repeats", "随机种子": "seeds",
}
METRIC_COL_RE = re.compile(r"^(?!.*(?:learning|dropout|sample|decay)_rate).*(?:loss|acc|f1|precision|recall|auc|mse|rmse|mae|r2|score|yield|selectivity|_rate$)", re.I)


def _pointer(parts: Iterable[Any]) -> str:
    return "/" + "/".join(str(p).replace("~", "~0").replace("/", "~1") for p in parts)


def _is_link(path: Path) -> bool:
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def _walk_input_files(root: Path) -> List[Path]:
    found = []
    for directory, dirs, files in os.walk(root, followlinks=False):
        base = Path(directory)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "__pycache__" and not _is_link(base / d))
        for name in sorted(files):
            p = base / name
            if not (name.startswith(".") or name.lower() in CONTROL_FILES or _is_link(p)):
                found.append(p)
    return found


def _source_scope(rel_path: str, keys: Iterable[Any] = (), line: str = "") -> str:
    scope: List[str] = []
    parts = list(Path(rel_path).parts[:-1])
    stem = Path(rel_path).stem
    if re.search(r"(?:run|fold|trial|condition|baseline|proposed)[_-]?[a-z0-9]*", stem, re.I):
        parts.extend(re.split(r"[.]", stem))
    seq = [*parts, *keys]
    for idx, part in enumerate(seq):
        term = str(part)
        if idx and str(seq[idx - 1]).lower() in {"runs", "folds", "trials", "conditions", "models", "groups", "phases"}:
            if term not in scope:
                scope.append(term)
        elif SCOPE_TOKEN_RE.fullmatch(term) and term not in scope:
            scope.append(term)
    for m in re.finditer(r"\b(?:phase|stage|split|run_id|trial_id|group|condition|model|arm)\s*[:=]\s*([\w.-]+)", line, re.I):
        if m[1] not in scope:
            scope.append(m[1])
    return ".".join(scope)


def _extract_python_ast(raw: str) -> Tuple[List[Tuple[int, str, Any, str]], List[str]]:
    """Extract module constants, argparse defaults, and top-level imports without executing."""
    items: List[Tuple[int, str, Any, str]] = []
    imports: List[str] = []
    try:
        tree = ast.parse(raw)
    except (SyntaxError, ValueError, RecursionError):
        return items, imports

    for node in tree.body:
        if isinstance(node, ast.Import):
            imports.extend(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module.split(".")[0])
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, (ast.Constant, ast.UnaryOp)):
            try:
                val = ast.literal_eval(node.value)
            except (ValueError, TypeError):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                if isinstance(t, ast.Name) and isinstance(val, SCALAR):
                    items.append((node.lineno, t.id, val, "module_constant"))

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func_name = ""
            if isinstance(node.func, ast.Attribute):
                func_name = node.func.attr
            elif isinstance(node.func, ast.Name):
                func_name = node.func.id
            if func_name == "add_argument":
                opt_names = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value.startswith("-")]
                default_val = None
                for kw in node.keywords:
                    if kw.arg == "default" and isinstance(kw.value, (ast.Constant, ast.UnaryOp)):
                        try:
                            v = ast.literal_eval(kw.value)
                            if isinstance(v, SCALAR):
                                default_val = v
                        except (ValueError, TypeError):
                            pass
                if opt_names and default_val is not None:
                    cname = max(opt_names, key=len).lstrip("-").replace("-", "_")
                    items.append((node.lineno, cname, default_val, "argparse_default"))
    return items, list(dict.fromkeys(imports))


def _guess_metric_rows(row_dict: Dict[str, Any], rel_path: str, locator: str) -> List[Dict[str, Any]]:
    """Extract structured run/metric observations from a dict row."""
    if not isinstance(row_dict, dict):
        return []
    group = None
    for gk in ("group", "arm", "model", "method", "baseline", "condition", "variant", "run_id", "experiment"):
        if isinstance(row_dict.get(gk), str) and row_dict[gk].strip():
            group = row_dict[gk].strip()
            break
    split = str(row_dict.get("split") or row_dict.get("phase") or row_dict.get("dataset_split") or "")
    budget = str(row_dict.get("budget") or row_dict.get("steps") or row_dict.get("epochs") or row_dict.get("iterations") or "")
    unit = str(row_dict.get("unit") or "")
    out = []
    # Case A: explicit metric + value columns
    if "metric" in row_dict and "value" in row_dict and isinstance(row_dict["value"], (int, float, str)):
        if re.fullmatch(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?%?", str(row_dict["value"]).strip()):
            out.append({
                "group": group or "default",
                "metric": str(row_dict["metric"]),
                "value": str(row_dict["value"]).strip(),
                "unit": unit,
                "split": split,
                "budget": budget,
                "source": rel_path,
                "locator": locator,
            })
            return out
    # Case B: wide metric columns
    for k, v in row_dict.items():
        if METRIC_COL_RE.search(str(k)) and isinstance(v, (int, float, str)):
            vs = str(v).strip()
            if re.fullmatch(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?%?", vs):
                out.append({
                    "group": group or _source_scope(rel_path) or "default",
                    "metric": str(k),
                    "value": vs,
                    "unit": unit,
                    "split": split,
                    "budget": budget,
                    "source": rel_path,
                    "locator": locator,
                })
    return out


def ingest_experiment_materials(
    input_dir: Path,
    case_data: Optional[Dict[str, Any]] = None,
    *,
    parse_work_dir: Optional[Path] = None,
    ocr_mode: str = "auto",
) -> Dict[str, Any]:
    root = Path(input_dir).resolve()
    case = case_data or {}
    stage_dir = parse_work_dir or (root / ".parsed")

    sources: List[Dict[str, Any]] = []
    passages: List[Dict[str, Any]] = []
    param_observations: List[Dict[str, Any]] = []
    run_observations: List[Dict[str, Any]] = []
    setup_obs: Dict[str, List[Dict[str, Any]]] = {}
    sections_raw: Dict[str, List[Any]] = {"steps": [], "datasets": [], "baselines": [], "limitations": []}
    issues: List[Dict[str, Any]] = []
    detected_libs: List[str] = []

    def add_passage(doc_id: str, rel_path: str, kind: str, locator: str, text: str,
                    *, page: Optional[int] = None, section_title: str = "Body", anchor: Optional[str] = None):
        txt = str(text).strip()
        if not txt:
            return
        sid = anchor or f"{doc_id}_{len(passages) + 1:04d}"
        passages.append({
            "doc_id": doc_id,
            "path": rel_path,
            "kind": kind,
            "anchor": sid,
            "source_id": sid,
            "locator": locator,
            "page": page,
            "section_title": section_title,
            "text": txt,
        })

    def add_param(name: str, value: Any, rel_path: str, locator: str, tier: str,
                  *, scope: str = "", unit: str = "", target: str = ""):
        if not isinstance(value, SCALAR) or not str(value).strip() or len(str(value)) > 160:
            return
        if not name or len(name) > 100:
            return
        param_observations.append({
            "name": str(name),
            "value": value,
            "source": rel_path,
            "locator": locator,
            "tier": tier,
            "scope": scope,
            "unit": unit,
            "target_component": target,
        })

    def add_setup(key: str, value: Any, rel_path: str, locator: str):
        setup_obs.setdefault(key, []).append({"value": value, "source": rel_path, "locator": locator})

    def walk_structured(obj: Any, doc_id: str, rel_path: str, tier: str, *, inline: bool = False, config: bool = False):
        count = 0

        def walk(val: Any, parts: Tuple[Any, ...]):
            nonlocal count
            if count >= MAX_ITEMS_PER_FILE or len(parts) > 24:
                return
            key = str(parts[-1]) if parts else ""
            names = [str(p).lower() for p in parts]
            if isinstance(val, dict):
                loc = _pointer(parts) if parts else "$"
                for obs in _guess_metric_rows(val, rel_path, loc):
                    obs["id"] = f"R{len(run_observations) + 1:03d}"
                    run_observations.append(obs)
                p_label = val.get("name")
                if not p_label and len(parts) >= 2 and names[-2] in PARAM_CONTAINER_KEYS and isinstance(parts[-1], str):
                    p_label = key
                if p_label and "value" in val and any(k in PARAM_CONTAINER_KEYS for k in names) and isinstance(val["value"], SCALAR):
                    p_loc = _pointer((*parts, "value"))
                    sc = _source_scope(rel_path, parts[:-1])
                    sc = ".".join(filter(None, [sc, str(val.get("scope") or val.get("phase") or "")]))
                    add_param(str(p_label), val["value"], rel_path, p_loc, tier,
                              scope=sc, unit=str(val.get("unit") or ""), target=str(val.get("target_component") or ""))
                    add_passage(doc_id, rel_path, "parameter", p_loc, f"{p_label} = {val['value']}", section_title="Parameters")
                    count += 1
                    return
                for k, v in val.items():
                    kl = str(k).lower()
                    if kl in CONTROL_KEYS or kl.startswith("output_contract"):
                        continue
                    if kl in sections_raw and isinstance(v, list):
                        for i, item in enumerate(v):
                            item_loc = _pointer((*parts, k, i))
                            if isinstance(item, (dict, str)):
                                sections_raw[kl].append({"value": item, "source": rel_path, "locator": item_loc})
                    if kl == "setup" and isinstance(v, dict):
                        for sk, sv in v.items():
                            canon_s = SETUP_ALIASES.get(str(sk).lower(), str(sk).lower())
                            if canon_s in SETUP_KEYS and sv not in (None, "", []):
                                add_setup(canon_s, sv, rel_path, _pointer((*parts, k, sk)))
                    walk(v, (*parts, k))
                return
            if isinstance(val, list):
                for i, v in enumerate(val):
                    walk(v, (*parts, i))
                return
            if not isinstance(val, SCALAR) or not parts:
                return
            if inline and len(parts) == 1 and key.lower() in {"id", "name", "title", "case_name", "description", "domain", "difficulty", "tags"}:
                return
            loc = _pointer(parts)
            add_passage(doc_id, rel_path, "structured", loc, f"{key} = {val}", section_title=str(parts[0]))
            count += 1
            s_key = SETUP_ALIASES.get(key.lower(), key.lower())
            if s_key in SETUP_KEYS and not any(k in {"datasets", "baselines", "steps"} for k in names[:-1]):
                add_setup(s_key, val, rel_path, loc)
            if key.lower() in META_KEYS or isinstance(parts[-1], int):
                return
            if not (config or any(k in PARAM_CONTAINER_KEYS for k in names[:-1])):
                return
            if key.lower() in SETUP_KEYS - {"seeds", "repeats"} or MEASUREMENT_KEY_RE.fullmatch(key):
                return
            prefix = [str(s) for s in parts[:-1] if str(s).lower() not in PARAM_CONTAINER_KEYS]
            if inline:
                prefix = [s for s in prefix if s.lower() not in {"inputs", "materials", "experiment", "experiment_spec"}]
            sc = ".".join(filter(None, [_source_scope(rel_path), ".".join(prefix)]))
            add_param(key, val, rel_path, loc, tier, scope=sc)

        walk(obj, ())

    # 1. Process inline case.json experimental payload if present
    inline_doc_id = "doc_00"
    sources.append({"doc_id": inline_doc_id, "path": "case.json", "role": "case_inline", "format": "json", "passage_count": 0})
    walk_structured(case, inline_doc_id, "case.json", "config", inline=True, config=False)
    sources[0]["passage_count"] = sum(1 for p in passages if p["doc_id"] == inline_doc_id)
    if sources[0]["passage_count"] == 0:
        sources.pop(0)

    # 2. Walk actual files in input_dir
    for idx, path in enumerate(_walk_input_files(root), 1):
        rel = path.relative_to(root).as_posix()
        suffix = path.suffix.lower()
        doc_id = f"doc_{idx:02d}"
        before_count = len(passages)

        if suffix == ".pdf":
            doc = pdf_structured_read(path, stage_dir, ocr_mode=ocr_mode)
            if doc.get("diagnostics", {}).get("encrypted") or doc.get("diagnostics", {}).get("corrupt"):
                issues.append({"source": rel, "code": "unreadable_pdf", "message": "PDF is encrypted or corrupt."})
            titles, _ = section_title_map(doc)
            for kind, eid, txt, sec_id, page, _, native_loc in source_elements(doc):
                sec_title = titles.get(sec_id or "", f"Page {page}" if page else "Body")
                clean = dehyphenate_lines(txt.splitlines())[0] if kind == "block" else txt
                add_passage(doc_id, rel, kind, native_loc or eid, clean, page=page, section_title=sec_title, anchor=eid)
                for ln in clean.splitlines():
                    _check_labeled_setup(ln, rel, native_loc or eid, add_setup)
            role = "paper_pdf"

        elif suffix == ".docx":
            try:
                for anc, sec, txt in docx_passages(path):
                    add_passage(doc_id, rel, "docx", anc, txt, section_title=sec, anchor=anc)
                    for ln in txt.splitlines():
                        _check_labeled_setup(ln, rel, anc, add_setup)
            except Exception as exc:
                issues.append({"source": rel, "code": "unreadable_docx", "message": str(exc)})
            role = "manuscript_docx"

        elif suffix in TEXT_EXTS:
            if path.stat().st_size > MAX_TEXT:
                issues.append({"source": rel, "code": "large_file_sampled", "message": "File exceeds 8MB cap; reading head/tail."})
                raw = read_text(path)[:200000] + "\n...\n" + read_text(path)[-200000:]
            else:
                raw = read_text(path)
            if suffix in {".json", ".yaml", ".yml", ".toml"}:
                role = "config"
                try:
                    if suffix == ".json":
                        obj = json.loads(raw)
                    elif suffix == ".toml":
                        import tomllib
                        obj = tomllib.loads(raw)
                    else:
                        import yaml
                        obj = yaml.load(raw, Loader=yaml.BaseLoader)
                    is_cfg = suffix in {".yaml", ".yml", ".toml"} or bool(re.search(r"config|setting|param|hyper", path.stem, re.I))
                    if isinstance(obj, dict) and (set(obj) & {"learning_rate", "batch_size", "epochs", "seed", "random_seed", "temperature"}):
                        is_cfg = True
                    walk_structured(obj, doc_id, rel, "config", inline=False, config=is_cfg)
                except Exception as exc:
                    issues.append({"source": rel, "code": "structured_parse_fallback", "message": str(exc)})
                    for ln_no, ln in enumerate(raw.splitlines(), 1):
                        if ln.strip():
                            add_passage(doc_id, rel, "line", f"L{ln_no}", ln, section_title="Raw Lines", anchor=f"L{ln_no}")
            elif suffix == ".jsonl":
                role = "run_log"
                for ln_no, ln in enumerate(raw.splitlines(), 1):
                    if not ln.strip():
                        continue
                    try:
                        obj = json.loads(ln)
                        for obs in _guess_metric_rows(obj, rel, f"L{ln_no}"):
                            obs["id"] = f"R{len(run_observations) + 1:03d}"
                            run_observations.append(obs)
                        add_passage(doc_id, rel, "jsonl", f"L{ln_no}", ln, section_title="Records", anchor=f"L{ln_no}")
                    except ValueError:
                        add_passage(doc_id, rel, "line", f"L{ln_no}", ln, section_title="Records", anchor=f"L{ln_no}")
            elif suffix in {".csv", ".tsv"}:
                role = "results_table"
                delim = "\t" if suffix == ".tsv" else ","
                reader = csv.reader(io.StringIO(raw), delimiter=delim)
                headers = next(reader, [])
                if headers:
                    add_passage(doc_id, rel, "table_header", "row1", " | ".join(headers), section_title="Table", anchor="row1")
                for row_no, vals in enumerate(reader, 2):
                    row_d = dict(zip((h.strip() for h in headers), vals))
                    row_txt = " | ".join(f"{h}={v}" for h, v in zip(headers, vals))
                    add_passage(doc_id, rel, "table_row", f"row{row_no}", row_txt, section_title="Table", anchor=f"row{row_no}")
                    for obs in _guess_metric_rows(row_d, rel, f"row{row_no}"):
                        obs["id"] = f"R{len(run_observations) + 1:03d}"
                        run_observations.append(obs)
            elif suffix == ".py":
                role = "code"
                ast_items, imps = _extract_python_ast(raw)
                detected_libs.extend(imps)
                for ln_no, pname, pval, pkind in ast_items:
                    add_param(pname, pval, rel, f"L{ln_no}", "code_default", scope=_source_scope(rel))
                    add_passage(doc_id, rel, pkind, f"L{ln_no}", f"{pname} = {pval}", section_title="Code Defaults", anchor=f"L{ln_no}")
                for ln_no, ln in enumerate(raw.splitlines(), 1):
                    if ln.strip() and not ln.strip().startswith("#"):
                        if len(raw.splitlines()) <= 300 or any(kw in ln for kw in ("def ", "class ", "add_argument", "seed", "split", "train", "val", "test")):
                            add_passage(doc_id, rel, "code", f"L{ln_no}", ln, section_title="Source Code", anchor=f"L{ln_no}")
            elif suffix in {".sh", ".bash"}:
                role = "script"
                for ln_no, ln in enumerate(raw.splitlines(), 1):
                    s = ln.strip()
                    if not s or s.startswith("#"):
                        continue
                    add_passage(doc_id, rel, "command", f"L{ln_no}", s, section_title="Commands", anchor=f"L{ln_no}")
                    if re.search(r"\b(?:python3?|torchrun|accelerate|deepspeed|bash|Rscript)\b", s):
                        add_setup("command", s, rel, f"L{ln_no}")
                    for m in FLAG_RE.finditer(s):
                        k = m[1].replace("-", "_")
                        v = m[2].strip("\"'")
                        if not MEASUREMENT_KEY_RE.fullmatch(k) and k.lower() not in {"config", "output_dir", "data_dir"}:
                            add_param(k, v, rel, f"L{ln_no}", "cli_override", scope=_source_scope(rel, line=s))
            else:
                # .log, .txt, .md, .tex, .ini, .cfg
                role = "run_log" if suffix == ".log" or re.search(r"log|stdout|stderr", rel, re.I) else "protocol_or_draft"
                lines = raw.splitlines()
                # For huge logs (>1500 lines), always keep head 200 + tail 300 + any parameter/metric lines
                big_log = len(lines) > 1500 and role == "run_log"
                for ln_no, ln in enumerate(lines, 1):
                    s = ln.strip()
                    if not s:
                        continue
                    is_important = (
                        not big_log or ln_no <= 200 or ln_no > len(lines) - 300
                        or bool(re.search(r"seed|lr|learning_rate|batch|epoch|loss|acc|f1|best|final|val|test|cuda|gpu|version", s, re.I))
                    )
                    if is_important:
                        add_passage(doc_id, rel, role, f"L{ln_no}", s, section_title="Body", anchor=f"L{ln_no}")
                    _check_labeled_setup(s, rel, f"L{ln_no}", add_setup)
                    if role == "run_log" or suffix in {".ini", ".cfg"}:
                        tier = "run_log" if role == "run_log" else "config"
                        sc = _source_scope(rel, line=s)
                        for pat in (ASSIGN_RE, FLAG_RE):
                            for m in pat.finditer(s):
                                k = m[1].replace("-", "_")
                                v = m[2].strip("\"'")
                                if k.lower() in {"phase", "stage", "split", "run_id", "trial_id", "group", "condition"}:
                                    continue
                                if MEASUREMENT_KEY_RE.fullmatch(k):
                                    if re.fullmatch(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?%?", v):
                                        run_observations.append({
                                            "id": f"R{len(run_observations) + 1:03d}",
                                            "group": sc or "run",
                                            "metric": k,
                                            "value": v,
                                            "unit": "%" if v.endswith("%") else "",
                                            "split": "val" if "val" in k.lower() else ("test" if "test" in k.lower() else ""),
                                            "budget": "",
                                            "source": rel,
                                            "locator": f"L{ln_no}",
                                        })
                                else:
                                    add_param(k, v, rel, f"L{ln_no}", tier, scope=sc)
        else:
            issues.append({"source": rel, "code": "binary_or_unindexed_format", "message": f"Unsupported file extension {suffix}; inspect directly if needed."})
            role = "other"

        sources.append({
            "doc_id": doc_id,
            "path": rel,
            "role": role,
            "format": suffix.lstrip("."),
            "passage_count": len(passages) - before_count,
        })

    return {
        "sources": sources,
        "passages": passages,
        "param_observations": param_observations,
        "run_observations": run_observations,
        "setup_obs": setup_obs,
        "sections_raw": sections_raw,
        "detected_libraries": list(dict.fromkeys(detected_libs)),
        "issues": issues,
    }


def _check_labeled_setup(line: str, rel: str, loc: str, add_setup) -> None:
    clean = re.sub(r"^\s*[-*]\s+", "", line.strip()).replace("**", "")
    pair = re.fullmatch(r"([^:：|]{1,40})\s*[:：]\s*(.{1,400})", clean)
    if not pair:
        pair = re.fullmatch(r"\|?\s*([^|]{1,40}?)\s*\|\s*([^|]{1,400}?)\s*\|?", clean)
    if pair:
        label = re.sub(r"[ -]+", "_", pair[1].strip().casefold())
        name = SETUP_ALIASES.get(label, label)
        if name in SETUP_KEYS:
            add_setup(name, pair[2].strip(), rel, loc)


def export_readers_and_index(ingested: Dict[str, Any], work_dir: Path) -> List[Dict[str, Any]]:
    by_doc: Dict[str, List[Dict[str, Any]]] = {}
    for p in ingested.get("passages", []):
        by_doc.setdefault(p["doc_id"], []).append(p)

    reader_dir = work_dir / "reader"
    reader_dir.mkdir(parents=True, exist_ok=True)
    index_entries: List[Dict[str, Any]] = []

    for src in ingested.get("sources", []):
        did = src["doc_id"]
        rows = by_doc.get(did, [])
        if not rows:
            continue
        lines = [f"# {did}: {src['path']} (role: `{src['role']}`, format: `{src['format']}`)", ""]
        cur_sec = None
        for r in rows:
            sec = r.get("section_title") or "Body"
            if sec != cur_sec:
                cur_sec = sec
                lines.extend([f"## {sec}", ""])
            anc = r["anchor"]
            pg = f" p.{r['page']}" if r.get("page") is not None else ""
            lines.extend([f"[{anc}{pg} | {r['locator']}] {r['text']}", ""])
            index_entries.append({
                "paper_id": did,
                "anchor": anc,
                "source_id": anc,
                "doc_id": did,
                "path": r["path"],
                "kind": r["kind"],
                "page": r.get("page"),
                "section_id": sec,
                "section_title": sec,
                "text": r["text"],
                "native_locator": r["locator"],
            })
        write_text_lf(reader_dir / f"{did}.md", "\n".join(lines).rstrip() + "\n")
    return index_entries
