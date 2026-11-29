"""Lightweight column-aware PDF reader for writing-04 and writing-13 (pure PyMuPDF / pdftotext / pypdf)."""

from __future__ import annotations

import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from typing import Dict, List, Tuple

_HYPHEN_KEEP_PREFIXES = (
    "self", "cross", "pre", "post", "non", "multi", "semi", "anti", "sub",
    "co", "re", "de", "un", "well", "high", "low", "two", "three", "long", "short",
)


def _dehyphenate_and_unwrap(raw: str) -> str:
    """Repair soft line wraps and hyphen breaks within a PDF text block."""
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"([A-Za-z]{2,})-\n([a-z]{2,})", lambda m: (
        f"{m.group(1)}-{m.group(2)}" if m.group(1).lower() in _HYPHEN_KEEP_PREFIXES else f"{m.group(1)}{m.group(2)}"
    ), text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ""
    joined = [lines[0]]
    for ln in lines[1:]:
        prev = joined[-1]
        if prev.endswith("-") and not prev.endswith("--") and ln[:1].islower():
            joined[-1] = prev[:-1] + ln
        else:
            joined[-1] = prev + " " + ln
    return "\n".join(joined)


def _is_arxiv_stamp(x0: float, x1: float, width: float, txt: str) -> bool:
    if width <= 0:
        return False
    return (x0 < 0.08 * width and (x1 - x0) < 0.08 * width and bool(re.search(r"arXiv:\d|^\[\w+\.\w+\]$", txt, re.I)))


def _ordered_page_blocks(page, repeated_margin_texts: set[str]) -> List[str]:
    width, height = float(page.rect.width or 1.0), float(page.rect.height or 1.0)
    raw_blocks = []
    for blk in page.get_text("blocks"):
        if len(blk) >= 7 and blk[6] != 0:
            continue
        x0, y0, x1, y1, raw_txt = float(blk[0]), float(blk[1]), float(blk[2]), float(blk[3]), str(blk[4] or "")
        cleaned = _dehyphenate_and_unwrap(raw_txt)
        if not cleaned:
            continue
        if _is_arxiv_stamp(x0, x1, width, cleaned):
            continue
        in_margin = (y1 < 0.07 * height) or (y0 > 0.93 * height)
        if in_margin and (cleaned in repeated_margin_texts or re.fullmatch(r"\d{1,4}", cleaned)):
            continue
        raw_blocks.append((x0, y0, x1, y1, cleaned))

    if not raw_blocks:
        return []

    mid = width * 0.5
    left_cols = [b for b in raw_blocks if (b[0] + b[2]) * 0.5 < mid and b[2] <= mid + 0.06 * width]
    right_cols = [b for b in raw_blocks if (b[0] + b[2]) * 0.5 >= mid and b[0] >= mid - 0.06 * width]
    spanning = [b for b in raw_blocks if b not in left_cols and b not in right_cols]

    is_two_col = len(left_cols) >= 2 and len(right_cols) >= 2
    if is_two_col:
        min_col_y = min(min(b[1] for b in left_cols), min(b[1] for b in right_cols))
        max_col_y = max(max(b[3] for b in left_cols), max(b[3] for b in right_cols))
        top_span = sorted([b for b in spanning if b[1] < min_col_y + 12.0], key=lambda b: (round(b[1], 1), b[0]))
        mid_span = [b for b in spanning if min_col_y + 12.0 <= b[1] <= max_col_y - 12.0]
        bot_span = sorted([b for b in spanning if b[1] > max_col_y - 12.0], key=lambda b: (round(b[1], 1), b[0]))
        ordered = (
            top_span
            + sorted(left_cols, key=lambda b: (round(b[1], 1), b[0]))
            + sorted(right_cols, key=lambda b: (round(b[1], 1), b[0]))
            + sorted(mid_span, key=lambda b: (round(b[1], 1), b[0]))
            + bot_span
        )
    else:
        ordered = sorted(raw_blocks, key=lambda b: (round(b[1], 1), b[0]))
    return [b[4] for b in ordered]


def extract_pdf_passages(path: Path) -> Tuple[List[str], List[Dict]]:
    """Extract column-ordered PDF page texts and block-anchored passages."""
    try:
        import fitz
    except ImportError:
        fitz = None

    if fitz is not None:
        with fitz.open(path) as doc:
            if doc.needs_pass:
                raise ValueError("encrypted_pdf")
            margin_counts: Counter[str] = Counter()
            for page in doc:
                h = float(page.rect.height or 1.0)
                seen_on_page = set()
                for blk in page.get_text("blocks"):
                    if len(blk) >= 7 and blk[6] != 0:
                        continue
                    if blk[3] < 0.07 * h or blk[1] > 0.93 * h:
                        c = _dehyphenate_and_unwrap(str(blk[4] or ""))
                        if c and c not in seen_on_page:
                            seen_on_page.add(c)
                            margin_counts[c] += 1
            repeated = {t for t, cnt in margin_counts.items() if cnt >= 2}

            pages: List[str] = []
            passages: List[Dict] = []
            for pno, page in enumerate(doc, 1):
                blocks = _ordered_page_blocks(page, repeated)
                if not blocks:
                    fallback_txt = _dehyphenate_and_unwrap(page.get_text("text") or "")
                    blocks = [fallback_txt] if fallback_txt else []
                pages.append("\n".join(blocks))
                for idx, txt in enumerate(blocks, 1):
                    passages.append({"page": pno, "anchor": f"p{pno}_b{idx}", "text": txt})
            return pages, passages

    cmd = shutil.which("pdftotext")
    if cmd:
        proc = subprocess.run([cmd, "-layout", "-enc", "UTF-8", str(path), "-"], capture_output=True, timeout=60, check=True)
        pages = [p.strip() for p in proc.stdout.decode("utf-8", errors="replace").rstrip("\f").split("\f")]
        passages = [{"page": n, "anchor": f"p{n}_b1", "text": txt} for n, txt in enumerate(pages, 1) if txt]
        return pages, passages

    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError("PDF extraction requires PyMuPDF, pdftotext, or pypdf") from exc
    reader = PdfReader(path)
    pages = [(page.extract_text() or "").strip() for page in reader.pages]
    passages = [{"page": n, "anchor": f"p{n}_b1", "text": txt} for n, txt in enumerate(pages, 1) if txt]
    return pages, passages


def extract_pdf_pages(path: Path) -> List[str]:
    pages, _ = extract_pdf_passages(path)
    return pages


def pdf_text_with_markers(path: Path) -> str:
    pages = extract_pdf_pages(path)
    if not any(p.strip() for p in pages):
        raise ValueError("text layer empty; inspect page images or OCR")
    return "\n".join(f"[PDF page {n}]\n{txt}" for n, txt in enumerate(pages, 1) if txt.strip())


def render_pdf_page(path: Path, page: int, out_png: Path, dpi: int = 150) -> Path:
    import fitz
    out_png.parent.mkdir(parents=True, exist_ok=True)
    with fitz.open(path) as doc:
        if page < 1 or page > len(doc):
            raise ValueError(f"Page {page} out of range (1..{len(doc)})")
        doc[page - 1].get_pixmap(dpi=dpi, alpha=False).save(str(out_png))
    return out_png
