"""Lightweight document I/O for Writing 09: LF writes, DOCX passages, and 2-column PDF/table reading."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from zipfile import ZipFile

WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MATH = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"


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


def read_text(path: Path) -> str:
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("gb18030", errors="replace")


def dehyphenate_lines(lines: List[str]) -> Tuple[str, int]:
    """Rejoin soft line-break hyphens at line endings and return (text, join_count)."""
    if not lines:
        return "", 0
    out: List[str] = []
    joins = 0
    i = 0
    while i < len(lines):
        cur = lines[i].rstrip()
        if cur.endswith("-") and not cur.endswith("--") and i + 1 < len(lines) and re.search(r"[A-Za-z]-$", cur):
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


def _word_text(node: ET.Element) -> str:
    result: List[str] = []
    for item in node.iter():
        if item.tag in (WORD + "t", MATH + "t"):
            result.append(item.text or "")
        elif item.tag == WORD + "tab":
            result.append("\t")
        elif item.tag in (WORD + "br", WORD + "cr"):
            result.append("\n")
    return "".join(result)


def docx_passages(path: Path) -> Iterable[Tuple[str, str, str]]:
    """Yield (anchor, section_title, text) from DOCX paragraphs, tables, footnotes, and endnotes."""
    with ZipFile(path) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
        body = root.find(WORD + "body")
        if body is None:
            raise ValueError("DOCX document has no body")
        p_idx = t_idx = 0

        def blocks(node: ET.Element) -> Iterable[ET.Element]:
            for element in node:
                if element.tag in (WORD + "p", WORD + "tbl"):
                    yield element
                elif element.tag in (WORD + "sdt", WORD + "sdtContent", WORD + "customXml", WORD + "ins"):
                    yield from blocks(element)

        cur_sec = "Body"
        for block in blocks(body):
            if block.tag == WORD + "p":
                p_idx += 1
                txt = _word_text(block).strip()
                if not txt:
                    continue
                pstyle = block.find(f"{WORD}pPr/{WORD}pStyle")
                if pstyle is not None and "heading" in str(pstyle.get(WORD + "val", "")).lower():
                    cur_sec = txt
                yield f"para_{p_idx}", cur_sec, txt
            else:
                t_idx += 1
                rows = []
                for tr in block.findall(WORD + "tr"):
                    cells = [" ".join(_word_text(p).split()) for p in tr.findall(WORD + "tc")]
                    if any(cells):
                        rows.append(" | ".join(cells))
                if rows:
                    yield f"tab_{t_idx}", cur_sec, "\n".join(rows)

        for name in ("footnotes", "endnotes"):
            part = f"word/{name}.xml"
            if part in archive.namelist():
                for note in ET.fromstring(archive.read(part)):
                    if note.get(WORD + "type"):
                        continue
                    nid = note.get(WORD + "id") or "0"
                    txt = "\n".join(_word_text(p) for p in note.iter(WORD + "p")).strip()
                    if txt:
                        yield f"{name}_{nid}", name.title(), txt


def _table_to_markdown(rows: List[List[Any]]) -> str:
    clean = [
        [re.sub(r"\s+", " ", str(c or "")).strip().replace("|", r"\|") for c in r]
        for r in rows
    ]
    clean = [r for r in clean if any(r)]
    if not clean:
        return ""
    ncols = max(len(r) for r in clean)
    padded = [r + [""] * (ncols - len(r)) for r in clean]
    out = ["| " + " | ".join(padded[0]) + " |", "| " + " | ".join(["---"] * ncols) + " |"]
    for r in padded[1:]:
        out.append("| " + " | ".join(r) + " |")
    return "\n".join(out)


def _overlap_ratio(inner: Tuple[float, float, float, float], outer: Tuple[float, float, float, float]) -> float:
    ix0, iy0 = max(inner[0], outer[0]), max(inner[1], outer[1])
    ix1, iy1 = min(inner[2], outer[2]), min(inner[3], outer[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    return ((ix1 - ix0) * (iy1 - iy0)) / max(1e-6, (inner[2] - inner[0]) * (inner[3] - inner[1]))


def _sort_column_band(items: List[Dict[str, Any]], mid_x: float, span_margin: float) -> List[Dict[str, Any]]:
    spanning: List[Dict[str, Any]] = []
    narrow: List[Dict[str, Any]] = []
    for it in items:
        x0, _, x1, _ = it["bbox"]
        if x0 < (mid_x - span_margin) and x1 > (mid_x + span_margin):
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


def pdf_structured_read(path: Path, parse_work_dir: Optional[Path] = None, ocr_mode: str = "auto") -> Dict[str, Any]:
    """Column-aware PDF reading with inline table extraction and pypdf/pdftotext fallback."""
    _ = (parse_work_dir, ocr_mode)
    blocks: List[Dict[str, Any]] = []
    tables: List[Dict[str, Any]] = []
    uncertainties: List[Dict[str, Any]] = []

    try:
        import fitz  # type: ignore
    except ImportError:
        fitz = None

    if fitz is not None:
        try:
            doc = fitz.open(str(path))
        except Exception as exc:
            msg = str(exc)
            enc = "password" in msg.lower() or "encrypt" in msg.lower()
            return {
                "source_file": str(path), "status": "unable",
                "metadata": {"title": path.stem, "authors": []},
                "sections": [], "blocks": [], "tables": [],
                "uncertainties": [{"code": "encrypted_pdf" if enc else "corrupt_pdf", "message": msg}],
                "diagnostics": {"encrypted": enc, "corrupt": not enc, "page_count": 0},
            }
        try:
            if doc.is_encrypted:
                return {
                    "source_file": str(path), "status": "unable",
                    "metadata": {"title": path.stem, "authors": []},
                    "sections": [], "blocks": [], "tables": [],
                    "uncertainties": [{"code": "encrypted_pdf", "message": "Encrypted PDF requires a password."}],
                    "diagnostics": {"encrypted": True, "corrupt": False, "page_count": len(doc)},
                }

            t_counter = 0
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
                        for tab in getattr(finder, "tables", []) or []:
                            md = _table_to_markdown(tab.extract() if hasattr(tab, "extract") else [])
                            tb = tuple(float(v) for v in tab.bbox) if getattr(tab, "bbox", None) else None
                            if md and tb:
                                t_counter += 1
                                tid = f"tab_{t_counter}"
                                table_bboxes.append(tb)
                                tables.append({
                                    "table_id": tid,
                                    "caption": None,
                                    "markdown": md,
                                    "pages": [pno],
                                    "bbox": list(tb),
                                    "section_id": f"p{pno}",
                                })
                                table_items.append({"role": "table_ref", "table_id": tid, "bbox": tb, "text": md})
                    except Exception:
                        pass

                text_items: List[Dict[str, Any]] = []
                for b_idx, blk in enumerate(page.get_text("blocks") or [], 1):
                    if len(blk) < 5:
                        continue
                    x0, y0, x1, y1, raw_txt = float(blk[0]), float(blk[1]), float(blk[2]), float(blk[3]), str(blk[4] or "")
                    if (blk[6] if len(blk) > 6 else 0) != 0 or not raw_txt.strip():
                        continue
                    if (y1 < height * 0.055 or y0 > height * 0.945) and len(raw_txt.strip()) <= 80:
                        continue
                    bbox = (x0, y0, x1, y1)
                    if any(_overlap_ratio(bbox, tb) >= 0.5 for tb in table_bboxes):
                        continue
                    clean, _ = dehyphenate_lines(unicodedata.normalize("NFKC", raw_txt).splitlines())
                    para = " ".join(part.strip() for part in clean.splitlines() if part.strip())
                    if para:
                        text_items.append({"role": "body", "bbox": bbox, "text": para, "id": f"p{pno}_b{b_idx:02d}"})

                if not text_items and not table_items:
                    uncertainties.append({"code": "pdf_page_without_text", "pages": [pno], "message": f"Page {pno} has no extractable text."})
                    continue

                for item in _sort_column_band(text_items + table_items, mid_x, span_margin):
                    if item["role"] == "table_ref":
                        blocks.append({
                            "block_id": f"p{pno}_{item['table_id']}",
                            "page": pno,
                            "role": "table_ref",
                            "table_id": item["table_id"],
                            "section_id": None,
                            "text": item["text"],
                            "structured_text": item["text"],
                            "bbox": list(item["bbox"]),
                        })
                    else:
                        blocks.append({
                            "block_id": item["id"],
                            "page": pno,
                            "role": "body",
                            "section_id": None,
                            "text": item["text"],
                            "structured_text": item["text"],
                            "bbox": list(item["bbox"]),
                            "native_locator": f"p.{pno} ({item['id']})",
                        })

            return {
                "source_file": str(path),
                "status": "partial" if uncertainties else "success",
                "metadata": {"title": path.stem, "authors": []},
                "sections": [],
                "blocks": blocks,
                "tables": tables,
                "uncertainties": uncertainties,
                "diagnostics": {"encrypted": False, "corrupt": False, "page_count": len(doc)},
            }
        finally:
            doc.close()

    # Fallback if fitz is unavailable
    try:
        from pypdf import PdfReader  # type: ignore
        reader = PdfReader(str(path))
        for i, page in enumerate(reader.pages, 1):
            txt = (page.extract_text() or "").strip()
            blocks.append({
                "block_id": f"p{i}_b01", "page": i, "role": "body",
                "section_id": None, "text": txt, "structured_text": txt, "bbox": None,
            })
    except ImportError:
        exe = shutil.which("pdftotext")
        if not exe:
            raise RuntimeError("PDF text extraction requires PyMuPDF, pypdf, or pdftotext")
        res = subprocess.run([exe, "-layout", "-enc", "UTF-8", str(path), "-"], capture_output=True, check=True, timeout=90)
        pages = res.stdout.decode("utf-8", errors="replace").split("\f")
        if pages and not pages[-1].strip():
            pages.pop()
        for i, pt in enumerate(pages, 1):
            blocks.append({
                "block_id": f"p{i}_b01", "page": i, "role": "body",
                "section_id": None, "text": pt.strip(), "structured_text": pt.strip(), "bbox": None,
            })
    return {
        "source_file": str(path), "status": "partial",
        "metadata": {"title": path.stem, "authors": []},
        "sections": [], "blocks": blocks, "tables": [],
        "uncertainties": [], "diagnostics": {"encrypted": False, "corrupt": False, "page_count": len(blocks)},
    }
