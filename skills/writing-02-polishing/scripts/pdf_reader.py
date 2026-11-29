"""Lightweight column-aware PDF reader and dehyphenation helper for academic polishing."""

from __future__ import annotations

import re
import shutil
import subprocess
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def dehyphenate_lines(lines: List[str]) -> Tuple[str, int]:
    """Rejoin soft line-break hyphens at line endings and return (text, join_count)."""
    if not lines:
        return "", 0
    out: List[str] = []
    joins = 0
    i = 0
    while i < len(lines):
        cur = lines[i].rstrip()
        if (
            cur.endswith("-")
            and not cur.endswith("--")
            and i + 1 < len(lines)
            and re.search(r"[A-Za-z]-$", cur)
        ):
            nxt = lines[i + 1].lstrip()
            m = re.match(r"^([A-Za-z][A-Za-z0-9'’-]*)(.*)$", nxt)
            if m:
                out.append(cur[:-1] + m.group(1) + m.group(2))
                joins += 1
                i += 2
                continue
        out.append(lines[i])
        i += 1
    return "\n".join(out), joins


def _table_to_markdown(rows: List[List[Any]]) -> str:
    clean_rows: List[List[str]] = []
    for r in rows:
        cells = [re.sub(r"\s+", " ", str(c or "")).strip().replace("|", r"\|") for c in r]
        if any(cells):
            clean_rows.append(cells)
    if not clean_rows:
        return ""
    ncols = max(len(r) for r in clean_rows)
    padded = [r + [""] * (ncols - len(r)) for r in clean_rows]
    lines = [
        "| " + " | ".join(padded[0]) + " |",
        "| " + " | ".join(["---"] * ncols) + " |",
    ]
    for r in padded[1:]:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def _overlap_ratio(inner: Tuple[float, float, float, float], outer: Tuple[float, float, float, float]) -> float:
    ix0 = max(inner[0], outer[0])
    iy0 = max(inner[1], outer[1])
    ix1 = min(inner[2], outer[2])
    iy1 = min(inner[3], outer[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area = max(1e-6, (inner[2] - inner[0]) * (inner[3] - inner[1]))
    return inter / area


def _sort_column_band(items: List[Dict[str, Any]], mid_x: float, span_margin: float) -> List[Dict[str, Any]]:
    """Order blocks and tables in natural single/two-column reading flow."""
    spanning: List[Dict[str, Any]] = []
    narrow: List[Dict[str, Any]] = []
    for it in items:
        x0, _, x1, _ = it["bbox"]
        spans_center = x0 < (mid_x - span_margin) and x1 > (mid_x + span_margin)
        if spans_center:
            spanning.append(it)
        else:
            narrow.append(it)

    spanning.sort(key=lambda b: (round(b["bbox"][1], 1), round(b["bbox"][0], 1)))
    narrow.sort(key=lambda b: (round(b["bbox"][1], 1), round(b["bbox"][0], 1)))

    ordered: List[Dict[str, Any]] = []
    idx = 0

    def _flush(band: List[Dict[str, Any]]) -> None:
        left = sorted([b for b in band if (b["bbox"][0] + b["bbox"][2]) * 0.5 <= mid_x], key=lambda b: (b["bbox"][1], b["bbox"][0]))
        right = sorted([b for b in band if (b["bbox"][0] + b["bbox"][2]) * 0.5 > mid_x], key=lambda b: (b["bbox"][1], b["bbox"][0]))
        ordered.extend(left)
        ordered.extend(right)

    for sp in spanning:
        sy0 = sp["bbox"][1]
        above: List[Dict[str, Any]] = []
        while idx < len(narrow) and narrow[idx]["bbox"][1] < sy0 - 4.0:
            above.append(narrow[idx])
            idx += 1
        _flush(above)
        ordered.append(sp)
    if idx < len(narrow):
        _flush(narrow[idx:])
    return ordered


def extract_pdf_rows(path: Path, issues: list, source: str, primary: bool) -> List[Tuple[str, Dict[str, Any]]]:
    """Extract column-aware reading-order paragraphs and tables from PDF cleanly."""
    try:
        import fitz  # type: ignore
    except ImportError:
        fitz = None

    if fitz is not None:
        try:
            doc = fitz.open(str(path))
        except Exception as exc:
            msg = str(exc)
            code = "encrypted_pdf" if ("password" in msg.lower() or "encrypt" in msg.lower()) else "unreadable_material"
            issues.append({"code": code, "source": source, "blocking": primary, "message": msg})
            return []
        try:
            if doc.is_encrypted:
                issues.append({"code": "encrypted_pdf", "source": source, "blocking": primary, "message": "Encrypted PDF requires a password."})
                return []

            rows: List[Tuple[str, Dict[str, Any]]] = []
            for pno, page in enumerate(doc, 1):
                rect = page.rect
                width = float(rect.width or 595.0)
                height = float(rect.height or 842.0)
                mid_x = width * 0.5
                span_margin = width * 0.08

                table_items: List[Dict[str, Any]] = []
                table_bboxes: List[Tuple[float, float, float, float]] = []
                if hasattr(page, "find_tables"):
                    try:
                        finder = page.find_tables()
                        for t_idx, tab in enumerate(getattr(finder, "tables", []) or [], 1):
                            extracted = tab.extract() if hasattr(tab, "extract") else []
                            md = _table_to_markdown(extracted)
                            tb = tuple(float(v) for v in tab.bbox) if getattr(tab, "bbox", None) else None
                            if md and tb:
                                table_bboxes.append(tb)
                                table_items.append({
                                    "kind": "table",
                                    "bbox": tb,
                                    "text": md,
                                    "id": f"p{pno}_tab_{t_idx}",
                                })
                    except Exception:
                        pass

                text_items: List[Dict[str, Any]] = []
                for b_idx, blk in enumerate(page.get_text("blocks") or [], 1):
                    if len(blk) < 5:
                        continue
                    x0, y0, x1, y1, raw_txt = float(blk[0]), float(blk[1]), float(blk[2]), float(blk[3]), str(blk[4] or "")
                    blk_type = blk[6] if len(blk) > 6 else 0
                    if blk_type != 0 or not raw_txt.strip():
                        continue
                    # Drop narrow top/bottom running headers/footers & page numbers
                    if (y1 < height * 0.055 or y0 > height * 0.945) and len(raw_txt.strip()) <= 80:
                        continue
                    bbox = (x0, y0, x1, y1)
                    if any(_overlap_ratio(bbox, tb) >= 0.5 for tb in table_bboxes):
                        continue
                    text_items.append({
                        "kind": "block",
                        "bbox": bbox,
                        "text": raw_txt,
                        "id": f"p{pno}_b{b_idx:02d}",
                    })

                if not text_items and not table_items:
                    issues.append({
                        "code": "pdf_page_without_text",
                        "source": source,
                        "page": pno,
                        "blocking": False,
                        "message": "PDF page has no embedded text; consider rendering page image.",
                    })
                    continue

                ordered = _sort_column_band(text_items + table_items, mid_x, span_margin)
                for item in ordered:
                    txt = unicodedata.normalize("NFKC", item["text"])
                    if item["kind"] == "table":
                        for ln in txt.splitlines():
                            if ln.strip():
                                rows.append((ln.strip(), {"location": f"p.{pno} ({item['id']})", "page": pno, "anchor": item["id"]}))
                    else:
                        joined_lines, _ = dehyphenate_lines(txt.splitlines())
                        para = " ".join(part.strip() for part in joined_lines.splitlines() if part.strip())
                        if para:
                            rows.append((para, {"location": f"p.{pno} ({item['id']})", "page": pno, "anchor": item["id"]}))
            if rows:
                return rows
        finally:
            doc.close()

    # Fallback: pypdf or pdftotext
    try:
        from pypdf import PdfReader  # type: ignore
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            issues.append({"code": "encrypted_pdf", "source": source, "blocking": primary, "message": "Encrypted PDF requires a password."})
            return []
        pages = [page.extract_text() or "" for page in reader.pages]
    except ImportError:
        tool = shutil.which("pdftotext")
        if not tool:
            raise RuntimeError("PDF requires PyMuPDF, pypdf, or pdftotext.")
        result = subprocess.run([tool, "-layout", "-enc", "UTF-8", str(path), "-"], check=True, timeout=30, capture_output=True)
        pages = result.stdout.decode("utf-8", errors="replace").removesuffix("\f").split("\f")

    out: List[Tuple[str, Dict[str, Any]]] = []
    for pno, contents in enumerate(pages, 1):
        if not contents.strip():
            issues.append({"code": "pdf_page_without_text", "source": source, "page": pno, "blocking": False, "message": "Inspect page image."})
            continue
        clean, _ = dehyphenate_lines(contents.splitlines())
        for lno, line in enumerate(clean.splitlines(), 1):
            if line.strip():
                out.append((line.strip(), {"location": f"p.{pno}, line {lno}", "page": pno}))
    return out
