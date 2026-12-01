#!/usr/bin/env python3
"""Parse scientific PDFs into reading-ordered, source-anchored JSON.

Backends: PyMuPDF when installed, otherwise Poppler pdftotext -bbox-layout.
Optional OCR: pdftoppm (or PyMuPDF) plus the Tesseract CLI.
No network access, shell interpolation, or PDF-content execution is used.
"""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import csv
import hashlib
import io
import json
import re
import shutil
import statistics
import subprocess
import sys
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Iterable, Sequence

VERSION = "1.0.0"
MATH_CHARS = set("=±×÷∑∏∫∂∇√∞≈≠≤≥∝→←↔αβγδεζηθικλμνξοπρστυφχψωΓΔΘΛΞΠΣΦΨΩ")
CAPTION_RE = re.compile(r"^\s*(?:fig(?:ure)?\.?|table|scheme|chart|图|表)\s*[S]?\d+", re.I)
HEADING_RE = re.compile(
    r"^\s*(?:abstract|introduction|background|methods?|methodology|materials?|"
    r"results?|discussion|conclusions?|references|bibliography|acknowledg(?:e)?ments?|"
    r"appendix|supplementary|supporting information|摘要|引言|背景|方法|材料|结果|讨论|"
    r"结论|参考文献|致谢|附录|补充材料)\s*$",
    re.I,
)
NUMBERED_HEADING_RE = re.compile(r"^\s*(\d+(?:\.\d+)*|[IVXLC]+)[.)]?\s+([^\d].{0,140})$")
PAGE_NUMBER_RE = re.compile(r"^\s*(?:page\s*)?\d+(?:\s*(?:/|of)\s*\d+)?\s*$", re.I)


class ParseError(RuntimeError):
    def __init__(self, message: str, code: int = 2):
        super().__init__(message)
        self.code = code


def sha256_file(path: Path) -> str:
    """Compute hex SHA-256 of a file using 1 MiB streaming reads."""
    digest = hashlib.sha256()
    with path.open("rb") as pdf_stream:
        for chunk in iter(lambda: pdf_stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path: Path, value: Any) -> None:
    """Serialize value as UTF-8 formatted JSON with trailing newline."""
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def as_float(raw_value: Any) -> float | None:
    """Convert raw value to float when valid, otherwise return None."""
    try:
        return float(raw_value)
    except (TypeError, ValueError):
        return None


def bbox_round(bbox: Sequence[float]) -> list[float]:
    """Round bounding box coordinates to 3 decimal places."""
    return [round(float(coord), 3) for coord in bbox]


def bbox_union(boxes: Iterable[Sequence[float]]) -> list[float]:
    """Compute minimal enclosing bounding box across non-empty boxes."""
    box_list = list(boxes)
    if not box_list:
        return [0.0, 0.0, 0.0, 0.0]
    return [
        min(float(box[0]) for box in box_list),
        min(float(box[1]) for box in box_list),
        max(float(box[2]) for box in box_list),
        max(float(box[3]) for box in box_list),
    ]


def xml_bbox(element: ET.Element) -> list[float]:
    values = [as_float(element.get(key)) for key in ("xMin", "yMin", "xMax", "yMax")]
    if any(value is None for value in values):
        return [0.0, 0.0, 0.0, 0.0]
    return [float(value) for value in values if value is not None]


def is_cjk(text: str) -> bool:
    return any("\u3400" <= char <= "\u9fff" for char in text)


def join_positioned_words(words: Sequence[dict[str, Any]]) -> str:
    """Reconstruct spaces from geometry; never alter the word glyphs."""
    output = ""
    previous: dict[str, Any] | None = None
    for word in words:
        text = str(word.get("text", ""))
        if not text:
            continue
        if previous is not None:
            previous_box = previous["bbox"]
            box = word["bbox"]
            gap = float(box[0]) - float(previous_box[2])
            height = max(1.0, min(previous_box[3] - previous_box[1], box[3] - box[1]))
            previous_text = str(previous.get("text", ""))
            no_space_punctuation = text.startswith((",", ".", ";", ":", "!", "?", ")", "]", "}", "%")) or previous_text.endswith(("(", "[", "{"))
            adjacent_cjk = is_cjk(previous_text[-1:]) and is_cjk(text[:1])
            if gap > 0.045 * height and not no_space_punctuation and not (adjacent_cjk and gap < 0.30 * height):
                output += " "
        output += text
        previous = word
    return output


def nonempty_count(text: str) -> int:
    return sum(not char.isspace() for char in text)


def join_sequenced_words(words: Sequence[dict[str, Any]]) -> str:
    """Join OCR words in engine sequence, preserving RTL rather than x-sorting it."""
    output = ""
    previous_text = ""
    for word in sorted(words, key=lambda item: item["sequence"]):
        text = str(word["text"])
        if not text:
            continue
        if previous_text:
            punctuation_join = text.startswith((",", ".", ";", ":", "!", "?", ")", "]", "}", "%")) or previous_text.endswith(("(", "[", "{"))
            adjacent_cjk = is_cjk(previous_text[-1:]) and is_cjk(text[:1])
            if not punctuation_join and not adjacent_cjk:
                output += " "
        output += text
        previous_text = text
    return output


def import_pymupdf() -> Any | None:
    with redirect_stdout(sys.stderr):
        try:
            import pymupdf  # type: ignore
            return pymupdf
        except ImportError:
            try:
                import fitz  # type: ignore
                return fitz
            except ImportError:
                return None


def tool_version(command: str, args: Sequence[str] = ("-v",)) -> str | None:
    executable = shutil.which(command)
    if not executable:
        return None
    try:
        result = subprocess.run(
            [executable, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=False
        )
        text = (result.stdout + "\n" + result.stderr).strip()
        return text.splitlines()[0] if text else None
    except (OSError, subprocess.SubprocessError):
        return None


def transformed_bbox(fitz: Any, matrix: Any, bbox: Sequence[float]) -> list[float]:
    """Project raw PDF bbox into rotation-normalized displayed-page coordinates."""
    rect_obj = fitz.Rect(bbox) * matrix
    return bbox_round([rect_obj.x0, rect_obj.y0, rect_obj.x1, rect_obj.y1])


def transformed_point(fitz: Any, matrix: Any, point: Sequence[float]) -> list[float]:
    """Project raw PDF point into rotation-normalized displayed-page coordinates."""
    pt_obj = fitz.Point(point) * matrix
    return [round(float(pt_obj.x), 3), round(float(pt_obj.y), 3)]


def sanitize_span(span: dict[str, Any], fitz: Any, rotation_matrix: Any) -> dict[str, Any]:
    flags = int(span.get("flags", 0) or 0)
    origin = span.get("origin")
    result: dict[str, Any] = {
        "text": str(span.get("text", "")),
        "bbox": transformed_bbox(fitz, rotation_matrix, span.get("bbox", [0, 0, 0, 0])),
        "font": span.get("font"),
        "size": round(float(span["size"]), 3) if as_float(span.get("size")) is not None else None,
        "flags": flags,
        "bold": bool(flags & 16),
        "italic": bool(flags & 2),
        "superscript_flag": bool(flags & 1),
        "monospace": bool(flags & 8),
        "origin": transformed_point(fitz, rotation_matrix, origin) if origin else None,
        "color": span.get("color"),
    }
    return result


def extract_with_pymupdf(
    pdf_path: Path, fitz: Any, first_page: int, last_page: int | None, extract_tables: bool
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    try:
        document = fitz.open(str(pdf_path))
    except Exception as exc:
        raise ParseError(f"PyMuPDF could not open the PDF: {exc}", 2) from exc
    if getattr(document, "needs_pass", False):
        document.close()
        raise ParseError("The PDF is encrypted and requires a password; no password was supplied.", 4)
    total_pages = int(document.page_count)
    final_page = min(last_page or total_pages, total_pages)
    if first_page > final_page:
        document.close()
        raise ParseError("The requested page range is empty.", 2)
    pages: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    table_warning_emitted = False
    for page_number in range(first_page, final_page + 1):
        page = document.load_page(page_number - 1)
        rotation = int(getattr(page, "rotation", 0) or 0)
        rotation_matrix = page.rotation_matrix
        direction_matrix = fitz.Matrix(rotation)
        page_record: dict[str, Any] = {
            "page": page_number,
            "width": round(float(page.rect.width), 3),
            "height": round(float(page.rect.height), 3),
            "rotation": rotation,
            "coordinate_space": "displayed_page_top_left",
            "extraction": "text",
            "blocks": [],
            "images": [],
            "reading_order": [],
        }
        try:
            raw = page.get_text("dict", sort=False)
        except Exception as exc:
            warnings.append({"code": "page_text_error", "page": page_number, "message": str(exc)})
            raw = {"blocks": []}
        for raw_block in raw.get("blocks", []):
            if int(raw_block.get("type", 0)) != 0:
                continue
            block_id = f"p{page_number:04d}_b{len(page_record['blocks']) + 1:03d}"
            block: dict[str, Any] = {
                "id": block_id,
                "type": "text",
                "bbox": transformed_bbox(fitz, rotation_matrix, raw_block.get("bbox", [0, 0, 0, 0])),
                "source": "pdf_text_layer",
                "role": "body",
                "lines": [],
            }
            for raw_line in raw_block.get("lines", []):
                spans = [sanitize_span(span, fitz, rotation_matrix) for span in raw_line.get("spans", [])]
                direction = list(raw_line["dir"]) if raw_line.get("dir") else None
                if direction:
                    direction = transformed_point(fitz, direction_matrix, direction)
                line = {
                    "id": f"{block_id}_l{len(block['lines']) + 1:02d}",
                    "bbox": transformed_bbox(fitz, rotation_matrix, raw_line.get("bbox", [0, 0, 0, 0])),
                    "text": "".join(span["text"] for span in spans),
                    "spans": spans,
                    "dir": direction,
                    "wmode": raw_line.get("wmode"),
                }
                block["lines"].append(line)
            block["text"] = "\n".join(line["text"] for line in block["lines"])
            block["character_count"] = nonempty_count(block["text"])
            if block["lines"]:
                page_record["blocks"].append(block)
        try:
            image_info = page.get_image_info(hashes=False, xrefs=True)
        except Exception as exc:
            image_info = []
            warnings.append({"code": "image_extraction_error", "page": page_number, "message": str(exc)})
        for index, info in enumerate(image_info, 1):
            image = {
                "id": f"p{page_number:04d}_i{index:03d}",
                "page": page_number,
                "bbox": transformed_bbox(fitz, rotation_matrix, info.get("bbox", [0, 0, 0, 0])),
                "width_px": info.get("width"),
                "height_px": info.get("height"),
                "xref": info.get("xref"),
                "colorspace": info.get("cs-name"),
            }
            page_record["images"].append(image)
            page_record["blocks"].append(
                {
                    "id": image["id"],
                    "type": "image",
                    "bbox": image["bbox"],
                    "source": "pdf_image",
                    "role": "image",
                    "lines": [],
                    "text": "",
                    "character_count": 0,
                }
            )
        page_record["character_count"] = sum(block["character_count"] for block in page_record["blocks"])
        if extract_tables:
            try:
                finder = getattr(page, "find_tables")
                found = finder()
            except AttributeError:
                if not table_warning_emitted:
                    warnings.append({"code": "table_engine_unavailable", "message": "This PyMuPDF version has no Page.find_tables()."})
                    table_warning_emitted = True
            except Exception as exc:
                warnings.append({"code": "table_extraction_error", "page": page_number, "message": str(exc)})
            else:
                for table_index, table in enumerate(found.tables, 1):
                    try:
                        rows = table.extract()
                        table_bbox = transformed_bbox(fitz, rotation_matrix, table.bbox)
                        line_ids = [
                            line["id"]
                            for block in page_record["blocks"]
                            if block["type"] == "text"
                            for line in block["lines"]
                            if point_in_box(box_center(line["bbox"]), table_bbox)
                        ]
                        header = getattr(table, "header", None)
                        tables.append(
                            {
                                "id": f"p{page_number:04d}_t{table_index:02d}",
                                "page": page_number,
                                "bbox": table_bbox,
                                "coordinate_space": "displayed_page_top_left",
                                "engine": "pymupdf.find_tables",
                                "row_count": int(getattr(table, "row_count", len(rows))),
                                "column_count": int(getattr(table, "col_count", max((len(r) for r in rows), default=0))),
                                "rows": rows,
                                "cells": [
                                    transformed_bbox(fitz, rotation_matrix, cell) if cell else None
                                    for row in table.rows for cell in row.cells
                                ],
                                "header": {"external": bool(getattr(header, "external", False)), "names": list(getattr(header, "names", []))} if header else None,
                                "source_line_ids": line_ids,
                                "verification": "engine_extracted_requires_visual_check",
                            }
                        )
                    except Exception as exc:
                        warnings.append({"code": "table_extraction_error", "page": page_number, "table_index": table_index, "message": str(exc)})
        pages.append(page_record)
    metadata = {str(key): value for key, value in (document.metadata or {}).items() if value not in (None, "")}
    source = {
        "backend": "pymupdf",
        "backend_version": getattr(fitz, "__version__", getattr(fitz, "VersionBind", "unknown")),
        "metadata": metadata,
        "pdf_page_count": total_pages,
        "coordinate_space": "displayed_page_top_left",
    }
    document.close()
    return pages, source, tables, warnings


def extract_with_pdftotext(
    pdf_path: Path, executable: str, first_page: int, last_page: int | None, temporary_root: Path
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    xhtml_path = temporary_root / "bbox.xhtml"
    command = [executable, "-bbox-layout", "-enc", "UTF-8", "-f", str(first_page)]
    if last_page is not None:
        command.extend(["-l", str(last_page)])
    command.extend([str(pdf_path), str(xhtml_path)])
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240, check=False)
    if result.returncode != 0 or not xhtml_path.exists():
        message = (result.stderr or result.stdout or "pdftotext did not create an output file").strip()
        if "password" in message.lower() or "encrypted" in message.lower():
            raise ParseError(f"The PDF is encrypted or password protected: {message}", 4)
        raise ParseError(f"pdftotext failed with exit code {result.returncode}: {message}", 2)
    try:
        root = ET.parse(xhtml_path).getroot()
    except (ET.ParseError, OSError) as exc:
        raise ParseError(f"Could not parse pdftotext bounding-box output: {exc}", 5) from exc
    xml_pages = root.findall(".//{*}page")
    if not xml_pages:
        raise ParseError("No pages were found in pdftotext output.", 5)
    pages: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for offset, xml_page in enumerate(xml_pages):
        page_number = first_page + offset
        page_record: dict[str, Any] = {
            "page": page_number,
            "width": round(as_float(xml_page.get("width")) or 0.0, 3),
            "height": round(as_float(xml_page.get("height")) or 0.0, 3),
            "rotation": None,
            "coordinate_space": "displayed_page_top_left",
            "extraction": "text",
            "blocks": [],
            "images": [],
            "reading_order": [],
        }
        for xml_block in xml_page.findall(".//{*}block"):
            block_id = f"p{page_number:04d}_b{len(page_record['blocks']) + 1:03d}"
            block: dict[str, Any] = {
                "id": block_id,
                "type": "text",
                "bbox": bbox_round(xml_bbox(xml_block)),
                "source": "pdftotext_bbox_layout",
                "role": "body",
                "lines": [],
            }
            for xml_line in xml_block.findall(".//{*}line"):
                words: list[dict[str, Any]] = []
                for xml_word in xml_line.findall(".//{*}word"):
                    words.append({"text": "".join(xml_word.itertext()), "bbox": bbox_round(xml_bbox(xml_word))})
                line_box = bbox_round(xml_bbox(xml_line))
                line = {
                    "id": f"{block_id}_l{len(block['lines']) + 1:02d}",
                    "bbox": line_box,
                    "text": join_positioned_words(words),
                    "spans": [
                        {"text": word["text"], "bbox": word["bbox"], "font": None, "size": None, "kind": "word"} for word in words
                    ],
                    "dir": None,
                    "wmode": None,
                }
                block["lines"].append(line)
            block["text"] = "\n".join(line["text"] for line in block["lines"])
            block["character_count"] = nonempty_count(block["text"])
            if block["lines"]:
                page_record["blocks"].append(block)
        page_record["character_count"] = sum(block["character_count"] for block in page_record["blocks"])
        pages.append(page_record)
    source = {
        "backend": "pdftotext_bbox_layout",
        "backend_version": tool_version("pdftotext") or "unknown",
        "metadata": {},
        "pdf_page_count": len(xml_pages) if first_page == 1 and last_page is None else None,
        "last_extracted_page": first_page + len(xml_pages) - 1,
        "page_count_note": "pdf_page_count is null for a bounded page range; last_extracted_page is always the final selected page.",
        "coordinate_space": "displayed_page_top_left",
        "rotation_note": "Poppler returns displayed-page coordinates; the original rotation flag is not retained by this backend.",
    }
    return pages, source, warnings


def extract_with_pdfplumber(pdf_path: Path, page_numbers: Sequence[int]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    tables: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    if not page_numbers:
        return tables, warnings
    try:
        import pdfplumber  # type: ignore
    except ImportError:
        return tables, warnings
    try:
        with pdfplumber.open(str(pdf_path)) as document:
            for page_number in page_numbers:
                try:
                    page = document.pages[page_number - 1]
                    found = page.find_tables()
                except Exception as exc:
                    warnings.append({"code": "table_extraction_error", "page": page_number, "message": str(exc)})
                    continue
                for table_index, table in enumerate(found, 1):
                    try:
                        rows = table.extract()
                        tables.append(
                            {
                                "id": f"p{page_number:04d}_t{table_index:02d}",
                                "page": page_number,
                                "bbox": bbox_round(table.bbox),
                                "coordinate_space": "displayed_page_top_left",
                                "engine": "pdfplumber.find_tables",
                                "row_count": len(rows),
                                "column_count": max((len(row) for row in rows), default=0),
                                "rows": rows,
                                "cells": [bbox_round(cell) if cell else None for row in table.rows for cell in row.cells],
                                "header": None,
                                "source_line_ids": [],
                                "verification": "engine_extracted_requires_visual_check",
                            }
                        )
                    except Exception as exc:
                        warnings.append({"code": "table_extraction_error", "page": page_number, "table_index": table_index, "message": str(exc)})
    except Exception as exc:
        warnings.append({"code": "pdfplumber_error", "message": str(exc)})
    return tables, warnings


def box_center(box: Sequence[float]) -> tuple[float, float]:
    return ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)


def point_in_box(point: tuple[float, float], box: Sequence[float]) -> bool:
    return box[0] <= point[0] <= box[2] and box[1] <= point[1] <= box[3]


def append_fallback_tables(tables: list[dict[str, Any]], fallback: Sequence[dict[str, Any]]) -> None:
    """Keep one candidate per region and stable page-local table IDs."""
    for candidate in fallback:
        same_page_tables = [table for table in tables if table["page"] == candidate["page"]]
        cx0, cy0, cx1, cy1 = candidate["bbox"]
        candidate_area = max(0, cx1 - cx0) * max(0, cy1 - cy0)
        for existing_table in same_page_tables:
            tx0, ty0, tx1, ty1 = existing_table["bbox"]
            overlap = max(0, min(cx1, tx1) - max(cx0, tx0)) * max(0, min(cy1, ty1) - max(cy0, ty0))
            combined = candidate_area + max(0, tx1 - tx0) * max(0, ty1 - ty0) - overlap
            if combined and overlap / combined >= 0.85:
                # Preserve disagreement for human review instead of silently overwriting primary cells.
                if existing_table.get("rows") != candidate.get("rows"):
                    existing_table["fallback_review_candidate"] = {
                        "engine": candidate["engine"], "bbox": candidate["bbox"], "rows": candidate["rows"]
                    }
                break
        else:
            new_table = dict(candidate, id=f"p{candidate['page']:04d}_t{len(same_page_tables) + 1:02d}")
            tables.append(new_table)


def enrich_table_cells(tables: Sequence[dict[str, Any]], pages: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Create explicit row/column cell records and map them to source lines."""
    warnings: list[dict[str, Any]] = []
    page_by_number = {page["page"]: page for page in pages}
    for table in tables:
        page = page_by_number.get(table["page"])
        rows = table.get("rows") or []
        row_count = len(rows)
        column_count = max((len(row) for row in rows), default=0)
        raw_cells = table.get("cells") or []
        geometry_complete = len(raw_cells) == row_count * column_count
        table["cell_mapping_complete"] = geometry_complete
        table["cell_objects"] = []
        if not geometry_complete:
            warnings.append(
                {
                    "code": "table_cell_geometry_unresolved",
                    "page": table["page"],
                    "table_id": table["id"],
                    "message": "Flat cell geometry does not match the extracted matrix; values are retained but cell boxes require visual review.",
                }
            )
        for row_index, row in enumerate(rows):
            for column_index in range(column_count):
                cell_box = raw_cells[row_index * column_count + column_index] if geometry_complete else None
                value = row[column_index] if column_index < len(row) else None
                line_ids: list[str] = []
                if page is not None and cell_box:
                    line_ids = [
                        line["id"]
                        for block in page["blocks"]
                        if block["type"] == "text"
                        for line in block.get("lines", [])
                        if point_in_box(box_center(line["bbox"]), cell_box)
                    ]
                table["cell_objects"].append(
                    {
                        "row": row_index + 1,
                        "column": column_index + 1,
                        "value": value,
                        "is_null": value is None,
                        "bbox": cell_box,
                        "source_line_ids": line_ids,
                        "geometry_status": "engine_returned" if cell_box else "unresolved",
                    }
                )
        if page is not None and not table.get("source_line_ids"):
            table["source_line_ids"] = [
                line["id"]
                for block in page["blocks"]
                if block["type"] == "text"
                for line in block.get("lines", [])
                if point_in_box(box_center(line["bbox"]), table["bbox"])
            ]
    return warnings


def table_error_pages(warnings: Sequence[dict[str, Any]]) -> set[int]:
    return {int(warning["page"]) for warning in warnings if warning.get("code") in ("table_extraction_error", "pdfplumber_error") and warning.get("page") is not None}


def projection_gaps(items: Sequence[dict[str, Any]], axis: int, minimum: float) -> list[tuple[float, float, float]]:
    start_index, end_index = (0, 2) if axis == 0 else (1, 3)
    intervals = sorted((float(item["bbox"][start_index]), float(item["bbox"][end_index])) for item in items)
    if len(intervals) < 2:
        return []
    gaps: list[tuple[float, float, float]] = []
    current_end = intervals[0][1]
    for start, end in intervals[1:]:
        if start - current_end >= minimum:
            gaps.append((current_end, start, start - current_end))
        current_end = max(current_end, end)
    return gaps


def interval_coverage(items: Sequence[dict[str, Any]], low: float, high: float) -> float:
    if high <= low or not items:
        return 0.0
    intervals = sorted((max(low, float(item["bbox"][1])), min(high, float(item["bbox"][3]))) for item in items)
    covered = 0.0
    current_start, current_end = intervals[0]
    for start, end in intervals[1:]:
        if start <= current_end:
            current_end = max(current_end, end)
        else:
            covered += max(0.0, current_end - current_start)
            current_start, current_end = start, end
    covered += max(0.0, current_end - current_start)
    return min(1.0, covered / (high - low))


def typical_block_height(blocks: Sequence[dict[str, Any]]) -> float:
    heights = [float(block["bbox"][3]) - float(block["bbox"][1]) for block in blocks if block["type"] == "text"]
    return statistics.median(heights) if heights else 12.0


def reading_order_xy_cut(blocks: Sequence[dict[str, Any]], page_width: float, depth: int = 0) -> list[dict[str, Any]]:
    """Recursive XY-cut; vertical columns precede horizontal bands when supported.

    A vertical split must have substantial y coverage on both sides in tall regions,
    preventing isolated equation numbers from becoming a separate page column.
    """
    if len(blocks) <= 1 or depth > 40:
        return sorted(blocks, key=lambda block: (block["bbox"][1], block["bbox"][0]))
    low_y = min(float(block["bbox"][1]) for block in blocks)
    high_y = max(float(block["bbox"][3]) for block in blocks)
    typical_height = typical_block_height(blocks)
    vertical_gaps = projection_gaps(blocks, axis=0, minimum=max(10.0, page_width * 0.012))
    vertical_choices: list[tuple[float, float, list[dict[str, Any]], list[dict[str, Any]]]] = []
    for start, end, width in vertical_gaps:
        cut = (start + end) / 2.0
        left = [block for block in blocks if box_center(block["bbox"])[0] < cut]
        right = [block for block in blocks if box_center(block["bbox"])[0] >= cut]
        if not left or not right:
            continue
        if high_y - low_y > 6.0 * typical_height:
            coverage = min(interval_coverage(left, low_y, high_y), interval_coverage(right, low_y, high_y))
            if coverage < 0.15:
                continue
        else:
            coverage = 1.0
        vertical_choices.append((width * max(0.05, coverage), cut, left, right))
    horizontal_gaps = projection_gaps(blocks, axis=1, minimum=max(3.0, typical_height * 0.20))
    grid_like = bool(
        horizontal_gaps
        and vertical_choices
        and max(float(block["bbox"][2]) for block in blocks) - min(float(block["bbox"][0]) for block in blocks) < page_width * 0.60
        and all(block["type"] == "text" and len(block.get("text", "").split()) <= 6 for block in blocks)
        and any(re.search(r"\d", block.get("text", "")) for block in blocks)
    )
    if vertical_choices and not grid_like:
        _, _, left, right = max(vertical_choices, key=lambda choice: choice[0])
        return reading_order_xy_cut(left, page_width, depth + 1) + reading_order_xy_cut(right, page_width, depth + 1)
    if horizontal_gaps:
        # Isolate spanning titles or captions before splitting whitespace inside columns.
        # Otherwise an unusually large paragraph gap can interleave two independent columns.
        spanning = [b["bbox"] for b in blocks if b["bbox"][2] - b["bbox"][0] >= page_width * 0.72]
        tops = {float(box[1]) for box in spanning}
        bottoms = {float(box[3]) for box in spanning}
        separators = [gap for gap in horizontal_gaps if gap[0] in bottoms or gap[1] in tops]
        start, end, _ = max(separators or horizontal_gaps, key=lambda gap: gap[2])
        cut = (start + end) / 2.0
        above = [block for block in blocks if box_center(block["bbox"])[1] < cut]
        below = [block for block in blocks if box_center(block["bbox"])[1] >= cut]
        if above and below:
            return reading_order_xy_cut(above, page_width, depth + 1) + reading_order_xy_cut(below, page_width, depth + 1)
    return sorted(blocks, key=lambda block: (block["bbox"][1], block["bbox"][0]))


def normalized_running_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).lower()
    normalized = re.sub(r"\d+", "#", normalized)
    return re.sub(r"\W+", "", normalized, flags=re.UNICODE)


def block_font_size(block: dict[str, Any]) -> float | None:
    sizes = [
        (float(span["size"]), nonempty_count(str(span.get("text", ""))))
        for line in block.get("lines", [])
        for span in line.get("spans", [])
        if as_float(span.get("size")) is not None and nonempty_count(str(span.get("text", ""))) > 0
    ]
    if not sizes:
        return None
    expanded = [size for size, count in sizes for _ in range(min(count, 100))]
    return statistics.median(expanded) if expanded else None


def block_is_bold(block: dict[str, Any]) -> bool:
    spans = [span for line in block.get("lines", []) for span in line.get("spans", [])]
    characters = sum(nonempty_count(str(span.get("text", ""))) for span in spans)
    bold = sum(nonempty_count(str(span.get("text", ""))) for span in spans if span.get("bold"))
    return characters > 0 and bold / characters >= 0.5


def formula_reasons(text: str) -> list[str]:
    stripped = text.strip()
    if not stripped or len(stripped) > 240:
        return []
    reasons: list[str] = []
    if re.search(r"(?:\(\s*\d+(?:[.-]\d+)*\s*\)|\[\s*\d+(?:[.-]\d+)*\s*\])\s*$", stripped):
        reasons.append("trailing_equation_number")
    math_count = sum(char in MATH_CHARS for char in stripped)
    if math_count >= 2:
        reasons.append("multiple_math_glyphs")
    if "=" in stripped and len(stripped.split()) <= 30:
        reasons.append("short_equality")
    return reasons


def classify_blocks(pages: Sequence[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    formulas: list[dict[str, Any]] = []
    figures: list[dict[str, Any]] = []
    running_candidates: dict[tuple[str, str], set[int]] = {}
    for page in pages:
        width, height = float(page["width"]), float(page["height"])
        for block in page["blocks"]:
            if block["type"] != "text" or not block["text"].strip():
                continue
            center_x, center_y = box_center(block["bbox"])
            region = "header" if center_y < height * 0.09 else "footer" if center_y > height * 0.91 else "body"
            if region != "body":
                key = (region, normalized_running_text(block["text"]))
                if key[1]:
                    running_candidates.setdefault(key, set()).add(page["page"])
            block["layout_region"] = region
            block["font_size"] = block_font_size(block)
            block["bold_fraction_based"] = block_is_bold(block)
            block["exclude_from_body"] = False
    for (region, normalized), page_numbers in running_candidates.items():
        if len(page_numbers) < 2 or len(normalized) < 2:
            continue
        for page in pages:
            if page["page"] not in page_numbers:
                continue
            for block in page["blocks"]:
                if block["type"] != "text":
                    continue
                if block.get("layout_region") == region and normalized_running_text(block["text"]) == normalized:
                    block["role"] = region
                    block["exclude_from_body"] = True
                    block["role_basis"] = "repeated_running_text"
    all_sizes = [block["font_size"] for page in pages for block in page["blocks"] if block.get("font_size")]
    body_size = statistics.median(all_sizes) if all_sizes else None
    for page in pages:
        width, height = float(page["width"]), float(page["height"])
        first_content_top = min(
            (float(candidate["bbox"][1]) for candidate in page["blocks"] if candidate["type"] == "text" and not candidate.get("exclude_from_body")),
            default=0.0,
        )
        for block in page["blocks"]:
            if block["type"] == "image":
                figures.append({"id": block["id"], "page": page["page"], "kind": "embedded_image", "bbox": block["bbox"], "caption_id": None})
                continue
            text = block["text"].strip()
            if not text:
                continue
            if block.get("exclude_from_body"):
                continue
            region = block.get("layout_region")
            if region in ("header", "footer") and PAGE_NUMBER_RE.match(text):
                block["role"] = region
                block["exclude_from_body"] = True
                block["role_basis"] = "page_number_pattern"
                continue
            size = block.get("font_size")
            center_x, center_y = box_center(block["bbox"])
            word_count = len(text.split())
            is_common_heading = bool(HEADING_RE.match(text))
            numbered_match = NUMBERED_HEADING_RE.match(text.replace("\n", " "))
            is_numbered_heading = bool(numbered_match and word_count <= 14 and not text.endswith((".", ";", ",")))
            is_font_heading = bool(size and body_size and size >= body_size * 1.15 and len(text) <= 160 and len(block["lines"]) <= 3)
            if page["page"] == 1 and abs(float(block["bbox"][1]) - first_content_top) <= max(4.0, height * 0.01) and center_y < height * 0.25 and len(text) <= 180 and not is_common_heading:
                centered = abs(center_x - width / 2.0) < width * 0.18
                if (size and body_size and size >= body_size * 1.25) or (size is None and centered and block["bbox"][0] > width * 0.10):
                    block["role"] = "title"
                    block["heading_level"] = 0
                    block["role_basis"] = "first_page_prominent_title_candidate"
                    continue
            if CAPTION_RE.match(text):
                block["role"] = "caption"
                block["role_basis"] = "caption_prefix"
                figures.append({"id": f"{block['id']}_caption", "page": page["page"], "kind": "caption", "bbox": block["bbox"], "text": block["text"], "source_block_id": block["id"]})
                continue
            if is_common_heading or is_numbered_heading or is_font_heading:
                block["role"] = "heading"
                block["role_basis"] = "heading_text_or_font_candidate"
                if numbered_match:
                    prefix = numbered_match.group(1)
                    block["heading_level"] = prefix.count(".") + 1 if prefix[0].isdigit() else 1
                else:
                    block["heading_level"] = 1
                continue
            if size and body_size and size < body_size * 0.85 and center_y > height * 0.65:
                block["role"] = "footnote_candidate"
                block["role_basis"] = "small_low_page_text"
            for line in block["lines"]:
                reasons = formula_reasons(line["text"])
                if reasons:
                    formulas.append(
                        {
                            "id": f"{line['id']}_formula",
                            "page": page["page"],
                            "bbox": line["bbox"],
                            "source_block_id": block["id"],
                            "source_line_id": line["id"],
                            "text": line["text"],
                            "spans": line["spans"],
                            "detection": reasons,
                            "verification": "candidate_only_compare_with_rendered_pdf",
                        }
                    )
        # Associate captions with the nearest image without claiming semantic identity.
        page_images = [figure for figure in figures if figure["page"] == page["page"] and figure["kind"] == "embedded_image"]
        captions = [figure for figure in figures if figure["page"] == page["page"] and figure["kind"] == "caption"]
        for caption in captions:
            if not page_images:
                continue
            caption_center = box_center(caption["bbox"])
            nearest = min(
                page_images,
                key=lambda image: abs(box_center(image["bbox"])[0] - caption_center[0])
                + min(abs(image["bbox"][1] - caption["bbox"][3]), abs(caption["bbox"][1] - image["bbox"][3])),
            )
            caption["nearest_image_id"] = nearest["id"]
    return formulas, figures


def assign_reading_order_and_sections(pages: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    current_path: list[str] = []
    for page in pages:
        eligible = [block for block in page["blocks"] if not block.get("exclude_from_body", False)]
        ordered = reading_order_xy_cut(eligible, float(page["width"]))
        page["reading_order"] = [block["id"] for block in ordered]
        for order, block in enumerate(ordered):
            block["reading_order"] = order
        current_path = list(current_path)
        block_by_id = {block["id"]: block for block in page["blocks"]}
        for block_id in page["reading_order"]:
            block = block_by_id[block_id]
            if block.get("role") == "heading":
                level = max(1, int(block.get("heading_level", 1)))
                current_path = current_path[: level - 1] + [block["text"].replace("\n", " ").strip()]
                sections.append(
                    {
                        "id": f"{block['id']}_section",
                        "page": page["page"],
                        "source_block_id": block["id"],
                        "title": block["text"],
                        "level": level,
                        "path": current_path.copy(),
                        "bbox": block["bbox"],
                        "verification": "heading_candidate",
                    }
                )
            block["section_path"] = current_path.copy()
            if current_path and re.search(r"references|bibliography|参考文献", current_path[-1], re.I) and block.get("role") == "body":
                block["role"] = "reference"
                block["role_basis"] = "within_detected_reference_section"
    return sections


def tesseract_languages(executable: str) -> list[str]:
    try:
        result = subprocess.run([executable, "--list-langs"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines()[1:] if line.strip() and not line.startswith("List of")]


def render_page(pdf_path: Path, page_number: int, dpi: int, destination: Path, fitz: Any | None) -> Path:
    output = destination / "page.png"
    pdftoppm = shutil.which("pdftoppm")
    if pdftoppm:
        prefix = destination / "page"
        result = subprocess.run(
            [pdftoppm, "-f", str(page_number), "-l", str(page_number), "-r", str(dpi), "-png", "-singlefile", str(pdf_path), str(prefix)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            check=False,
        )
        if result.returncode != 0 or not output.exists():
            raise ParseError(f"pdftoppm failed for page {page_number}: {(result.stderr or result.stdout).strip()}", 5)
        return output
    if fitz is not None:
        try:
            document = fitz.open(str(pdf_path))
            try:
                page = document.load_page(page_number - 1)
                pixmap = page.get_pixmap(matrix=fitz.Matrix(dpi / 72.0, dpi / 72.0), alpha=False)
                pixmap.save(str(output))
            finally:
                document.close()
        except Exception as exc:
            raise ParseError(f"PyMuPDF rendering failed for page {page_number}: {exc}", 5) from exc
        return output
    raise ParseError("Neither pdftoppm nor PyMuPDF is available to render OCR pages.", 3)


def parse_tesseract_tsv(text: str, page_number: int, dpi: int) -> list[dict[str, Any]]:
    reader = csv.DictReader(io.StringIO(text), delimiter="\t")
    lines: dict[tuple[int, int, int, int], list[dict[str, Any]]] = {}
    word_sequence = 0
    for row in reader:
        if row.get("level") != "5" or not (row.get("text") or "").strip():
            continue
        try:
            key = (int(row["page_num"]), int(row["block_num"]), int(row["par_num"]), int(row["line_num"]))
            left, top = float(row["left"]), float(row["top"])
            width, height = float(row["width"]), float(row["height"])
            confidence = float(row.get("conf", -1))
        except (KeyError, TypeError, ValueError):
            continue
        scale = 72.0 / dpi
        lines.setdefault(key, []).append(
            {
                "text": row["text"],
                "bbox": bbox_round([left * scale, top * scale, (left + width) * scale, (top + height) * scale]),
                "confidence": confidence if confidence >= 0 else None,
                "pixel_bbox": [left, top, width, height],
                "sequence": word_sequence,
            }
        )
        word_sequence += 1
    groups: dict[tuple[int, int], list[tuple[tuple[int, int, int, int], list[dict[str, Any]]]]] = {}
    for key, words in lines.items():
        groups.setdefault((key[1], key[2]), []).append((key, words))
    blocks: list[dict[str, Any]] = []
    for group_key in sorted(groups):
        block_id = f"p{page_number:04d}_ocr_b{len(blocks) + 1:03d}"
        block: dict[str, Any] = {"id": block_id, "type": "text", "source": "tesseract_ocr", "role": "body", "lines": []}
        for key, words in sorted(groups[group_key], key=lambda item: item[0]):
            words = sorted(words, key=lambda word: word["sequence"])
            confidences = [word["confidence"] for word in words if word["confidence"] is not None]
            block["lines"].append(
                {
                    "id": f"{block_id}_l{len(block['lines']) + 1:02d}",
                    "bbox": bbox_round(bbox_union([word["bbox"] for word in words])),
                    "text": join_sequenced_words(words),
                    "spans": [
                        {"text": word["text"], "bbox": word["bbox"], "font": None, "size": None, "kind": "ocr_word", "confidence": word["confidence"]}
                        for word in words
                    ],
                    "confidence": round(statistics.mean(confidences), 3) if confidences else None,
                    "ocr_order": list(key),
                    "dir": None,
                    "wmode": None,
                }
            )
        block["bbox"] = bbox_round(bbox_union([line["bbox"] for line in block["lines"]]))
        block["text"] = "\n".join(line["text"] for line in block["lines"])
        block["character_count"] = nonempty_count(block["text"])
        confidences = [line["confidence"] for line in block["lines"] if line["confidence"] is not None]
        block["confidence"] = round(statistics.mean(confidences), 3) if confidences else None
        blocks.append(block)
    return blocks


def apply_ocr(
    pdf_path: Path,
    pages: Sequence[dict[str, Any]],
    candidates: Sequence[int],
    language: str,
    dpi: int,
    fitz: Any | None,
    temporary_root: Path,
) -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []
    if not candidates:
        return warnings
    candidate_set = set(candidates)
    for page in pages:
        if page["page"] in candidate_set:
            page["ocr_status"] = "candidate"
    tesseract = shutil.which("tesseract")
    if not tesseract:
        for page in pages:
            if page["page"] in candidate_set:
                page["ocr_status"] = "unavailable"
        return [
            {
                "code": "ocr_unavailable",
                "pages": list(candidates),
                "message": "Pages need OCR or visual inspection, but the Tesseract executable was not found; no OCR attempt was made.",
            }
        ]
    available_languages = tesseract_languages(tesseract)
    requested_languages = language.split("+")
    missing = [item for item in requested_languages if available_languages and item not in available_languages]
    if missing:
        for page in pages:
            if page["page"] in candidate_set:
                page["ocr_status"] = "language_unavailable"
        return [{"code": "ocr_language_unavailable", "pages": list(candidates), "missing_languages": missing, "available_languages": available_languages}]
    failure_count = 0
    for page in pages:
        if page["page"] not in candidate_set or page.get("ocr_status") != "candidate":
            continue
        page["ocr_status"] = "attempted"
        original_blocks = page["blocks"]
        original_text_blocks = [block for block in original_blocks if block["type"] == "text"]
        image_blocks = [block for block in original_blocks if block["type"] == "image"]
        try:
            ocr_directory = temporary_root / "ocr_pages" / f"page_{page['page']:04d}"
            ocr_directory.mkdir(parents=True, exist_ok=True)
            image = render_page(pdf_path, page["page"], dpi, ocr_directory, fitz)
            result = subprocess.run(
                [tesseract, str(image), "stdout", "-l", language, "--psm", "3", "tsv"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=90,
                check=False,
            )
            if result.returncode != 0:
                raise ParseError((result.stderr or result.stdout or "Tesseract failed").strip(), 5)
            blocks = parse_tesseract_tsv(result.stdout, page["page"], dpi)
            page["original_text_character_count"] = page.get("character_count", 0)
            page["original_text_blocks_preserved"] = original_text_blocks
            if not blocks:
                page["blocks"] = original_blocks
                page["character_count"] = sum(block["character_count"] for block in original_text_blocks)
                page["extraction"] = "text" if original_text_blocks else "ocr_empty"
                page["ocr_status"] = "empty"
                warnings.append({"code": "ocr_empty", "page": page["page"], "message": "OCR returned no words; original blocks remain active and the page may be blank or unreadable."})
            else:
                page["blocks"] = blocks + image_blocks
                page["character_count"] = sum(block["character_count"] for block in blocks)
                page["extraction"] = "ocr"
                page["active_text_source"] = "tesseract_ocr"
                page["ocr_status"] = "succeeded"
                low_confidence = [block["id"] for block in blocks if block.get("confidence") is not None and block["confidence"] < 60]
                if low_confidence:
                    warnings.append({"code": "ocr_low_confidence", "page": page["page"], "blocks": low_confidence})
        except (OSError, subprocess.SubprocessError, ParseError) as exc:
            page["ocr_status"] = "failed"
            failure_count += 1
            warnings.append({"code": "ocr_failed", "page": page["page"], "message": str(exc)})
        write_json(temporary_root / "ocr_checkpoint.json", {"schema_version": "1.0", "status": "partial", "pages": list(pages)})
        if failure_count >= 2:
            skipped: list[int] = []
            for remaining in pages:
                if remaining["page"] in candidate_set and remaining.get("ocr_status") == "candidate":
                    remaining["ocr_status"] = "skipped_after_repeated_failures"
                    skipped.append(remaining["page"])
            warnings.append({"code": "ocr_aborted_after_failures", "pages": skipped, "message": "OCR stopped after two page failures; remaining candidate pages were not attempted."})
            break
    return warnings


def replacement_glyph_warnings(pages: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []
    for page in pages:
        bad_lines = [
            line["id"]
            for block in page["blocks"]
            if block["type"] == "text"
            for line in block.get("lines", [])
            if "\ufffd" in line["text"] or "\x00" in line["text"]
        ]
        if bad_lines:
            warnings.append({"code": "replacement_or_null_glyph", "page": page["page"], "lines": bad_lines})
    return warnings


def table_caption_pages(pages: Sequence[dict[str, Any]]) -> list[int]:
    return [
        page["page"]
        for page in pages
        for block in page["blocks"]
        if block["type"] == "text" and re.match(r"^\s*(?:table|表)\s*[S]?\d+", block["text"], re.I)
    ]


def table_caption_deficit_pages(pages: Sequence[dict[str, Any]], tables: Sequence[dict[str, Any]]) -> list[int]:
    caption_counts: dict[int, int] = {}
    for page_number in table_caption_pages(pages):
        caption_counts[page_number] = caption_counts.get(page_number, 0) + 1
    table_counts: dict[int, int] = {}
    for table in tables:
        page_number = int(table["page"])
        table_counts[page_number] = table_counts.get(page_number, 0) + 1
    return sorted(page for page, count in caption_counts.items() if table_counts.get(page, 0) < count)


def markdown_escape_cell(value: Any) -> str:
    if value is None:
        return "<null>"
    return str(value).replace("|", "\\|").replace("\r", "").replace("\n", "<br>")


def tables_markdown(tables: Sequence[dict[str, Any]]) -> str:
    output = ["# Extracted tables", "", "Column labels below are generic unless supplied by the PDF metadata; the first extracted row is not assumed to be a header. `<null>` is a JSON null marker, not source text; an empty Markdown cell represents an empty string.", ""]
    if not tables:
        output.extend(["No table structure was extracted. Inspect `qc_report.json` and the rendered PDF before concluding that no tables exist.", ""])
    for table in tables:
        output.extend(
            [
                f"## {table['id']} — PDF page {table['page']}",
                "",
                f"<!-- bbox: {table['bbox']}; engine: {table['engine']}; verification: {table['verification']} -->",
                "",
            ]
        )
        rows = table.get("rows") or []
        column_count = max((len(row) for row in rows), default=0)
        if not rows or column_count == 0:
            output.extend(["No cell matrix returned.", ""])
            continue
        output.append("| " + " | ".join(f"Column {index + 1}" for index in range(column_count)) + " |")
        output.append("| " + " | ".join("---" for _ in range(column_count)) + " |")
        for row in rows:
            padded = list(row) + [None] * (column_count - len(row))
            output.append("| " + " | ".join(markdown_escape_cell(cell) for cell in padded) + " |")
        output.append("")
    return "\n".join(output)


def document_markdown(document: dict[str, Any]) -> str:
    output = [
        f"# Source-anchored extraction: {document['source']['file_name']}",
        "",
        f"<!-- source_sha256: {document['source']['sha256']}; backend: {document['source']['backend']} -->",
        "",
        "Raw line glyphs and coordinates are authoritative in `document.json`. Markdown headings and roles are parser inferences. Headers and footers are listed separately from body text.",
        "",
    ]
    running: list[str] = []
    for page in document["pages"]:
        output.extend([f"<!-- PDF page {page['page']} -->", f"## PDF page {page['page']}", ""])
        block_by_id = {block["id"]: block for block in page["blocks"]}
        for block_id in page["reading_order"]:
            block = block_by_id[block_id]
            output.append(f"<!-- {block['id']} | bbox: {block['bbox']} | role: {block.get('role', 'body')} -->")
            if block["type"] == "image":
                output.extend([f"**Embedded image `{block['id']}`** (bbox `{block['bbox']}`; no semantic interpretation applied).", ""])
                continue
            text = block["text"]
            role = block.get("role")
            if role == "title":
                output.append("# " + text.replace("\n", " "))
            elif role == "heading":
                level = min(6, max(2, int(block.get("heading_level", 1)) + 1))
                output.append("#" * level + " " + text.replace("\n", " "))
            else:
                output.append("  \n".join(text.splitlines()))
            output.append("")
        for block in page["blocks"]:
            if block.get("exclude_from_body") and block["type"] == "text":
                running.append(f"- PDF page {page['page']}, {block['id']}, {block['role']}, bbox `{block['bbox']}`: {block['text']}")
    output.extend(["## Detected headers and footers", ""])
    output.extend(running or ["None detected. This does not prove that none are present.", ""])
    return "\n".join(output)


def make_manifest(output_directory: Path, source_sha256: str) -> dict[str, Any]:
    files: dict[str, Any] = {}
    for name in ("document.json", "document.md", "tables.json", "tables.md", "formulas.json", "figures.json", "sections.json", "qc_report.json", "bbox.xhtml"):
        path = output_directory / name
        if path.exists():
            files[name] = {"bytes": path.stat().st_size, "sha256": sha256_file(path)}
    return {"schema_version": "1.0", "parser_version": VERSION, "source_sha256": source_sha256, "files": files}


def parse_pdf(arguments: argparse.Namespace) -> dict[str, Any]:
    """Run deterministic PDF extraction, table discovery, optional OCR, and layout classification."""
    pdf_path = Path(arguments.input).expanduser().resolve()
    if not pdf_path.is_file():
        raise ParseError(f"Input PDF does not exist or is not a file: {pdf_path}", 2)
    if pdf_path.suffix.lower() != ".pdf":
        raise ParseError("Input must have a .pdf extension; inspect mismatched files manually rather than guessing.", 2)
    output_directory = Path(arguments.output).expanduser().resolve()
    if output_directory.exists() and any(output_directory.iterdir()):
        raise ParseError("Use a fresh empty output directory; refusing to mix prior extraction artifacts with this run.", 2)
    output_directory.mkdir(parents=True, exist_ok=True)
    source_sha256 = sha256_file(pdf_path)
    pymupdf_mod = import_pymupdf() if arguments.backend in ("auto", "pymupdf") else None
    warnings: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    if arguments.backend == "pymupdf" and pymupdf_mod is None:
        raise ParseError("PyMuPDF backend was requested but neither pymupdf nor fitz is installed.", 3)
    pdftotext_bin = shutil.which("pdftotext")
    if pymupdf_mod is not None:
        pages, source, tables, backend_warnings = extract_with_pymupdf(
            pdf_path=pdf_path,
            fitz=pymupdf_mod,
            first_page=arguments.first_page,
            last_page=arguments.last_page,
            extract_tables=not arguments.no_tables,
        )
        warnings.extend(backend_warnings)
    elif arguments.backend in ("auto", "pdftotext") and pdftotext_bin:
        pages, source, backend_warnings = extract_with_pdftotext(
            pdf_path=pdf_path,
            executable=pdftotext_bin,
            first_page=arguments.first_page,
            last_page=arguments.last_page,
            temporary_root=output_directory,
        )
        warnings.extend(backend_warnings)
    elif arguments.backend == "pdftotext":
        raise ParseError("pdftotext backend was requested but the executable was not found on PATH.", 3)
    else:
        raise ParseError("No PDF text backend is available. Install PyMuPDF or provide Poppler pdftotext on PATH.", 3)
    source.update({"file_name": pdf_path.name, "sha256": source_sha256, "parser_version": VERSION})
    if arguments.last_page is not None and (not pages or pages[-1]["page"] < arguments.last_page):
        warnings.append({"code": "requested_page_range_truncated", "requested_last_page": arguments.last_page,
                         "actual_last_page": pages[-1]["page"] if pages else None,
                         "message": "Requested page range was not fully present; do not report full requested coverage."})
    if source["backend"] == "pdftotext_bbox_layout":
        warnings.append({"code": "backend_structure_limits", "message": "Poppler word boxes do not provide embedded-image inventory, font metrics, or original rotation flags; empty arrays do not establish absence."})
    write_json(
        output_directory / "extraction_checkpoint.json",
        {"schema_version": "1.0", "status": "partial", "source": source, "pages": pages, "tables": tables, "warnings": warnings},
    )
    if not arguments.no_tables:
        covered_pages = {int(table["page"]) for table in tables}
        if not tables:
            fallback_pages = [page["page"] for page in pages]
        else:
            fallback_pages = sorted(set(table_caption_deficit_pages(pages, tables)) | (table_error_pages(warnings) - covered_pages))
        plumber_tables, plumber_warnings = extract_with_pdfplumber(pdf_path=pdf_path, page_numbers=fallback_pages)
        append_fallback_tables(tables=tables, fallback=plumber_tables)
        warnings.extend({"code": "table_engine_disagreement", "page": table["page"], "table_id": table["id"],
                         "message": "Two engines disagree on one table region. Review both grids against the PDF."}
                        for table in tables if "fallback_review_candidate" in table)
        warnings.extend(plumber_warnings)
        warnings.extend(enrich_table_cells(tables=tables, pages=pages))
    low_text_pages = [page["page"] for page in pages if page.get("character_count", 0) < arguments.ocr_threshold]
    malformed_pages = [
        page["page"]
        for page in pages
        if any("\ufffd" in line["text"] or "\x00" in line["text"] for block in page["blocks"] if block["type"] == "text" for line in block.get("lines", []))
    ]
    ocr_candidates = sorted(set(low_text_pages + malformed_pages))
    if arguments.ocr == "always":
        ocr_candidates = [page["page"] for page in pages]
    if arguments.ocr == "never":
        if ocr_candidates:
            for page in pages:
                if page["page"] in ocr_candidates:
                    page["ocr_status"] = "disabled"
            warnings.append({"code": "ocr_disabled", "pages": ocr_candidates, "message": "Low-text or malformed pages were not OCR processed."})
    else:
        warnings.extend(
            apply_ocr(
                pdf_path=pdf_path,
                pages=pages,
                candidates=ocr_candidates,
                language=arguments.ocr_lang,
                dpi=arguments.dpi,
                fitz=pymupdf_mod,
                temporary_root=output_directory,
            )
        )
    formulas, figures = classify_blocks(pages)
    sections = assign_reading_order_and_sections(pages)
    warnings.extend(replacement_glyph_warnings(pages))
    caption_pages = table_caption_deficit_pages(pages, tables)
    if caption_pages and not arguments.no_tables:
        warnings.append(
            {
                "code": "table_caption_without_structure",
                "pages": caption_pages,
                "message": "Table captions were found but no structural table engine returned cells. Render and transcribe required tables with explicit verification.",
            }
        )
    source.update({"file_name": pdf_path.name, "sha256": source_sha256, "parser_version": VERSION})
    document = {"schema_version": "1.0", "source": source, "pages": pages, "tables": [table["id"] for table in tables]}
    write_json(output_directory / "document.json", document)
    (output_directory / "document.md").write_text(document_markdown(document), encoding="utf-8")
    write_json(output_directory / "tables.json", tables)
    (output_directory / "tables.md").write_text(tables_markdown(tables), encoding="utf-8")
    write_json(output_directory / "formulas.json", formulas)
    write_json(output_directory / "figures.json", figures)
    write_json(output_directory / "sections.json", sections)
    partial_codes = {
        "ocr_unavailable", "ocr_language_unavailable", "ocr_failed", "ocr_disabled", "ocr_empty", "ocr_aborted_after_failures",
        "page_text_error", "table_caption_without_structure", "table_extraction_error", "pdfplumber_error",
        "table_cell_geometry_unresolved", "replacement_or_null_glyph", "image_extraction_error",
        "requested_page_range_truncated",
        "table_engine_disagreement",
    }
    status = "partial" if any(warning.get("code") in partial_codes for warning in warnings) else "success"
    if any(page.get("character_count", 0) == 0 for page in pages):
        status = "partial"
    if not any(page.get("character_count", 0) for page in pages):
        status = "partial"
        warnings.append({"code": "no_extracted_text", "message": "No text was recovered on any selected page; do not infer document content from its filename."})
    qc_report = {
        "schema_version": "1.0",
        "status": status,
        "status_meaning": "Extraction completeness only; do not copy this field to the final task status without completing task-specific visual checks.",
        "source_sha256": source_sha256,
        "pages_selected": [page["page"] for page in pages],
        "requested_page_range": {"first": arguments.first_page, "last": arguments.last_page},
        "backend_capabilities": {"embedded_image_inventory": source["backend"] == "pymupdf",
                                 "font_metrics": source["backend"] == "pymupdf",
                                 "structure_requires_visual_check": True},
        "pages_with_text": [page["page"] for page in pages if page.get("character_count", 0) > 0],
        "low_text_pages": low_text_pages,
        "ocr_candidate_pages": ocr_candidates,
        "ocr_attempted_pages": [page["page"] for page in pages if page.get("ocr_status") in ("attempted", "succeeded", "empty", "failed")],
        "ocr_succeeded_pages": [page["page"] for page in pages if page.get("ocr_status") == "succeeded"],
        "ocr_empty_pages": [page["page"] for page in pages if page.get("ocr_status") == "empty"],
        "ocr_failed_pages": [page["page"] for page in pages if page.get("ocr_status") == "failed"],
        "ocr_unattempted_pages": [page["page"] for page in pages if page.get("ocr_status") in ("candidate", "unavailable", "language_unavailable", "disabled", "skipped_after_repeated_failures")],
        "ocr_pages": [page["page"] for page in pages if page.get("extraction") == "ocr"],
        "empty_or_unreadable_pages": [page["page"] for page in pages if page.get("character_count", 0) == 0],
        "table_count": len(tables),
        "formula_candidate_count": len(formulas),
        "figure_and_caption_record_count": len(figures),
        "section_candidate_count": len(sections),
        "warnings": warnings,
        "required_human_checks": [
            "Render pages relevant to the task and compare reading order, headings, special glyphs, superscripts/subscripts, tables, and captions.",
            "Treat formula records as candidates until visually compared with the PDF.",
            "Treat table cells as unverified until row/column membership and merged cells are checked.",
            "Do not equate a low-text page with a blank page unless its rendering is inspected.",
        ],
    }
    write_json(output_directory / "qc_report.json", qc_report)
    write_json(output_directory / "manifest.json", make_manifest(output_directory, source_sha256))
    return {
        "status": status,
        "output_directory": str(output_directory),
        "source_sha256": source_sha256,
        "backend": source["backend"],
        "pages": len(pages),
        "tables": len(tables),
        "formula_candidates": len(formulas),
        "warnings": len(warnings),
    }


def build_argument_parser() -> argparse.ArgumentParser:
    arg_parser = argparse.ArgumentParser(description=__doc__)
    arg_parser.add_argument("--input", required=True, help="Path to the source PDF")
    arg_parser.add_argument("--output", required=True, help="Directory for structured extraction artifacts")
    arg_parser.add_argument("--backend", choices=("auto", "pymupdf", "pdftotext"), default="auto")
    arg_parser.add_argument("--first-page", type=int, default=1, help="One-based first PDF page (default: 1)")
    arg_parser.add_argument("--last-page", type=int, default=None, help="One-based inclusive last PDF page")
    arg_parser.add_argument("--ocr", choices=("auto", "always", "never"), default="auto")
    arg_parser.add_argument("--ocr-lang", default="eng", help="Tesseract language expression, e.g. eng or chi_sim+eng")
    arg_parser.add_argument("--ocr-threshold", type=int, default=20, help="Attempt OCR below this many non-whitespace characters per page")
    arg_parser.add_argument("--dpi", type=int, default=220, help="Rasterization resolution for OCR")
    arg_parser.add_argument("--no-tables", action="store_true", help="Skip structural table detection")
    return arg_parser


def main(argv: Sequence[str] | None = None) -> int:
    arg_parser = build_argument_parser()
    parsed_args = arg_parser.parse_args(argv)
    if parsed_args.first_page < 1 or (parsed_args.last_page is not None and parsed_args.last_page < parsed_args.first_page):
        arg_parser.error("Require 1 <= first-page <= last-page.")
    if parsed_args.dpi < 72 or parsed_args.dpi > 600:
        arg_parser.error("OCR DPI must be between 72 and 600.")
    if parsed_args.ocr_threshold < 0:
        arg_parser.error("OCR threshold must be nonnegative.")
    try:
        summary = parse_pdf(parsed_args)
    except ParseError as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return exc.code
    except Exception as exc:
        print(json.dumps({"status": "failed", "error": f"Unexpected parser failure: {exc}"}, ensure_ascii=False), file=sys.stderr)
        return 5
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
