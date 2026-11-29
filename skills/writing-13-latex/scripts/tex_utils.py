#!/usr/bin/env python3
"""Cross-platform TeX utilities: atomic LF I/O, SHA-256, tool/font/asset probing, subprocess runner."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List


def write_text_lf(path: Path, text: str) -> None:
    """Atomically write UTF-8 text with LF newlines."""
    path.parent.mkdir(parents=True, exist_ok=True)
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp_", suffix=path.suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(norm)
        os.replace(tmp_name, str(path))
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def write_json_atomic(path: Path, data: Any) -> None:
    """Atomically write pretty JSON with LF newlines."""
    write_text_lf(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def probe_tool_version(tool_name: str) -> Dict[str, Any]:
    """Check whether a TeX binary exists on PATH and read its version banner."""
    exe = shutil.which(tool_name)
    if not exe:
        return {"tool": tool_name, "available": False, "path": None, "version": "not_installed"}
    try:
        proc = subprocess.run(
            [exe, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        first_line = (proc.stdout or proc.stderr or "").splitlines()[0].strip() if (proc.stdout or proc.stderr) else "unknown"
        return {"tool": tool_name, "available": True, "path": exe, "version": first_line}
    except Exception as exc:
        return {"tool": tool_name, "available": True, "path": exe, "version": f"probe_error: {exc}"}


def probe_fonts(limit: int = 200) -> Dict[str, Any]:
    """Discover installed system fonts via fc-list, categorizing CJK and Latin families."""
    exe = shutil.which("fc-list")
    if not exe:
        return {"available": False, "families": [], "cjk_fonts": [], "latin_fonts": []}
    try:
        proc = subprocess.run(
            [exe, ":", "family", "lang"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=12,
        )
        if proc.returncode != 0:
            return {"available": False, "families": [], "cjk_fonts": [], "latin_fonts": []}
        families: set[str] = set()
        cjk: set[str] = set()
        latin: set[str] = set()
        for line in (proc.stdout or "").splitlines():
            if not line.strip():
                continue
            fam_part, _, lang_part = line.partition(":lang=")
            fams = [f.strip() for f in fam_part.split(",") if f.strip()]
            for f in fams:
                families.add(f)
                if re.search(r"\b(?:zh|ja|ko)\b", lang_part, re.I) or re.search(
                    r"CJK|Noto\s+(?:Sans|Serif)\s+SC|SimSun|SimHei|FangSong|KaiTi|Songti|Heiti|PingFang|Source Han|WenQuanYi|AR PL|Fandol|Microsoft YaHei",
                    f,
                    re.I,
                ):
                    cjk.add(f)
                else:
                    latin.add(f)
        return {
            "available": True,
            "families": sorted(families)[:limit],
            "cjk_fonts": sorted(cjk)[:60],
            "latin_fonts": sorted(latin)[:80],
        }
    except Exception:
        return {"available": False, "families": [], "cjk_fonts": [], "latin_fonts": []}


def probe_tex_assets(names: List[str]) -> Dict[str, Optional[str] if False else Any]:
    """Batch-check TeX asset availability via kpsewhich."""
    exe = shutil.which("kpsewhich")
    if not exe or not names:
        return {n: None for n in names}
    clean = [n for n in dict.fromkeys(names) if n and not any(c in n for c in ("\n", "\r", "\0"))]
    out: Dict[str, Any] = {n: None for n in clean}
    try:
        proc = subprocess.run([exe, *clean], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
        lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        for p in lines:
            base = Path(p).name
            stem = Path(p).stem
            for cand in clean:
                if cand == base or cand == stem or cand == Path(base).stem:
                    out[cand] = p
        # Fallback individually only if batch had ambiguous mapping or omitted missing items
        if len(lines) < len(clean):
            for cand in clean:
                if out[cand] is None:
                    r = subprocess.run([exe, cand], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
                    val = (r.stdout or "").strip()
                    out[cand] = val.splitlines()[0].strip() if val else None
    except Exception:
        pass
    return out


def run_cmd(cmd: List[str], cwd: Path, timeout_s: int = 60) -> Dict[str, Any]:
    """Run a command inside cwd with strict timeout so TeX builds never hang."""
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
        return {
            "cmd": " ".join(cmd),
            "returncode": proc.returncode,
            "timed_out": False,
            "stdout_tail": "\n".join((proc.stdout or "").splitlines()[-40:]),
            "stderr_tail": "\n".join((proc.stderr or "").splitlines()[-20:]),
        }
    except subprocess.TimeoutExpired:
        return {
            "cmd": " ".join(cmd),
            "returncode": -1,
            "timed_out": True,
            "stdout_tail": "",
            "stderr_tail": f"Command timed out after {timeout_s}s.",
        }
